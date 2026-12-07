[CmdletBinding()]
param(
    [string]$EvidenceDirectory = (Join-Path ([IO.Path]::GetTempPath()) "common-ums-distributed.$([Guid]::NewGuid())"),
    [switch]$ThroughputOnly
)

# Disposable distributed Celery/Redis qualification with deterministic fault injection.
# Only the `common-ums-distributed` Compose project is created, inspected and removed.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$project = 'common-ums-distributed'
$composeFile = 'infrastructure/docker/compose.distributed.yml'
$profiles = @('--profile', 'setup', '--profile', 'driver', '--profile', 'workers')

function Invoke-Compose {
    param([string[]]$Arguments)
    & docker compose -p $project -f $composeFile @profiles @Arguments
    if ($LASTEXITCODE -ne 0) { throw "docker compose $($Arguments -join ' ') failed with exit code $LASTEXITCODE." }
}

function Invoke-Driver {
    param([string]$Phase, [switch]$NoDeps)
    $extra = @('run', '--rm')
    if ($NoDeps) { $extra += '--no-deps' }
    $started = Get-Date
    Invoke-Compose ($extra + @('driver', $Phase))
    Write-Host ("Phase {0} completed in {1:N1}s" -f $Phase, ((Get-Date) - $started).TotalSeconds)
}

function Start-DriverDetached {
    param([string]$Phase, [string]$Name)
    Invoke-Compose @('run', '-d', '--name', $Name, 'driver', $Phase) | Out-Null
}

function Wait-Marker {
    param([string]$Service, [string]$Path, [int]$TimeoutSeconds = 120)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $value = & docker compose -p $project -f $composeFile @profiles exec -T $Service sh -c "cat $Path 2>/dev/null || true"
        if ($LASTEXITCODE -eq 0 -and $value) { return ($value -join '').Trim() }
        Start-Sleep -Seconds 1
    }
    throw "Timed out waiting for $Path."
}

function Wait-Container {
    param([string]$Name, [int]$TimeoutSeconds = 600)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $status = & docker inspect --format '{{.State.Status}} {{.State.ExitCode}}' $Name
        if ($status -like 'exited *') {
            & docker logs --tail 40 $Name
            $code = [int]($status.Split(' ')[1])
            & docker rm $Name | Out-Null
            if ($code -ne 0) { throw "$Name exited with code $code." }
            return
        }
        Start-Sleep -Seconds 2
    }
    throw "$Name did not finish within $TimeoutSeconds seconds."
}

function Get-ServiceForWorker {
    param([string]$Worker)
    if ($Worker -like 'worker-a@*') { return 'worker-a' }
    if ($Worker -like 'worker-b@*') { return 'worker-b' }
    throw "Unexpected worker identity $Worker."
}

function Save-Evidence {
    $files = @(& docker compose -p $project -f $composeFile @profiles exec -T beat sh -c 'ls /qualification/evidence')
    if ($LASTEXITCODE -ne 0) { throw 'Could not list distributed evidence.' }
    New-Item -ItemType Directory -Force -Path $EvidenceDirectory | Out-Null
    foreach ($file in $files) {
        if ($file -cnotmatch '^[a-z0-9_]+\.json$') { throw 'Unexpected evidence filename.' }
        $content = & docker compose -p $project -f $composeFile @profiles exec -T beat cat "/qualification/evidence/$file"
        if ($LASTEXITCODE -ne 0) { throw "Could not read distributed evidence $file." }
        Set-Content -LiteralPath (Join-Path $EvidenceDirectory $file) -Value $content -Encoding utf8
    }
    Write-Host "Evidence directory: $EvidenceDirectory"
}

Push-Location -LiteralPath (Join-Path $PSScriptRoot '..')
$overall = [Diagnostics.Stopwatch]::StartNew()
$ownsProject = $false
try {
    $existing = @(& docker ps -aq --filter "label=com.docker.compose.project=$project")
    if ($LASTEXITCODE -ne 0) { throw 'Could not verify distributed project ownership.' }
    if ($existing.Count -ne 0) { throw "Inspect and remove the existing $project project before rerunning." }
    $memory = Get-CimInstance Win32_OperatingSystem
    Write-Host ("Host free memory {0:N1} GB of {1:N1} GB" -f ($memory.FreePhysicalMemory / 1MB), ($memory.TotalVisibleMemorySize / 1MB))
    $bytes = New-Object byte[] 24
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $env:UMS_DISTRIBUTED_DB_PASSWORD = [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
    $env:UMS_LICENSE_KEYS = '{}'

    $ownsProject = $true
    Invoke-Compose @('up', '-d', '--wait', 'postgres', 'redis')
    Invoke-Compose @('run', '--rm', 'deps')
    Invoke-Driver 'verify'
    Invoke-Driver 'seed'
    $env:UMS_LICENSE_KEYS = (& docker compose -p $project -f $composeFile @profiles run --rm --entrypoint cat driver /qualification/license_keys.json) -join ''
    Invoke-Compose @('up', '-d', 'worker-a', 'worker-b', 'modbus-worker', 'modbus-sim', 'beat')
    Start-Sleep -Seconds 15
    Invoke-Driver 'registration'
    Invoke-Driver 'observability_baseline'
    Invoke-Driver 'alerts'
    if (-not $ThroughputOnly) {

        # Worker crash while generate_report is blocked on a held row lock.
        Start-DriverDetached 'report_crash' 'ums-dist-crash'
        $holder = Wait-Marker 'beat' '/qualification/report_crash.ready' 180
        $victim = Get-ServiceForWorker $holder
        Write-Host "Killing $victim ($holder) during report generation"
        Invoke-Compose @('kill', '-s', 'SIGKILL', $victim)
        Invoke-Driver 'observability_degraded'
        Invoke-Compose @('exec', '-T', 'beat', 'touch', '/qualification/report_crash.release')
        Invoke-Compose @('start', $victim)
        Wait-Container 'ums-dist-crash'

        # Permission revoked after the run is queued and claimed, before generation proceeds.
        Start-DriverDetached 'hold_revocation' 'ums-dist-revoke'
        Wait-Marker 'beat' '/qualification/report_revocation.ready' 180 | Out-Null
        Invoke-Driver 'revoke_analyst_source'
        Invoke-Compose @('exec', '-T', 'beat', 'touch', '/qualification/report_revocation.release')
        Wait-Container 'ums-dist-revoke'
        Invoke-Driver 'report_revocation_check'
        Invoke-Driver 'restore_analyst_source'

        Invoke-Driver 'maintenance'
        Invoke-Driver 'monitors'
        Invoke-Driver 'missing_window'
        Invoke-Driver 'calculations'
        Invoke-Driver 'collection_late'

        # Scheduler restarts around a due slot must not duplicate the slot's run.
        Invoke-Driver 'schedule_due'
        Invoke-Compose @('restart', 'beat')
        Start-Sleep -Seconds 5
        Invoke-Compose @('restart', 'beat')
        Invoke-Driver 'schedule_verify'

        # Broker interruption: publication fails, durable database work is recovered.
        $outage = [Diagnostics.Stopwatch]::StartNew()
        Invoke-Compose @('stop', 'redis')
        Invoke-Driver 'broker_outage' -NoDeps
        Invoke-Compose @('start', 'redis')
        Write-Host ("Redis outage window {0:N1}s from stop to start" -f $outage.Elapsed.TotalSeconds)
        Invoke-Driver 'broker_recovery'
        Invoke-Driver 'observability'
    }
    # Bounded bursts of production tasks: throughput, queue depth and recovery to idle.
    Invoke-Driver 'throughput'
    Invoke-Driver 'observability_after_burst'

    Save-Evidence
    $scope = if ($ThroughputOnly) { 'Focused distributed throughput' } else { 'Distributed qualification' }
    Write-Host ("{0} passed in {1:N1}s" -f $scope, $overall.Elapsed.TotalSeconds)
} catch {
    Write-Host "Distributed qualification failed: $_"
    if ($ownsProject) {
        try { Save-Evidence } catch { Write-Warning "Could not export partial evidence: $_" }
        foreach ($service in @('worker-a', 'worker-b', 'beat')) {
            Write-Host "--- $service log tail ---"
            & docker compose -p $project -f $composeFile @profiles logs --no-color --tail 40 $service
        }
    }
    throw
} finally {
    if ($ownsProject) {
        & docker compose -p $project -f $composeFile @profiles down -v --remove-orphans
        Write-Host "Teardown exit code: $LASTEXITCODE"
        Remove-Item Env:UMS_DISTRIBUTED_DB_PASSWORD, Env:UMS_LICENSE_KEYS -ErrorAction SilentlyContinue
    }
    Pop-Location
}
