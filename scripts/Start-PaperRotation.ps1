[CmdletBinding()]
param(
    [ValidateSet('Start', 'Status', 'Stop')]
    [string] $Action = 'Start',
    [string] $StateDb = 'cache\paper-rotation\rotation.db'
)

# A local, persistent Windows runner. This script never registers a scheduled
# task, changes .env, or controls a NAS container. The Python executor performs
# the broker, account, calendar, allocation and duplicate-order checks.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$workspace = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$python = Join-Path $workspace '.venv\Scripts\python.exe'
$runner = Join-Path $workspace 'paper_rotation.py'
$resolvedState = if ([System.IO.Path]::IsPathRooted($StateDb)) {
    [System.IO.Path]::GetFullPath($StateDb)
} else {
    [System.IO.Path]::GetFullPath((Join-Path $workspace $StateDb))
}
$runtimeDirectory = Split-Path -Parent $resolvedState
$pidPath = Join-Path $runtimeDirectory 'windows-runner.json'
$stdoutPath = Join-Path $runtimeDirectory 'runner.stdout.log'
$stderrPath = Join-Path $runtimeDirectory 'runner.stderr.log'

function Get-ManagedProcess($record) {
    if ($null -eq $record -or -not $record.pid) { return $null }
    $candidate = Get-CimInstance Win32_Process -Filter "ProcessId = $([int]$record.pid)" -ErrorAction SilentlyContinue
    if ($null -eq $candidate) { return $null }
    # A stale PID must never stop an unrelated process after Windows reuses it.
    if (-not [string]::Equals([string]$candidate.ExecutablePath, $python, [StringComparison]::OrdinalIgnoreCase)) {
        return $null
    }
    if (-not $candidate.CommandLine -or
        $candidate.CommandLine.IndexOf($runner, [StringComparison]::OrdinalIgnoreCase) -lt 0 -or
        $candidate.CommandLine.IndexOf($resolvedState, [StringComparison]::OrdinalIgnoreCase) -lt 0) {
        return $null
    }
    if ($record.started_at_utc) {
        $recordedStart = [DateTimeOffset]::Parse([string]$record.started_at_utc)
        $actualStart = [DateTimeOffset]$candidate.CreationDate
        if ([Math]::Abs(($actualStart - $recordedStart).TotalSeconds) -gt 2) { return $null }
    }
    return $candidate
}

function Read-RunnerRecord {
    if (-not (Test-Path -LiteralPath $pidPath -PathType Leaf)) { return $null }
    try { return Get-Content -LiteralPath $pidPath -Raw | ConvertFrom-Json }
    catch { throw "Cannot read runner identity file: $pidPath. No process was changed." }
}

function Write-RunnerStatus($record, $process) {
    [ordered]@{
        running = ($null -ne $process)
        pid = if ($null -ne $process) { $process.ProcessId } else { $null }
        state_db = $resolvedState
        stdout = $stdoutPath
        stderr = $stderrPath
        identity_file = $pidPath
    } | ConvertTo-Json
    if ((Test-Path -LiteralPath $python -PathType Leaf) -and (Test-Path -LiteralPath $runner -PathType Leaf) -and
        (Test-Path -LiteralPath $resolvedState -PathType Leaf)) {
        Push-Location $workspace
        try { & $python $runner status --state-db $resolvedState }
        finally { Pop-Location }
    }
}

# Serialize launch/status/stop operations across independent PowerShell windows.
$hash = [Security.Cryptography.SHA256]::Create()
try { $mutexKey = ([BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($resolvedState.ToLowerInvariant())))).Replace('-', '') }
finally { $hash.Dispose() }
$mutex = [Threading.Mutex]::new($false, "Local\TraderPaperRotation_$mutexKey")
$mutexHeld = $false
try {
    try { $mutexHeld = $mutex.WaitOne(0) }
    catch [Threading.AbandonedMutexException] { $mutexHeld = $true }
    if (-not $mutexHeld) { throw 'Another runner management command is in progress.' }

    $record = Read-RunnerRecord
    $managedProcess = Get-ManagedProcess $record
    if ($Action -eq 'Status') {
        Write-RunnerStatus $record $managedProcess
        return
    }
    if ($Action -eq 'Stop') {
        if ($null -eq $managedProcess) {
            if (Test-Path -LiteralPath $pidPath) { Remove-Item -LiteralPath $pidPath }
            Write-Output 'No matching paper rotation process is running.'
            return
        }
        Stop-Process -Id $managedProcess.ProcessId -ErrorAction Stop
        Wait-Process -Id $managedProcess.ProcessId -Timeout 15 -ErrorAction SilentlyContinue
        if (Get-ManagedProcess $record) { throw 'Paper rotation process has not stopped.' }
        Remove-Item -LiteralPath $pidPath
        Write-Output 'Paper rotation runner stopped. Existing paper holdings and orders were retained.'
        return
    }

    if ($null -ne $managedProcess) {
        Write-RunnerStatus $record $managedProcess
        return
    }
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Python virtual environment is missing: $python" }
    if (-not (Test-Path -LiteralPath $runner -PathType Leaf)) { throw "Paper execution CLI is missing: $runner" }
    if ([System.IO.Path]::GetExtension($resolvedState) -ne '.db') { throw 'StateDb must name a separate .db file.' }
    $legacyDbs = @((Join-Path $workspace 'ledger.db'), (Join-Path $workspace 'ledger-crypto.db'))
    if ($legacyDbs -contains $resolvedState) { throw 'Rotation state must be separate from either legacy trading ledger.' }

    $localBots = Get-CimInstance Win32_Process | Where-Object {
        $_.CommandLine -and $_.Name -match '^python(w)?\.exe$' -and
        ($_.CommandLine.IndexOf($runner, [StringComparison]::OrdinalIgnoreCase) -ge 0 -or
         ($_.ExecutablePath -eq $python -and $_.CommandLine -match '(?i)(?:^|[\\/\s"])main\.py(?:\s|"|$)'))
    }
    if ($localBots) { throw 'An existing local stock bot or rotation CLI process is present. Inspect it before launching another writer.' }

    New-Item -ItemType Directory -Path $runtimeDirectory -Force | Out-Null
    # Parent-process environment is restored after launch; the child retains
    # these paper-only values for its whole lifetime, including configuration.
    $forcedEnvironment = @{
        BROKER = 'alpaca'
        ALPACA_BASE_URL = 'https://paper-api.alpaca.markets'
        ALPACA_ALLOW_LIVE = '0'
        STOCK_STRATEGY = 'monthly_rotation'
        ENABLE_STOCKS = '1'
        ENABLE_CRYPTO = '0'
        ROTATION_DB_PATH = $resolvedState
        PYTHONUNBUFFERED = '1'
    }
    $previousEnvironment = @{}
    foreach ($name in $forcedEnvironment.Keys) {
        $previousEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $forcedEnvironment[$name], 'Process')
    }
    try {
        # Start-Process joins ArgumentList; quote paths explicitly for spaces.
        $arguments = @('"' + $runner + '"', 'run', '--state-db', '"' + $resolvedState + '"')
        $child = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $workspace `
            -WindowStyle Hidden -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath -PassThru
        $identity = [ordered]@{
            pid = $child.Id
            python = $python
            runner = $runner
            state_db = $resolvedState
            started_at_utc = $child.StartTime.ToUniversalTime().ToString('o')
        }
        $temporaryPidPath = $pidPath + '.tmp'
        $identity | ConvertTo-Json | Set-Content -LiteralPath $temporaryPidPath -Encoding UTF8
        Move-Item -LiteralPath $temporaryPidPath -Destination $pidPath -Force
    } finally {
        foreach ($name in $forcedEnvironment.Keys) {
            [Environment]::SetEnvironmentVariable($name, $previousEnvironment[$name], 'Process')
        }
    }

    # Process survival and a queryable state database are separate checks.
    $ready = $false
    for ($attempt = 0; $attempt -lt 10; $attempt++) {
        Start-Sleep -Seconds 1
        $child.Refresh()
        if ($child.HasExited) { throw "Runner exited with code $($child.ExitCode). Inspect $stderrPath and $stdoutPath." }
        if (Test-Path -LiteralPath $resolvedState -PathType Leaf) { $ready = $true; break }
    }
    Write-RunnerStatus (Read-RunnerRecord) (Get-ManagedProcess (Read-RunnerRecord))
    if (-not $ready) { Write-Warning 'Process is running, but its state database is not initialized yet. Inspect the logs before treating execution as ready.' }
} finally {
    if ($mutexHeld) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
