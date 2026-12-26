[CmdletBinding()]
param(
    [string]$EvidenceDirectory = (Join-Path ([IO.Path]::GetTempPath()) "common-ums-production.$([Guid]::NewGuid())"),
    [string]$RollbackImage = '',
    [ValidateSet(0, 1, 50, 500)]
    [int]$BenchmarkDevices = 0,
    # Fixed profile: number of 30 s sweeps (60 = 30 minutes; 2880 = 24 hours, which is a
    # separately controlled operational soak). Overload profile: normal-phase sweeps.
    [ValidateRange(1, 2880)]
    [int]$BenchmarkSweeps = 3,
    # Fixed: --sweeps at the reference rate. Overload: normal, then twice the offered rate,
    # then recovery, all against the same running stack (500 devices only).
    [ValidateSet('Fixed', 'Overload')]
    [string]$BenchmarkProfile = 'Fixed',
    [ValidateRange(1, 60)]
    [int]$OverloadMinutes = 5,
    [ValidateRange(10, 240)]
    [int]$RecoveryMinutes = 10,
    # Bound on waiting for the backlog after the last tick (default 10 for Overload, 1 for Fixed).
    [ValidateRange(0, 120)]
    [int]$DrainLimitMinutes = -1,
    [ValidatePattern('^[a-z0-9]{1,16}$')]
    [string]$Instance,
    [ValidateRange(49152, 65535)]
    [int]$HttpsPort = 58443,
    [ValidateRange(49152, 65535)]
    [int]$HttpPort = 58080,
    [switch]$MultiController,
    # Cross-Gunicorn edge admission faults (scripts/qualify_edge_admission.py) instead of
    # the throughput benchmark: four API worker processes and deliberately small limits.
    [switch]$Admission,
    # Gunicorn sizing for the HTTPS benchmark. The defaults are the production defaults
    # (infrastructure/production/ums.env.example: 4 workers, 2 threads). Override them
    # only for an explicit comparison run; admission mode always uses 4 workers, 5 threads.
    [ValidateRange(1, 16)]
    [int]$WebConcurrency = 4,
    [ValidateRange(1, 16)]
    [int]$GunicornThreads = 2
)

# Disposable qualification of the production image and Compose stack
# (infrastructure/production). Synthetic secrets, a self-signed certificate and
# loopback-only ports; only the qualification project for this instance is created
# and removed. Never point this at customer infrastructure.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$project = if ($Instance) { "common-ums-production-qual-$Instance" } else { 'common-ums-production-qual' }
$composeFile = 'infrastructure/production/compose.production.yml'
$results = [ordered]@{}
$https = "https://localhost:$HttpsPort"
$connect = @('--resolve', "localhost:${HttpsPort}:127.0.0.1", '--noproxy', '*')
if ($HttpPort -eq $HttpsPort) { throw 'HTTP and HTTPS qualification ports must be distinct.' }
# Windows PowerShell 5.1 on the workstation, or PowerShell 7 on a dedicated Linux host.
$onWindows = [Environment]::OSVersion.Platform -eq 'Win32NT'
$curl = if ($onWindows) { 'curl.exe' } else { 'curl' }
$nullDevice = if ($onWindows) { 'NUL' } else { '/dev/null' }

function Get-AvailableMemoryKiB {
    if ($onWindows) { return [long](Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory }
    $match = Select-String -LiteralPath '/proc/meminfo' -Pattern '^MemAvailable:\s+(\d+)' |
        Select-Object -First 1
    return [long]$match.Matches[0].Groups[1].Value
}
if ($MultiController -and -not $BenchmarkDevices) { throw 'Specify a device count for v2 load.' }
if ($BenchmarkProfile -eq 'Overload' -and (-not $MultiController -or $BenchmarkDevices -ne 500 -or $Admission)) {
    throw 'The Overload profile needs -MultiController -BenchmarkDevices 500 and no -Admission.'
}
if ($Admission -and (-not $MultiController -or $BenchmarkDevices -ne 50)) {
    throw 'Admission qualification needs -MultiController -BenchmarkDevices 50 (five collectors).'
}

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

function Invoke-EventsCanary {
    param([string]$Moment)
    # A short-lived container labelled with the project proves the docker events stream is
    # capturing at this moment. The analyzer requires the start and end canaries.
    & docker run --rm --name "$project-events-canary-$Moment" --network none --entrypoint true `
        --label "com.docker.compose.project=$project" --label 'common-ums.qualification=events-canary' `
        'redis:7-alpine' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "The docker events canary ($Moment) could not run." }
}

function Save-ContainerInspection {
    param([string]$Path)
    $ids = @(Invoke-Compose @('ps', '-aq') | Where-Object { $_ })
    if ($ids.Count -eq 0) { throw 'No project containers to inspect.' }
    $inspected = & docker inspect @ids
    if ($LASTEXITCODE -ne 0) { throw 'docker inspect failed.' }
    ($inspected -join "`n") | Set-Content -LiteralPath $Path -Encoding utf8
}

function Invoke-Https {
    param([string]$Path, [string[]]$Extra = @())
    $output = & $curl -sS --connect-timeout 3 --max-time 30 --cacert $certificate @connect -o - -w "`n%{http_code}" @Extra "$https$Path"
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
$eventsProcess = $null
try {
    $existing = @(& docker ps -aq --filter "label=com.docker.compose.project=$project")
    if ($LASTEXITCODE -ne 0) { throw 'Could not verify qualification project ownership.' }
    if ($existing.Count -ne 0) { throw "Inspect and remove the existing $project project before rerunning." }
    $commit = (& git rev-parse --short HEAD).Trim()
    $dirty = @(& git status --porcelain --untracked-files=no).Count -ne 0
    $results['commit'] = $commit
    $results['working_tree_modified'] = $dirty

    # 1. Locked, non-root production image.
    $image = if ($Instance) { "common-ums:qual-$commit-$Instance" } else { "common-ums:qual-$commit" }
    $watch = [Diagnostics.Stopwatch]::StartNew()
    & docker build -f infrastructure/docker/Dockerfile.production -t $image .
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
    $licenseKeys = '{}'
    if ($BenchmarkDevices) {
        $keySource = @'
import base64
import json
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
key = Ed25519PrivateKey.generate()
print(json.dumps({
    'private': base64.b64encode(key.private_bytes_raw()).decode(),
    'public': base64.b64encode(key.public_key().public_bytes_raw()).decode(),
}))
'@
        $keyData = $keySource | & docker run --rm -i --entrypoint python $image -
        if ($LASTEXITCODE -ne 0) { throw 'Could not generate synthetic benchmark license key.' }
        $benchKey = $keyData | ConvertFrom-Json
        $licenseKeys = @{ 'synthetic-bench' = $benchKey.public } | ConvertTo-Json -Compress
    }
    $lines = @(
        "UMS_IMAGE=$image"
        "UMS_ENV_FILE=$($script:envFile)"
        "UMS_TLS_DIRECTORY=$(Join-Path $work 'tls')"
        "UMS_BACKUP_DIRECTORY=$(Join-Path $work 'backups')"
        "UMS_HTTPS_BIND=127.0.0.1:$HttpsPort"
        "UMS_HTTP_BIND=127.0.0.1:$HttpPort"
        "POSTGRES_PASSWORD=$($secrets.POSTGRES_PASSWORD)"
        "REDIS_PASSWORD=$($secrets.REDIS_PASSWORD)"
        "DJANGO_SECRET_KEY=$($secrets.DJANGO_SECRET_KEY)"
        'DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1'
        "CREDENTIAL_ENCRYPTION_KEYS=1:$fernet"
        'CREDENTIAL_ACTIVE_KEY_ID=1'
        'DJANGO_CORS_ALLOWED_ORIGINS=https://localhost'
        "WEB_CONCURRENCY=$(if ($Admission) { 4 } else { $WebConcurrency })"
        # Admission holds up to EDGE_INGESTION_CONCURRENCY (4) requests on database locks at
        # once. A gthread worker queues accepted connections behind busy threads, so with 2
        # threads a probe could wait behind held requests instead of reaching admission.
        # One thread more than the held requests guarantees a free thread in every worker.
        "GUNICORN_THREADS=$(if ($Admission) { 5 } else { $GunicornThreads })"
        "LICENSE_VERIFICATION_KEYS=$licenseKeys"
        "EDGE_API_ENABLED=$([bool]$BenchmarkDevices)"
        "EDGE_MULTI_CONTROLLER_ENABLED=$([bool]$MultiController)"
        "EDGE_INGESTION_REQUESTS_PER_MINUTE=$(if ($Admission) { 12 } else { 60 })"
        "EDGE_INGESTION_COLLECTOR_OBSERVATIONS_PER_MINUTE=$(if ($Admission) { 600 } else { 24000 })"
        "EDGE_INGESTION_TENANT_OBSERVATIONS_PER_MINUTE=$(if ($Admission) { 1000 } else { 120000 })"
        "EDGE_INGESTION_CONCURRENCY=$(if ($Admission) { 4 } else { 2 })"
        "REPORT_API_ENABLED=$([bool]$BenchmarkDevices)"
        'RELEASE_VERSION=qualification'
        "RELEASE_COMMIT=$commit"
        # Smaller limits fit the workstation for functional stages. The 500-device PERF-01
        # workload keeps the production defaults of compose.production.yml.
        if ($BenchmarkDevices -ne 500) {
            'DB_MEMORY_LIMIT=1g'
            'API_MEMORY_LIMIT=768m'
            'WORKER_MEMORY_LIMIT=512m'
        }
    )
    if ($Admission) {
        # Harness-only access log: worker PID, status, path and the request's probe ID.
        $lines += "GUNICORN_CMD_ARGS=--access-logformat '%(p)s %(s)s %(U)s %(q)s'"
    }
    Set-Content -LiteralPath $script:envFile -Value $lines -Encoding ascii
    # PowerShell 5.1 strips embedded quotes when passing source as a native argument.
    $certificateSource = @'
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
    $certificateSource | & docker run --rm -i --user 0 -v "$(Join-Path $work 'tls'):/tls" --entrypoint python $image -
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
    $results['http_redirect'] = (& $curl -s -o $nullDevice -w '%{http_code} %{redirect_url}' "http://127.0.0.1:$HttpPort/health/live/")
    & $curl -s --cacert $certificate @connect --tlsv1.1 --tls-max 1.1 -o $nullDevice "$https/health/live/"
    $results['tls_1_1_refused'] = ($LASTEXITCODE -ne 0)
    $results['tls_1_3'] = (& $curl -s --cacert $certificate @connect --tlsv1.3 -o $nullDevice -w '%{http_code}' "$https/health/live/")
    $results['hsts'] = @((& $curl -sI --cacert $certificate @connect "$https/health/live/") -match '^Strict-Transport-Security:\s*max-age=31536000').Count -gt 0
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
            users = @(@{ ref = 'reader'; email = 'qualification-admin@example.test' })
            roles = @(@{
                ref = 'reader_role'; code = 'READER'; name = 'Qualification reader'
                permissions = @('organizations.view_site')
            })
            memberships = @(@{ ref = 'reader_grant'; user = '@reader'; role = '@reader_role' })
        }
    } | ConvertTo-Json -Depth 8 -Compress)
    $onboarded = Invoke-Https '/api/v1/onboarding/apply/' ($auth + @('-H', 'Content-Type: application/json', '--data-binary', "@$manifestPath"))
    if ($onboarded.Status -notin 200, 201) { throw "Onboarding apply failed: $($onboarded.Status)" }
    $tenant = ($onboarded.Body | ConvertFrom-Json).tenant
    $organization = ($onboarded.Body | ConvertFrom-Json).organization
    $sites = Invoke-Https '/api/v1/sites/' ($auth + @('-H', "X-Tenant-ID: $tenant", '-H', "X-Organization-ID: $organization"))
    if ($sites.Status -ne 200) { throw "Scoped site read failed: $($sites.Status)" }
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
    if ($unauthenticated.Status -ne 401 -or $me.Status -ne 200 -or $reapplied.Status -ne 200 -or
        $results['api'].sites_returned -ne 1) {
        throw 'Authentication, onboarding reapplication, or scoped site count did not match expectations.'
    }

    if ($BenchmarkDevices) {
        if ((Get-AvailableMemoryKiB) -lt 3MB) { throw 'Available memory is below 3 GiB before HTTPS load.' }
        $env:UMS_HTTPS_BENCHMARK_PRIVATE_KEY = $benchKey.private
        $env:UMS_HTTPS_BENCHMARK_DEVICES = [string]$BenchmarkDevices
        $env:UMS_HTTPS_MULTI_CONTROLLER = if ($MultiController) { '1' } else { '0' }
        try {
            $seedSource = Get-Content -LiteralPath 'scripts/seed_https_benchmark.py' -Raw -Encoding utf8
            $credentialsJson = $seedSource | & docker compose -p $project -f $composeFile --env-file $script:envFile exec -T -e UMS_HTTPS_BENCHMARK_PRIVATE_KEY -e UMS_HTTPS_BENCHMARK_DEVICES -e UMS_HTTPS_MULTI_CONTROLLER api python -
            if ($LASTEXITCODE -ne 0) { throw 'Synthetic collector provisioning failed.' }
        } finally {
            Remove-Item Env:UMS_HTTPS_BENCHMARK_PRIVATE_KEY, Env:UMS_HTTPS_BENCHMARK_DEVICES, Env:UMS_HTTPS_MULTI_CONTROLLER -ErrorAction SilentlyContinue
        }
        $fixture = ($credentialsJson -join "`n") | ConvertFrom-Json
        $credentials = @($fixture.collectors)
        $collectorCount = if ($MultiController) { [math]::Min(5, $BenchmarkDevices) } else { $BenchmarkDevices }
        if ($credentials.Count -ne $collectorCount) {
            throw "Synthetic collector count mismatch: expected $collectorCount, received $($credentials.Count)."
        }
        if ($Admission) {
            $fixturePath = Join-Path $work 'admission-fixture.json'
            ($credentialsJson -join "`n") | Set-Content -LiteralPath $fixturePath -Encoding ascii
            New-Item -ItemType Directory -Force -Path $EvidenceDirectory | Out-Null
            $admissionEvidence = Join-Path $EvidenceDirectory 'edge-admission.json'
            uv run --locked python scripts/qualify_edge_admission.py --fixture $fixturePath `
                --certificate $certificate --port $HttpsPort --project $project `
                --compose-file $composeFile --env-file $script:envFile --evidence $admissionEvidence
            $admissionExit = $LASTEXITCODE
            Remove-Item -LiteralPath $fixturePath
            $results['edge_admission'] = if (Test-Path -LiteralPath $admissionEvidence) {
                Get-Content -LiteralPath $admissionEvidence -Raw | ConvertFrom-Json
            } else { 'no evidence written' }
            if ($admissionExit -ne 0) { throw 'Cross-Gunicorn edge admission qualification failed.' }
        }
    }
    if ($BenchmarkDevices -and -not $Admission) {
        $credentialPath = Join-Path $work 'collectors.json'
        $results['https_benchmark'] = [ordered]@{}
        $counts = @(1)
        if ($BenchmarkDevices -ge 50) { $counts += 50 }
        if ($BenchmarkDevices -eq 500) { $counts += 500 }
        if ($MultiController) { $counts = @($BenchmarkDevices) }
        $benchmarkScript = if ($MultiController) { 'scripts/benchmark_multicontroller_https.py' } else { 'scripts/benchmark_collector_https.py' }
        foreach ($count in $counts) {
            if ((Get-AvailableMemoryKiB) -lt 3MB) { throw "Available memory is below 3 GiB before $count-device load." }
            $selected = @($credentials | Select-Object -First $count)
            ConvertTo-Json -InputObject $selected -Compress |
                Set-Content -LiteralPath $credentialPath -Encoding ascii
            $sweeps = if ($count -eq 1) { 1 } else { $BenchmarkSweeps }
            $stats = { @(& docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}' |
                Where-Object { $_ -like "$project*" }) }
            $dbSql = @'
select json_build_object(
    'database_bytes', pg_database_size(current_database()),
    'numeric_total_bytes', total_bytes,
    'numeric_index_bytes', index_bytes,
    'persisted_numeric_observations', (select count(*) from telemetry_numeric),
    'persisted_state_observations', (select count(*) from telemetry_state),
    'edge_receipts', (select count(*) from edge_edgereceipt),
    'connections', (select count(*) from pg_stat_activity where datname=current_database())
) from hypertable_detailed_size('telemetry_numeric')
'@
            $dbSample = { Invoke-Compose @('exec', '-T', 'db', 'psql', '-U', 'ums', '-d', 'ums',
                '-Atc', $dbSql) | ConvertFrom-Json }
            $queueSample = {
                $queueSource = @'
import json
from django.conf import settings
from redis import Redis
broker = Redis.from_url(settings.CELERY_BROKER_URL)
queues = ('scheduler', 'collector.modbus', 'collector.snmp', 'collector.mqtt',
          'telemetry', 'operations', 'notifications', 'business', 'reports')
print(json.dumps({queue: broker.llen(queue) for queue in queues}))
'@
                $sample = $queueSource | & docker compose -p $project -f $composeFile --env-file $script:envFile exec -T api python -
                if ($LASTEXITCODE -ne 0) { throw 'Could not sample benchmark queues.' }
                $sample | ConvertFrom-Json
            }
            $beforeLoad = @{ resources = (& $stats); database = (& $dbSample); queues = (& $queueSample) }
            $sampler = $null
            if ($MultiController) {
                # Resources, database, Redis and scoped-read responsiveness while the load runs,
                # plus one private report submitted during ingestion.
                New-Item -ItemType Directory -Force -Path $EvidenceDirectory | Out-Null
                $samplerStop = Join-Path $work 'sampler.stop'
                $samplerRequest = Join-Path $work 'sampler-report.json'
                $now = [DateTimeOffset]::UtcNow
                # Load minutes after collector setup; reports are timed from the start of load.
                $normalSeconds = 30 * $sweeps
                $loadMinutes = [math]::Ceiling($normalSeconds / 60)
                $reportAfter = @([math]::Min(300, [math]::Max(30, 15 * $sweeps)))
                if ($BenchmarkProfile -eq 'Overload') {
                    $loadMinutes += $OverloadMinutes + $RecoveryMinutes
                    $reportAfter = @([math]::Floor($normalSeconds / 2), ($normalSeconds + 120),
                        ($normalSeconds + 60 * $OverloadMinutes + 120))
                }
                $timelinePath = Join-Path $EvidenceDirectory "timeline-$count.json"
                @{
                    definition_id = $fixture.definition
                    output_format = 'CSV'
                    parameters = @{
                        device = $fixture.device; metric = $fixture.metric
                        start = $now.AddMinutes(-5).ToString('o'); end = $now.AddMinutes(30 + $loadMinutes).ToString('o')
                    }
                } | ConvertTo-Json -Compress | Set-Content -LiteralPath $samplerRequest -Encoding ascii
                $samplerArguments = @('run', '--locked', 'python', 'scripts/perf01_sampler.py',
                    '--project', $project, '--compose-file', $composeFile,
                    '--env-file', "`"$($script:envFile)`"", '--certificate', "`"$certificate`"",
                    '--port', $HttpsPort, '--login-file', "`"$loginBody`"",
                    '--tenant', $fixture.tenant, '--organization', $fixture.organization,
                    '--report-request', "`"$samplerRequest`"",
                    '--report-after') + $reportAfter + @('--timeline', "`"$timelinePath`"",
                    '--stop-file', "`"$samplerStop`"",
                    '--samples', "`"$(Join-Path $EvidenceDirectory "sampler-$count.jsonl")`"",
                    '--summary', "`"$(Join-Path $EvidenceDirectory "sampler-$count-summary.json")`"")
                $sampler = Start-Process -FilePath 'uv' -ArgumentList $samplerArguments -PassThru -NoNewWindow `
                    -RedirectStandardOutput (Join-Path $work 'sampler.out') -RedirectStandardError (Join-Path $work 'sampler.err')
            }
            $profileArguments = @()
            $eventsProcess = $null
            if ($MultiController) {
                # The limits match EDGE_INGESTION_* above for every non-admission run; the
                # benchmark attributes each 429 against them.
                $profileArguments = @('--profile', $BenchmarkProfile.ToLowerInvariant(),
                    '--overload-minutes', $OverloadMinutes, '--recovery-minutes', $RecoveryMinutes,
                    '--timeline', $timelinePath, '--admission-limits', '60,24000,120000',
                    '--attempts-log', (Join-Path $EvidenceDirectory "attempts-$count.jsonl"))
                if ($DrainLimitMinutes -ge 0) { $profileArguments += @('--drain-limit-minutes', $DrainLimitMinutes) }
                # Infrastructure evidence for the whole load window, captured before cleanup.
                # Stage E's deliberate faults run in admission mode and never reach this block.
                $infraRaw = Join-Path $work "infrastructure-$count"
                New-Item -ItemType Directory -Force -Path $infraRaw | Out-Null
                $eventsArguments = @('events', '--format', '"{{json .}}"', '--filter', 'type=container',
                    '--filter', "label=com.docker.compose.project=$project")
                foreach ($kind in 'oom', 'die', 'kill', 'stop', 'start', 'restart', 'health_status') {
                    $eventsArguments += @('--filter', "event=$kind")
                }
                $eventsProcess = Start-Process -FilePath 'docker' -ArgumentList $eventsArguments -PassThru -NoNewWindow `
                    -RedirectStandardOutput (Join-Path $infraRaw 'events.jsonl') -RedirectStandardError (Join-Path $infraRaw 'events.err')
                Start-Sleep -Seconds 2
                Invoke-EventsCanary 'start'
                $loadStarted = [DateTimeOffset]::UtcNow
                Save-ContainerInspection (Join-Path $infraRaw 'inspect-before.json')
            }
            $samples = @(uv run --locked python $benchmarkScript --collectors $credentialPath --certificate $certificate --port $HttpsPort --devices $count --sweeps $sweeps @profileArguments)
            $loadExit = $LASTEXITCODE
            if ($sampler) {
                New-Item -ItemType File -Force -Path $samplerStop | Out-Null
                if (-not $sampler.WaitForExit(120000)) { $sampler.Kill(); throw 'The PERF-01 sampler did not stop.' }
                $summaryPath = Join-Path $EvidenceDirectory "sampler-$count-summary.json"
                if (-not (Test-Path -LiteralPath $summaryPath)) {
                    throw "The PERF-01 sampler wrote no summary: $(Get-Content -Raw -LiteralPath (Join-Path $work 'sampler.err'))"
                }
            }
            $infrastructure = $null
            $infraExit = 0
            if ($eventsProcess) {
                Invoke-EventsCanary 'end'
                Start-Sleep -Seconds 2
                $eventsAlive = -not $eventsProcess.HasExited
                if ($eventsAlive) { Stop-Process -Id $eventsProcess.Id -Force }
                Save-ContainerInspection (Join-Path $infraRaw 'inspect-after.json')
                $since = $loadStarted.AddSeconds(-5).ToString('o')
                foreach ($service in 'api', 'db', 'redis', 'proxy') {
                    $serviceLog = Invoke-Compose @('logs', '--no-color', '--timestamps', '--since', $since, $service) -AllowFailure
                    if ($LASTEXITCODE -eq 0) {
                        ($serviceLog -join "`n") | Set-Content -LiteralPath (Join-Path $infraRaw "$service.log") -Encoding utf8
                    }
                }
                $readyAfter = (Invoke-Https '/health/ready/').Status
                $infraJson = Join-Path $EvidenceDirectory "infrastructure-$count.json"
                uv run --locked python scripts/perf01_infrastructure.py --raw $infraRaw `
                    --samples (Join-Path $EvidenceDirectory "sampler-$count.jsonl") --workers $WebConcurrency `
                    --ready-status $readyAfter --events-alive $(if ($eventsAlive) { 'true' } else { 'false' }) `
                    --logs-out (Join-Path $EvidenceDirectory "infrastructure-$count") --output $infraJson | Out-Null
                $infraExit = $LASTEXITCODE
                $infrastructure = if (Test-Path -LiteralPath $infraJson) {
                    Get-Content -Raw -LiteralPath $infraJson | ConvertFrom-Json
                } else { 'no infrastructure evidence written' }
            }
            $parsed = @($samples | ForEach-Object { ConvertFrom-Json -InputObject $_ })
            $afterLoad = @{ resources = (& $stats); database = (& $dbSample); queues = (& $queueSample) }
            $reconciliation = $null
            $final = @($parsed | Where-Object { $_.PSObject.Properties.Name -contains 'reconciliation' }) | Select-Object -Last 1
            if ($final) {
                # End-to-end reconciliation: rows the database gained must equal the observations
                # the receipts report as inserted, and the wrong-token batch must have no receipt.
                $gained = ($afterLoad.database.persisted_numeric_observations + $afterLoad.database.persisted_state_observations) -
                    ($beforeLoad.database.persisted_numeric_observations + $beforeLoad.database.persisted_state_observations)
                $unauthorizedId = [string]$final.unauthorized_batch_id
                if ($unauthorizedId -notmatch '^[0-9a-f-]{36}$') { throw 'Malformed unauthorized batch identifier.' }
                $unauthorizedReceipts = [int]((Invoke-Compose @('exec', '-T', 'db', 'psql', '-U', 'ums', '-d', 'ums', '-Atc',
                    "select count(*) from edge_edgereceipt where batch_id = '$unauthorizedId'")) -join '')
                $reconciliation = [ordered]@{
                    benchmark = $final.reconciliation
                    database_rows_gained = $gained
                    receipts_report_inserted = $final.reconciliation.persisted
                    unauthorized_batch_receipts = $unauthorizedReceipts
                    matches = ($gained -eq $final.reconciliation.persisted -and $unauthorizedReceipts -eq 0)
                }
            }
            $results['https_benchmark']["devices_$count"] = @{
                profile = if ($MultiController) { $BenchmarkProfile } else { 'single-collector' }
                reconciliation = $reconciliation
                infrastructure = $infrastructure
                gunicorn = @{ workers = $WebConcurrency; threads = $GunicornThreads }
                production_memory_limits = ($BenchmarkDevices -eq 500)
                sampler = if ($sampler) { Get-Content -Raw -LiteralPath $summaryPath | ConvertFrom-Json } else { $null }
                before = $beforeLoad
                samples = $parsed
                after = $afterLoad
                exit_code = $loadExit
            }
            New-Item -ItemType Directory -Force -Path $EvidenceDirectory | Out-Null
            $results['https_benchmark'] | ConvertTo-Json -Depth 10 |
                Set-Content -LiteralPath (Join-Path $EvidenceDirectory 'https-benchmark.json') -Encoding utf8
            if ($loadExit -ne 0) { throw "The $count-device HTTPS benchmark failed." }
            if ($infraExit -eq 3) {
                throw "Infrastructure evidence is incomplete; the run cannot qualify (see infrastructure-$count.json)."
            }
            if ($infraExit -ne 0) {
                throw "Infrastructure failure during the load window (see infrastructure-$count.json)."
            }
            if ($reconciliation -and -not $reconciliation.matches) {
                throw "Database reconciliation failed: gained $($reconciliation.database_rows_gained), receipts inserted $($reconciliation.receipts_report_inserted), wrong-token receipts $($reconciliation.unauthorized_batch_receipts)."
            }
        }
        Remove-Item -LiteralPath $credentialPath

        # The benchmark can outlive a normal access token. Sign in again
        # with the same scoped fixture before checking private artifacts.
        $reportLogin = Invoke-Https '/api/v1/auth/login/' @('-H', 'Content-Type: application/json', '--data-binary', "@$loginBody")
        if ($reportLogin.Status -ne 200) { throw "Private report sign-in failed: $($reportLogin.Status)." }
        $auth = @('-H', "Authorization: Bearer $(($reportLogin.Body | ConvertFrom-Json).access)")
        $reportHeaders = $auth + @('-H', "X-Tenant-ID: $($fixture.tenant)",
            '-H', "X-Organization-ID: $($fixture.organization)")
        $reportSampleCount = if ($MultiController) { $BenchmarkDevices } else { 1 }
        $sampleTime = [DateTimeOffset]::Parse($results['https_benchmark']["devices_$reportSampleCount"].samples[0].observed_at)
        $requestPath = Join-Path $work 'report.json'
        @{
            definition_id = $fixture.definition
            output_format = 'CSV'
            parameters = @{
                device = $fixture.device; metric = $fixture.metric
                start = $sampleTime.AddMinutes(-1).ToString('o'); end = $sampleTime.AddSeconds(1).ToString('o')
            }
        } | ConvertTo-Json -Compress | Set-Content -LiteralPath $requestPath -Encoding ascii
        $submitted = Invoke-Https '/api/v1/reports/runs/' ($reportHeaders +
            @('-H', 'Content-Type: application/json', '--data-binary', "@$requestPath"))
        if ($submitted.Status -ne 202) { throw "Private report request failed: $($submitted.Status)." }
        $runId = ($submitted.Body | ConvertFrom-Json).id
        $deadline = (Get-Date).AddSeconds(90)
        do {
            $progress = Invoke-Https "/api/v1/reports/runs/$runId/" $reportHeaders
            if ($progress.Status -ne 200) { throw "Private report status failed: $($progress.Status)." }
            $reportRun = $progress.Body | ConvertFrom-Json
            if ($reportRun.run_state -eq 'FAILED') { throw 'Synthetic report generation failed.' }
            if ($reportRun.artifact_id) { break }
            Start-Sleep -Seconds 2
        } while ((Get-Date) -lt $deadline)
        if (-not $reportRun.artifact_id) { throw 'Timed out waiting for the private report.' }
        $reportRoute = "/api/v1/reports/artifacts/$($reportRun.artifact_id)/"
        if ((Invoke-Https $reportRoute).Status -ne 401) { throw 'Anonymous report download was not refused.' }
        $downloadPath = Join-Path $work 'benchmark-report.csv'
        $reportHash = {
            $status = & $curl -sS --connect-timeout 3 --max-time 30 --cacert $certificate @connect @reportHeaders -o $downloadPath -w '%{http_code}' "$https$reportRoute"
            if ($LASTEXITCODE -ne 0 -or $status -ne '200') { throw "Private report download failed: $status." }
            if (@(Get-Content -LiteralPath $downloadPath).Count -lt 2) { throw 'Private report had no observations.' }
            (Get-FileHash -LiteralPath $downloadPath -Algorithm SHA256).Hash
        }
        $beforeReportRestart = & $reportHash
        Invoke-Compose @('restart', 'api', 'operations-worker') | Out-Null
        Wait-Healthy 'api'
        $afterReportRestart = & $reportHash
        if ($afterReportRestart -ne $beforeReportRestart) { throw 'Private report changed after restart.' }
        $results['private_report'] = @{
            authorized_download = 200; anonymous_download = 401; sha256 = $afterReportRestart
            persisted_after_restart = $true
        }
    }
    Remove-Item -LiteralPath $loginBody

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

    # 11. Run the previous release against the current schema and return to the candidate.
    $results['application_rollback'] = 'not run'
    if ($RollbackImage) {
        $candidateId = & docker image inspect --format '{{.Id}}' $image
        if ($LASTEXITCODE -ne 0) { throw 'Could not inspect candidate image.' }
        $rollbackId = & docker image inspect --format '{{.Id}}' $RollbackImage
        if ($LASTEXITCODE -ne 0 -or -not $rollbackId -or $rollbackId -eq $candidateId) {
            throw 'Rollback requires a distinct, locally built release image.'
        }
        $switchResults = @()
        foreach ($releaseImage in $RollbackImage, $image) {
            (Get-Content -LiteralPath $script:envFile) -replace '^UMS_IMAGE=.*', "UMS_IMAGE=$releaseImage" |
                Set-Content -LiteralPath $script:envFile -Encoding ascii
            Invoke-Compose @('--profile', 'migrate', 'run', '--rm', 'migrate', 'python', 'manage.py', 'migrate', '--check') | Out-Null
            # The application rollback exercises the serving path. Keep the
            # database, Redis and already-qualified worker processes running.
            Invoke-Compose @('stop', 'proxy') | Out-Null
            Invoke-Compose @('up', '-d', 'schema-check', 'api', 'proxy') | Out-Null
            Wait-Healthy 'api'
            $apiId = (Invoke-Compose @('ps', '-q', 'api')) -join ''
            $running = & docker inspect --format '{{.Image}}' $apiId
            if ($LASTEXITCODE -ne 0) { throw 'Could not inspect running release image.' }
            $expected = if ($releaseImage -eq $RollbackImage) { $rollbackId } else { $candidateId }
            $readyStatus = (Invoke-Https '/health/ready/').Status
            if ($running -ne $expected -or $readyStatus -ne 200 -or (& $count) -ne $before) {
                throw 'Release switch failed its image identity, readiness, or persistence check.'
            }
            $switchResults += @{ image = $releaseImage; id = $running; ready = $readyStatus }
            $results['application_rollback'] = $switchResults
        }
    }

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
    if ($eventsProcess -and -not $eventsProcess.HasExited) {
        Stop-Process -Id $eventsProcess.Id -Force -ErrorAction SilentlyContinue  # never leave docker events running
    }
    $teardownExit = 0
    if ($ownsProject) {
        & docker compose -p $project -f $composeFile --env-file $script:envFile --profile migrate --profile backup down -v --remove-orphans
        $teardownExit = $LASTEXITCODE
        Write-Host "Teardown exit code: $teardownExit"
    }
    if (Test-Path -LiteralPath $work) {
        $separator = [IO.Path]::DirectorySeparatorChar
        $tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd($separator) + $separator
        $resolvedWork = (Resolve-Path -LiteralPath $work).ProviderPath
        if ($resolvedWork.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase) -and
            (Split-Path -Leaf $resolvedWork) -match '^common-ums-production-work\.[0-9a-f-]{36}$') {
            Remove-Item -LiteralPath $resolvedWork -Recurse -Force
        }
    }
    Pop-Location
    if ($teardownExit -ne 0) { throw "Qualification teardown failed with exit code $teardownExit." }
}
