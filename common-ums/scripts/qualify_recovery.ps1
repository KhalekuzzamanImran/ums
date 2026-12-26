[CmdletBinding()]
param(
    [string]$EvidenceDirectory = (Join-Path ([IO.Path]::GetTempPath()) "common-ums-recovery.$([Guid]::NewGuid())")
)

# Disposable backup and recovery qualification: WAL archiving, base backup, logical
# dump, primary loss, point-in-time recovery, logical restore and report-artifact
# restore. Only the `common-ums-recovery` Compose project is created and removed.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$project = 'common-ums-recovery'
$composeFile = 'infrastructure/docker/compose.recovery.yml'
$profiles = @('--profile', 'setup', '--profile', 'driver', '--profile', 'restore')
$timings = [ordered]@{}

function Invoke-Compose {
    param([string[]]$Arguments)
    & docker compose -p $project -f $composeFile @profiles @Arguments
    if ($LASTEXITCODE -ne 0) { throw "docker compose $($Arguments -join ' ') failed with exit code $LASTEXITCODE." }
}

function Invoke-Timed {
    param([string]$Name, [scriptblock]$Action)
    $watch = [Diagnostics.Stopwatch]::StartNew()
    & $Action
    $timings[$Name] = [math]::Round($watch.Elapsed.TotalSeconds, 2)
    Write-Host ("{0} completed in {1:N2}s" -f $Name, $timings[$Name])
}

function Invoke-Driver {
    param([string]$Phase)
    Invoke-Timed "driver_$Phase" { Invoke-Compose @('run', '--rm', '--no-deps', 'driver', $Phase) }
}

function Invoke-Sql {
    param([string]$Service, [string]$Database, [string]$Sql)
    $output = & docker compose -p $project -f $composeFile @profiles exec -T -u postgres $Service `
        psql -v ON_ERROR_STOP=1 -At -U ums_recovery -d $Database -c $Sql
    if ($LASTEXITCODE -ne 0) { throw "SQL on $Service failed: $Sql" }
    return ($output -join "`n").Trim()
}

Push-Location -LiteralPath (Join-Path $PSScriptRoot '..')
$overall = [Diagnostics.Stopwatch]::StartNew()
$ownsProject = $false
try {
    $existing = @(& docker ps -aq --filter "label=com.docker.compose.project=$project")
    if ($LASTEXITCODE -ne 0) { throw 'Could not verify recovery project ownership.' }
    if ($existing.Count -ne 0) { throw "The existing $project project blocks isolated recovery qualification." }
    if ([Environment]::OSVersion.Platform -eq 'Win32NT') {
        $memory = Get-CimInstance Win32_OperatingSystem
        Write-Host ("Host free memory {0:N1} GB of {1:N1} GB" -f ($memory.FreePhysicalMemory / 1MB), ($memory.TotalVisibleMemorySize / 1MB))
    } else {
        Write-Host ((Get-Content /proc/meminfo -TotalCount 3) -join '; ')
    }
    $bytes = New-Object byte[] 24
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $env:UMS_RECOVERY_DB_PASSWORD = [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
    $env:UMS_RECOVERY_DB_HOST = 'primary'
    $env:UMS_RECOVERY_DB_NAME = 'common_ums_recovery'
    $env:UMS_RECOVERY_TARGET_TIME = ''

    $ownsProject = $true
    Invoke-Compose @('up', '-d', '--wait', 'primary')
    Invoke-Compose @('run', '--rm', 'deps')
    Invoke-Driver 'verify'
    Invoke-Driver 'seed'

    # Logical backup (the production `backup` profile command) and its integrity check.
    Invoke-Timed 'logical_backup' {
        Invoke-Compose @('exec', '-T', '-u', 'postgres', 'primary', 'sh', '-ec',
            'pg_dump -U ums_recovery -d common_ums_recovery -Fc -f /backup/ums.dump && pg_restore --list /backup/ums.dump > /dev/null && ls -l /backup/ums.dump')
    }
    # Physical base backup for point-in-time recovery, plus the private report artifacts.
    Invoke-Timed 'base_backup' {
        Invoke-Compose @('exec', '-T', '-u', 'postgres', 'primary', 'sh', '-ec',
            'pg_basebackup -U ums_recovery -D /backup/base -Ft -z -X fetch -c fast && ls -l /backup/base')
    }
    Invoke-Driver 'archive_reports'
    Invoke-Driver 'mark_target'
    $targetTime = (& docker compose -p $project -f $composeFile @profiles run --rm --no-deps --entrypoint cat driver /qualification/target_time.txt) -join ''
    if (-not $targetTime) { throw 'Recovery target time was not recorded.' }
    Write-Host "Recovery target time $targetTime"

    # Simulated loss of the primary: no clean shutdown.
    Invoke-Compose @('kill', '-s', 'SIGKILL', 'primary')
    $rto = [Diagnostics.Stopwatch]::StartNew()
    $env:UMS_RECOVERY_TARGET_TIME = $targetTime.Trim()
    Invoke-Timed 'pitr_replay_and_promote' {
        Invoke-Compose @('up', '-d', 'restored')
        $deadline = (Get-Date).AddMinutes(20)
        while ($true) {
            $state = & docker compose -p $project -f $composeFile @profiles exec -T -u postgres restored `
                psql -At -U ums_recovery -d common_ums_recovery -c 'SELECT pg_is_in_recovery()'
            if ($LASTEXITCODE -eq 0 -and (($state -join '').Trim() -eq 'f')) { break }
            if ((Get-Date) -gt $deadline) { throw 'Restored server did not promote within 20 minutes.' }
            Start-Sleep -Seconds 2
        }
    }
    $env:UMS_RECOVERY_DB_HOST = 'restored'
    Invoke-Driver 'verify_pitr'
    $timings['pitr_rto_seconds'] = [math]::Round($rto.Elapsed.TotalSeconds, 2)

    # Logical restore into a new empty database (TimescaleDB pre/post restore procedure).
    Invoke-Timed 'logical_restore' {
        Invoke-Sql 'restored' 'common_ums_recovery' 'CREATE DATABASE common_ums_recovery_logical' | Out-Null
        Invoke-Sql 'restored' 'common_ums_recovery_logical' 'CREATE EXTENSION IF NOT EXISTS timescaledb; SELECT timescaledb_pre_restore();' | Out-Null
        & docker compose -p $project -f $composeFile @profiles exec -T -u postgres restored `
            pg_restore -U ums_recovery -d common_ums_recovery_logical --no-owner /backup/ums.dump
        $timings['pg_restore_exit_code'] = $LASTEXITCODE
        Invoke-Sql 'restored' 'common_ums_recovery_logical' 'SELECT timescaledb_post_restore();' | Out-Null
    }
    $env:UMS_RECOVERY_DB_NAME = 'common_ums_recovery_logical'
    Invoke-Driver 'verify_logical'
    Invoke-Driver 'restore_reports'
    $timings['database_sizes'] = Invoke-Sql 'restored' 'common_ums_recovery' "SELECT string_agg(datname || '=' || pg_size_pretty(pg_database_size(datname)), ', ') FROM pg_database WHERE datname LIKE 'common_ums_recovery%'"
    $timings['archived_segments'] = (& docker compose -p $project -f $composeFile @profiles exec -T restored sh -c 'ls /archive | wc -l') -join ''

    New-Item -ItemType Directory -Force -Path $EvidenceDirectory | Out-Null
    $files = (& docker compose -p $project -f $composeFile @profiles run --rm --no-deps --entrypoint sh driver -c 'ls /qualification/evidence') -split "`n"
    foreach ($file in $files | Where-Object { $_.Trim() }) {
        $content = & docker compose -p $project -f $composeFile @profiles run --rm --no-deps --entrypoint cat driver "/qualification/evidence/$($file.Trim())"
        Set-Content -LiteralPath (Join-Path $EvidenceDirectory $file.Trim()) -Value $content -Encoding utf8
    }
    $timings | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $EvidenceDirectory 'timings.json') -Encoding utf8
    $timings | ConvertTo-Json | Write-Host
    Write-Host "Evidence directory: $EvidenceDirectory"
    Write-Host ("Recovery qualification passed in {0:N1}s" -f $overall.Elapsed.TotalSeconds)
} catch {
    Write-Host "Recovery qualification failed: $_"
    if ($ownsProject) {
        & docker compose -p $project -f $composeFile @profiles logs --tail 60 primary restored
    }
    throw
} finally {
    if ($ownsProject) {
        & docker compose -p $project -f $composeFile @profiles down -v --remove-orphans
        foreach ($name in 'UMS_RECOVERY_DB_PASSWORD', 'UMS_RECOVERY_DB_HOST', 'UMS_RECOVERY_DB_NAME', 'UMS_RECOVERY_TARGET_TIME') {
            Remove-Item -Path "Env:$name" -ErrorAction SilentlyContinue
        }
    }
    Pop-Location
}
