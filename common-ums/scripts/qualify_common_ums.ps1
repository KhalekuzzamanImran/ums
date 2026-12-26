[CmdletBinding()]
param(
    [ValidateSet('all', 'postgres', 'timescale', 'bms-timescale', 'indicator-alert', 'runtime-maintenance', 'provider-receipt', 'equipment-analytics', 'dashboards-reports', 'performance', 'migration-upgrade', 'ingestion')]
    [string]$Stage = 'all'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)

    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Program failed with exit code $LASTEXITCODE."
    }
}

$environmentNames = @('COMMON_UMS_QUALIFICATION_DB_PASSWORD', 'DATABASE_URL')
$previousEnvironment = @{}
foreach ($name in $environmentNames) {
    $previousEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}

Push-Location -LiteralPath (Join-Path $PSScriptRoot '..')
try {
    $project = 'common-ums-qualification'
    $projectLabel = "label=com.docker.compose.project=$project"
    $serviceLabel = 'label=com.docker.compose.service=postgres'
    $findContainer = @('ps', '-q', '--filter', $projectLabel, '--filter', $serviceLabel)
    $containers = @(Invoke-Checked docker $findContainer)
    if ($containers.Count -eq 0) {
        $existing = @(Invoke-Checked docker @('ps', '-aq', '--filter', $projectLabel))
        if ($existing.Count -ne 0) {
            throw 'Inspect the stopped qualification project before retrying.'
        }
        $bytes = New-Object byte[] 24
        $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
        try {
            $rng.GetBytes($bytes)
        } finally {
            $rng.Dispose()
        }
        $env:COMMON_UMS_QUALIFICATION_DB_PASSWORD = [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
        Invoke-Checked docker @(
            'compose', '-p', $project, '-f', 'infrastructure/docker/compose.qualification.yml',
            'up', '-d', '--wait', '--no-recreate'
        )
        $containers = @(Invoke-Checked docker $findContainer)
    }
    if ($containers.Count -ne 1) {
        throw 'Expected exactly one running qualification PostgreSQL container.'
    }
    $container = $containers[0]
    $binding = @(Invoke-Checked docker @('port', $container, '5432/tcp'))
    $health = Invoke-Checked docker @('inspect', '--format', '{{.State.Health.Status}}', $container)
    $image = Invoke-Checked docker @('inspect', '--format', '{{.Config.Image}}', $container)
    $storage = Invoke-Checked docker @('inspect', '--format', '{{json .HostConfig.Tmpfs}}', $container)
    if ($binding.Count -ne 1 -or $binding[0] -cne '127.0.0.1:55432' -or
        $health -cne 'healthy' -or $image -cne 'timescale/timescaledb:2.32.1-pg17' -or
        $storage -notmatch '"/var/lib/postgresql/data"\s*:') {
        throw 'Qualification container failed loopback, health, image, or disposable storage verification.'
    }
    $password = Invoke-Checked docker @('exec', $container, 'printenv', 'POSTGRES_PASSWORD')
    if ($password -isnot [string] -or $password -cnotmatch '\A[a-zA-Z0-9._~-]+\z') {
        throw 'The disposable project password must use URL-safe characters.'
    }
    $env:DATABASE_URL = "postgresql://common_ums_qualification:${password}@127.0.0.1:55432/common_ums_qualification"
    $root = (Get-Location).ProviderPath
    $coverageDirectory = Join-Path ([IO.Path]::GetTempPath()) "common-ums-qualification.$([Guid]::NewGuid())"
    New-Item -Path $coverageDirectory -ItemType Directory | Out-Null
    Write-Host "Coverage data directory: $coverageDirectory"

    $runnerImage = 'ghcr.io/astral-sh/uv@sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca'
    $runnerCommand = @(
        'mkdir -p /tmp/common-ums-source/backend'
        'cp pyproject.toml uv.lock /tmp/common-ums-source'
        ('cp -r backend/api backend/apps backend/collectors backend/config backend/libs ' +
            'backend/tests backend/benchmarks backend/workers backend/__init__.py backend/manage.py ' +
            '/tmp/common-ums-source/backend')
        'cd /tmp/common-ums-source'
        'uv sync --locked --extra dev --no-install-project'
        'exec uv run --locked --no-sync python /workspace/runner.py $1'
    ) -join ' && '
    # Pass benchmark tunables (UMS_BENCH_*) through by name only.
    $benchmarkEnvironment = @(
        Get-ChildItem Env: | Where-Object { $_.Name -like 'UMS_BENCH_*' } |
            ForEach-Object { '--env'; $_.Name }
    )
    $dockerArguments = @(
        'run', '--rm', '--network', "container:$container",
        '--workdir', '/workspace', '--entrypoint', 'sh',
        '--mount', "type=bind,source=$root\backend,target=/workspace/backend,readonly",
        '--mount', "type=bind,source=$root\pyproject.toml,target=/workspace/pyproject.toml,readonly",
        '--mount', "type=bind,source=$root\uv.lock,target=/workspace/uv.lock,readonly",
        '--mount', "type=bind,source=$root\scripts\qualify_common_ums_runner.py,target=/workspace/runner.py,readonly",
        '--mount', "type=bind,source=$coverageDirectory,target=/qualification",
        '--env', 'DATABASE_URL', '--env', 'PYTHONPATH=/tmp/common-ums-source/backend',
        '--env', 'UV_PROJECT_ENVIRONMENT=/tmp/common-ums-venv',
        '--env', 'REDIS_CACHE_URL=redis://127.0.0.1:1/0',
        '--env', 'REDIS_BROKER_URL=redis://127.0.0.1:1/1',
        '--env', 'CELERY_RESULT_BACKEND=redis://127.0.0.1:1/2',
        '--env', 'REPORT_STORAGE_ROOT=/tmp/common-ums-reports'
    ) + $benchmarkEnvironment + @($runnerImage, '-ec', $runnerCommand, 'qualification', $Stage)
    Invoke-Checked docker $dockerArguments
} finally {
    foreach ($name in $environmentNames) {
        [Environment]::SetEnvironmentVariable($name, $previousEnvironment[$name], 'Process')
    }
    Pop-Location
}
