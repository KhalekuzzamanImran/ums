[CmdletBinding()]
param(
    [string]$EvidenceDirectory = (Join-Path ([IO.Path]::GetTempPath()) "common-ums-production.$([Guid]::NewGuid())")
)

# Disposable qualification of the production image and Compose stack
# (infrastructure/production). Synthetic secrets, a self-signed certificate and
# loopback-only ports; only the `common-ums-production-qual` project is created
# and removed. Never point this at customer infrastructure.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$project = 'common-ums-production-qual'
$composeFile = 'infrastructure/production/compose.production.yml'
$results = [ordered]@{}
$https = 'https://localhost:58443'
$connect = @('--resolve', 'localhost:58443:127.0.0.1', '--noproxy', '*')

function Invoke-Compose {
    param([string[]]$Arguments, [switch]$AllowFailure)
    & docker compose -p $project -f $composeFile --env-file $script:envFile @Arguments
    if (-not $AllowFailure -and $LASTEXITCODE -ne 0) {
        throw "docker compose ($($Arguments[0])) failed with exit code $LASTEXITCODE."
    }
}

function New-Secret {
    param([int]$Bytes = 32)
    $buffer = New-Object byte[] $Bytes
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($buffer)
    return $buffer
}

function Invoke-Https {
    param([string]$Path, [string[]]$Extra = @())
    $output = & curl.exe -sS --connect-timeout 3 --max-time 30 --cacert $certificate @connect -o - -w "`n%{http_code}" @Extra "$https$Path"
    if ($LASTEXITCODE -ne 0) { return [pscustomobject]@{ Status = 0; Body = '' } }
    $lines = @($output)
    return [pscustomobject]@{ Status = [int]$lines[-1]; Body = ($lines[0..($lines.Count - 2)] -join "`n") }
}

function Wait-Healthy {
    param([string]$Service, [int]$TimeoutSeconds = 180)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $id = (& docker compose -p $project -f $composeFile --env-file $script:envFile ps -q $Service) -join ''
        if ($id) {
            $health = & docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' $id
            if ($health -eq 'healthy') { return }
        }
        Start-Sleep -Seconds 2
    }
    throw "$Service did not become healthy within $TimeoutSeconds seconds."
}

function Get-ServiceState {
    param([string]$Service)
    $id = (& docker compose -p $project -f $composeFile --env-file $script:envFile ps -aq $Service) -join ''
    if (-not $id) { return 'absent' }
    return (& docker inspect --format '{{.State.Status}} exit={{.State.ExitCode}}' $id)
}

Push-Location -LiteralPath (Join-Path $PSScriptRoot '..')
$overall = [Diagnostics.Stopwatch]::StartNew()
$work = Join-Path ([IO.Path]::GetTempPath()) "common-ums-production-work.$([Guid]::NewGuid())"
$script:envFile = Join-Path $work 'ums.env'
$certificate = Join-Path $work 'tls/fullchain.pem'
$ownsProject = $false
try {
    $existing = @(& docker ps -aq --filter "label=com.docker.compose.project=$project")
    if ($LASTEXITCODE -ne 0) { throw 'Could not verify qualification project ownership.' }
    if ($existing.Count -ne 0) { throw "Inspect and remove the existing $project project before rerunning." }
    $commit = (& git rev-parse --short HEAD).Trim()
    $dirty = @(& git status --porcelain --untracked-files=no).Count -ne 0
    $results['commit'] = $commit
    $results['working_tree_modified'] = $dirty

    # 1. Locked, non-root production image.
    $image = "common-ums:qual-$commit"
    $watch = [Diagnostics.Stopwatch]::StartNew()
    & docker build -f infrastructure/docker/Dockerfile.production -t $image -t 'common-ums:qual-next' .
    if ($LASTEXITCODE -ne 0) { throw 'Production image build failed.' }
    $results['build_seconds'] = [math]::Round($watch.Elapsed.TotalSeconds, 1)
    $results['image_size_mb'] = [math]::Round([double](& docker image inspect --format '{{.Size}}' $image) / 1MB, 1)
    $results['image_user'] = (& docker image inspect --format '{{.Config.User}}' $image)
    $results['image_cmd'] = (& docker image inspect --format '{{json .Config.Cmd}}' $image)

    # 2. Owner-style environment file with synthetic secrets and a self-signed certificate.
    New-Item -ItemType Directory -Path $work, (Join-Path $work 'tls'), (Join-Path $work 'backups') | Out-Null
    $fernet = [Convert]::ToBase64String((New-Secret 32)).Replace('+', '-').Replace('/', '_')
    $secrets = @{
        POSTGRES_PASSWORD = [BitConverter]::ToString((New-Secret 24)).Replace('-', '').ToLowerInvariant()
        REDIS_PASSWORD = [BitConverter]::ToString((New-Secret 24)).Replace('-', '').ToLowerInvariant()
        DJANGO_SECRET_KEY = [Convert]::ToBase64String((New-Secret 48))
    }
    $adminPassword = [BitConverter]::ToString((New-Secret 16)).Replace('-', '').ToLowerInvariant()
    $lines = @(
        "UMS_IMAGE=$image"
        "UMS_ENV_FILE=$($script:envFile)"
        "UMS_TLS_DIRECTORY=$(Join-Path $work 'tls')"
        "UMS_BACKUP_DIRECTORY=$(Join-Path $work 'backups')"
        'UMS_HTTPS_BIND=127.0.0.1:58443'
        'UMS_HTTP_BIND=127.0.0.1:58080'
        "POSTGRES_PASSWORD=$($secrets.POSTGRES_PASSWORD)"
        "REDIS_PASSWORD=$($secrets.REDIS_PASSWORD)"
        "DJANGO_SECRET_KEY=$($secrets.DJANGO_SECRET_KEY)"
        'DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1'
        "CREDENTIAL_ENCRYPTION_KEYS=1:$fernet"
        'CREDENTIAL_ACTIVE_KEY_ID=1'
        'DJANGO_CORS_ALLOWED_ORIGINS=https://localhost'
        'WEB_CONCURRENCY=2'
        'GUNICORN_THREADS=2'
        'LICENSE_VERIFICATION_KEYS={}'
        'RELEASE_VERSION=qualification'
        "RELEASE_COMMIT=$commit"
        'DB_MEMORY_LIMIT=1g'
        'API_MEMORY_LIMIT=768m'
        'WORKER_MEMORY_LIMIT=512m'
    )
    Set-Content -LiteralPath $script:envFile -Value $lines -Encoding ascii
    & docker run --rm --user 0 -v "$(Join-Path $work 'tls'):/tls" --entrypoint python $image -c @'
import datetime
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
key = ec.generate_private_key(ec.SECP256R1())
name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
now = datetime.datetime.now(datetime.UTC)
cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
    .public_key(key.public_key()).serial_number(x509.random_serial_number())
    .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=2))
    .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
    .sign(key, hashes.SHA256()))
open("/tls/fullchain.pem", "wb").write(cert.public_bytes(serialization.Encoding.PEM))
open("/tls/privkey.pem", "wb").write(key.private_bytes(serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
'@
    if ($LASTEXITCODE -ne 0) { throw 'Self-signed certificate generation failed.' }

    # 3. Database and Redis on the internal network; schema gate blocks an empty schema.
    $ownsProject = $true
    Invoke-Compose @('up', '-d', '--wait', 'db', 'redis')
    Invoke-Compose @('up', '-d', 'api') -AllowFailure
    $results['schema_gate_empty_database'] = @{
        schema_check = Get-ServiceState 'schema-check'
        api = Get-ServiceState 'api'
    }
    if ($results['schema_gate_empty_database'].schema_check -notlike 'exited exit=1' -or
        $results['schema_gate_empty_database'].api -like 'running*') {
        throw 'Schema gate did not block the API on an unmigrated database.'
    }

    # 4. Explicit, reviewed migration, then TimescaleDB configuration.
    $plan = @(Invoke-Compose @('--profile', 'migrate', 'run', '--rm', 'migrate', 'python', 'manage.py', 'migrate', '--plan'))
    $results['migration_plan_lines'] = $plan.Count
    $watch = [Diagnostics.Stopwatch]::StartNew()
    Invoke-Compose @('--profile', 'migrate', 'run', '--rm', 'migrate') | Out-Null
    $results['migrate_seconds'] = [math]::Round($watch.Elapsed.TotalSeconds, 1)
    Invoke-Compose @('--profile', 'migrate', 'run', '--rm', 'migrate', 'python', 'manage.py', 'configure_timescale') | Out-Null

    # 5. Full stack start.
    $watch = [Diagnostics.Stopwatch]::StartNew()
    Invoke-Compose @('up', '-d', '--remove-orphans', 'db', 'redis', 'schema-check', 'static', 'api',
        'scheduler-worker', 'collector-worker', 'telemetry-worker', 'operations-worker', 'beat', 'proxy')
    Wait-Healthy 'api'
    $deadline = (Get-Date).AddSeconds(60)
    while ((Invoke-Https '/health/live/').Status -ne 200) {
        if ((Get-Date) -gt $deadline) { throw 'Proxy did not serve /health/live/.' }
        Start-Sleep -Seconds 2
    }
    $results['stack_start_seconds'] = [math]::Round($watch.Elapsed.TotalSeconds, 1)

    # 6. TLS proxy, health, version, HTTP redirect and protocol floor.
    $ready = Invoke-Https '/health/ready/'
    $results['ready'] = @{ status = $ready.Status; body = $ready.Body }
    if ($ready.Status -ne 200 -or $ready.Body -notmatch '"database":\s*true' -or $ready.Body -notmatch '"cache":\s*true') {
        throw "Readiness failed: $($ready.Status) $($ready.Body)"
    }
    $results['version'] = (Invoke-Https '/health/version/').Body
    $results['http_redirect'] = (& curl.exe -s -o NUL -w '%{http_code} %{redirect_url}' 'http://127.0.0.1:58080/health/live/')
    & curl.exe -s --cacert $certificate @connect --tlsv1.1 --tls-max 1.1 -o NUL "$https/health/live/"
    $results['tls_1_1_refused'] = ($LASTEXITCODE -ne 0)
    $results['tls_1_3'] = (& curl.exe -s --cacert $certificate @connect --tlsv1.3 -o NUL -w '%{http_code}' "$https/health/live/")
    $results['hsts'] = @((& curl.exe -sI --cacert $certificate @connect "$https/health/live/") -match '^Strict-Transport-Security:\s*max-age=31536000').Count -gt 0
    $results['static_served'] = (Invoke-Https '/static/rest_framework/css/bootstrap.min.css').Status
    $results['reports_not_served'] = (Invoke-Https '/var/lib/ums/reports/').Status
    if ($results['tls_1_3'] -ne '200' -or -not $results['tls_1_1_refused'] -or
        -not $results['hsts'] -or $results['http_redirect'] -notmatch '^30[1278] https://' -or
        $results['static_served'] -ne 200 -or $results['reports_not_served'] -ne 404) {
        throw 'The proxy TLS, redirect, HSTS, or routing checks failed.'
    }

    # 7. Authentication and a platform workflow through the TLS proxy.
    $previousPassword = [Environment]::GetEnvironmentVariable('DJANGO_SUPERUSER_PASSWORD', 'Process')
    try {
        $env:DJANGO_SUPERUSER_PASSWORD = $adminPassword
        Invoke-Compose @('exec', '-T', '-e', 'DJANGO_SUPERUSER_PASSWORD', 'api',
            'python', 'manage.py', 'createsuperuser', '--noinput', '--email', 'qualification-admin@example.test') | Out-Null
    } finally {
        [Environment]::SetEnvironmentVariable('DJANGO_SUPERUSER_PASSWORD', $previousPassword, 'Process')
    }
    $unauthenticated = Invoke-Https '/api/v1/auth/me/'
    $loginBody = Join-Path $work 'login.json'
    Set-Content -LiteralPath $loginBody -Encoding ascii -Value (@{ email = 'qualification-admin@example.test'; password = $adminPassword } | ConvertTo-Json -Compress)
    $login = Invoke-Https '/api/v1/auth/login/' @('-H', 'Content-Type: application/json', '--data-binary', "@$loginBody")
    Remove-Item -LiteralPath $loginBody
    if ($login.Status -ne 200) { throw "Login failed with $($login.Status)." }
    $token = ($login.Body | ConvertFrom-Json).access
    $auth = @('-H', "Authorization: Bearer $token")
    $me = Invoke-Https '/api/v1/auth/me/' $auth
    $manifestPath = Join-Path $work 'manifest.json'
    Set-Content -LiteralPath $manifestPath -Encoding ascii -Value (@{
        manifest = @{
            schema = 'common_ums.onboarding.v1'
            tenant = @{ code = 'prod-qual'; name = 'Production qualification' }
            organization = @{ code = 'PRODQ'; name = 'Production qualification' }
            hierarchy = @{
                units = @(@{ ref = 'concern'; type = 'CONCERN'; code = 'C'; name = 'Concern' })
                sites = @(@{ ref = 'site'; code = 'S1'; name = 'Site'; concern = '@concern' })
            }
        }
    } | ConvertTo-Json -Depth 8 -Compress)
    $onboarded = Invoke-Https '/api/v1/onboarding/apply/' ($auth + @('-H', 'Content-Type: application/json', '--data-binary', "@$manifestPath"))
    if ($onboarded.Status -notin 200, 201) { throw "Onboarding apply failed: $($onboarded.Status)" }
    $tenant = ($onboarded.Body | ConvertFrom-Json).tenant
    $organization = ($onboarded.Body | ConvertFrom-Json).organization
    $sites = Invoke-Https '/api/v1/sites/' ($auth + @('-H', "X-Tenant-ID: $tenant", '-H', "X-Organization-ID: $organization"))
    $reapplied = Invoke-Https '/api/v1/onboarding/apply/' ($auth + @('-H', 'Content-Type: application/json', '--data-binary', "@$manifestPath"))
    $results['api'] = @{
        unauthenticated_me = $unauthenticated.Status
        login = $login.Status
        me = $me.Status
        onboarding_apply = $onboarded.Status
        onboarding_reapply = $reapplied.Status
        sites_read = $sites.Status
        sites_returned = (($sites.Body | ConvertFrom-Json).results | Measure-Object).Count
    }

    # 8. Runtime identity, workers, Beat, isolation, limits and logging.
    $results['api_uid'] = (Invoke-Compose @('exec', '-T', 'api', 'id', '-u')) -join ''
    $results['api_pid1'] = (Invoke-Compose @('exec', '-T', 'api', 'sh', '-c', "tr '\0' ' ' < /proc/1/cmdline")) -join ''
    $ping = Invoke-Compose @('exec', '-T', 'scheduler-worker', 'celery', '-A', 'config', 'inspect', 'ping', '--timeout', '10')
    $results['workers_responding'] = @($ping | Select-String -Pattern 'pong').Count
    $registered = (Invoke-Compose @('exec', '-T', 'collector-worker', 'celery', '-A', 'config', 'inspect', 'registered', '--timeout', '10')) -join "`n"
    $results['collector_registers_modbus'] = $registered -match 'collectors\.modbus\.execute_poll_run'
    $results['collector_registers_snmp'] = $registered -match 'collectors\.snmp\.execute_poll_run'
    $beatLog = (Invoke-Compose @('logs', '--no-color', 'beat')) -join "`n"
    $results['beat_dispatching'] = $beatLog -match 'Sending due task'
    $schedulerLog = (Invoke-Compose @('logs', '--no-color', 'scheduler-worker')) -join "`n"
    $results['scheduler_tasks_succeeded'] = ([regex]::Matches($schedulerLog, 'succeeded in')).Count
    $results['published_ports'] = @{}
    foreach ($service in 'db', 'redis', 'api', 'proxy') {
        $id = (& docker compose -p $project -f $composeFile --env-file $script:envFile ps -q $service) -join ''
        $results['published_ports'][$service] = (& docker inspect --format '{{json .NetworkSettings.Ports}}' $id)
    }
    $dataNetwork = "${project}_data"
    $results['data_network_internal'] = (& docker network inspect --format '{{.Internal}}' $dataNetwork)
    $results['limits'] = @{}
    foreach ($service in 'db', 'redis', 'api', 'collector-worker', 'operations-worker', 'beat') {
        $id = (& docker compose -p $project -f $composeFile --env-file $script:envFile ps -q $service) -join ''
        $results['limits'][$service] = (& docker inspect --format '{{.HostConfig.Memory}} cpus={{.HostConfig.NanoCpus}}' $id)
    }
    $apiLog = @(Invoke-Compose @('logs', '--no-color', '--tail', '40', 'api'))
    $results['api_json_log_lines'] = @($apiLog | Where-Object { $_ -match '\|\s*\{".*"\}\s*$' }).Count
    $results['reports_volume_owner'] = (Invoke-Compose @('exec', '-T', 'operations-worker', 'stat', '-c', '%u:%g %a', '/var/lib/ums/reports')) -join ''
    $history = (& docker history --no-trunc --format '{{.CreatedBy}}' $image) -join "`n"
    $results['secrets_absent_from_image'] = -not (
        $history.Contains($secrets.POSTGRES_PASSWORD) -or $history.Contains($secrets.REDIS_PASSWORD))

    # 9. Backup profile and persistence across a database restart.
    Invoke-Compose @('--profile', 'backup', 'run', '--rm', 'backup') | Out-Null
    $results['backup_files'] = @(Get-ChildItem -LiteralPath (Join-Path $work 'backups') -Filter 'ums-*.dump' | ForEach-Object { "$($_.Name) $($_.Length)" })
    $count = { (Invoke-Compose @('exec', '-T', 'db', 'psql', '-U', 'ums', '-d', 'ums', '-Atc', 'select count(*) from tenancy_tenant')) -join '' }
    $before = & $count
    Invoke-Compose @('restart', 'db') | Out-Null
    Wait-Healthy 'db'
    $deadline = (Get-Date).AddSeconds(90)
    while ((Invoke-Https '/health/ready/').Status -ne 200) {
        if ((Get-Date) -gt $deadline) { throw 'API readiness did not recover after the database restart.' }
        Start-Sleep -Seconds 2
    }
    $results['tenants_before_after_db_restart'] = "$before/$(& $count)"

    # 10. Graceful stop and restart recovery of a worker and the API.
    foreach ($service in 'operations-worker', 'api') {
        $watch = [Diagnostics.Stopwatch]::StartNew()
        Invoke-Compose @('stop', $service) | Out-Null
        $results["stop_$service"] = "$([math]::Round($watch.Elapsed.TotalSeconds, 1))s $(Get-ServiceState $service)"
        Invoke-Compose @('start', $service) | Out-Null
    }
    Wait-Healthy 'api'
    $ping = Invoke-Compose @('exec', '-T', 'scheduler-worker', 'celery', '-A', 'config', 'inspect', 'ping', '--timeout', '10')
    $results['workers_after_restart'] = @($ping | Select-String -Pattern 'pong').Count

    # 11. Upgrade to a new image tag (no new migrations), then application rollback.
    (Get-Content -LiteralPath $script:envFile) -replace '^UMS_IMAGE=.*', 'UMS_IMAGE=common-ums:qual-next' | Set-Content -LiteralPath $script:envFile -Encoding ascii
    $plan = (Invoke-Compose @('--profile', 'migrate', 'run', '--rm', 'migrate', 'python', 'manage.py', 'migrate', '--plan')) -join ' '
    Invoke-Compose @('up', '-d', 'schema-check', 'api', 'scheduler-worker', 'collector-worker', 'telemetry-worker', 'operations-worker', 'beat') | Out-Null
    Wait-Healthy 'api'
    $results['upgrade'] = @{ plan = $plan.Trim(); ready = (Invoke-Https '/health/ready/').Status }
    (Get-Content -LiteralPath $script:envFile) -replace '^UMS_IMAGE=.*', "UMS_IMAGE=$image" | Set-Content -LiteralPath $script:envFile -Encoding ascii
    Invoke-Compose @('up', '-d', 'schema-check', 'api', 'scheduler-worker', 'collector-worker', 'telemetry-worker', 'operations-worker', 'beat') | Out-Null
    Wait-Healthy 'api'
    $results['application_rollback_ready'] = (Invoke-Https '/health/ready/').Status

    # 12. Incompatible schema: a reversed migration must stop new containers at the gate.
    Invoke-Compose @('--profile', 'migrate', 'run', '--rm', 'migrate', 'python', 'manage.py', 'migrate', 'configuration', '0004') | Out-Null
    Invoke-Compose @('up', '-d', '--force-recreate', 'api') -AllowFailure | Out-Null
    $results['schema_gate_reversed_migration'] = @{
        schema_check = Get-ServiceState 'schema-check'
        api = Get-ServiceState 'api'
    }
    if ($results['schema_gate_reversed_migration'].api -like 'running*') {
        throw 'API started against an incompatible schema.'
    }
    Invoke-Compose @('--profile', 'migrate', 'run', '--rm', 'migrate') | Out-Null
    Invoke-Compose @('up', '-d', 'schema-check', 'api', 'proxy') | Out-Null
    Wait-Healthy 'api'
    $results['ready_after_remigration'] = (Invoke-Https '/health/ready/').Status

    $results['stats'] = @(& docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}' |
        Where-Object { $_ -like "$project*" })
    $results['total_seconds'] = [math]::Round($overall.Elapsed.TotalSeconds, 1)
    New-Item -ItemType Directory -Force -Path $EvidenceDirectory | Out-Null
    $results | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $EvidenceDirectory 'production.json') -Encoding utf8
    $results | ConvertTo-Json -Depth 6 | Write-Host
    Write-Host "Evidence directory: $EvidenceDirectory"
    Write-Host 'Production stack qualification passed'
} catch {
    Write-Host "Production stack qualification failed: $_"
    $results | ConvertTo-Json -Depth 6 | Write-Host
    if ($ownsProject) {
        & docker compose -p $project -f $composeFile --env-file $script:envFile logs --no-color --tail 40 schema-check api proxy
    }
    throw
} finally {
    $teardownExit = 0
    if ($ownsProject) {
        & docker compose -p $project -f $composeFile --env-file $script:envFile --profile migrate --profile backup down -v --remove-orphans
        $teardownExit = $LASTEXITCODE
        Write-Host "Teardown exit code: $teardownExit"
    }
    if (Test-Path -LiteralPath $work) {
        $tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\') + '\'
        $resolvedWork = (Resolve-Path -LiteralPath $work).ProviderPath
        if ($resolvedWork.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase) -and
            (Split-Path -Leaf $resolvedWork) -match '^common-ums-production-work\.[0-9a-f-]{36}$') {
            Remove-Item -LiteralPath $resolvedWork -Recurse -Force
        }
    }
    Pop-Location
    if ($teardownExit -ne 0) { throw "Qualification teardown failed with exit code $teardownExit." }
}
