# Hourly check, run by Windows Task Scheduler (owner decision 2026-12-18): back up to the primary
# restic repository (the R2 bucket) when the data has changed since the last good backup, so work
# done between the Sunday runs reaches the bucket within the hour.
#
#   pwsh -File scripts\backup_if_changed.ps1          back up if changed
#   pwsh -File scripts\backup_if_changed.ps1 -DryRun  say what it would do
#
# "Changed" means any of these is newer than data\.last_backup (written by scripts/backup.sh at
# the start of each good backup): the request log (every fetch appends to it), a file under
# data\processed (every parse writes there), data\manifest.d or data\review.
# Skipped, to be picked up the next hour, while any courtdelay command, the weekly refresh or
# another restic run is going: the weekly refresh backs up when its crawls end, and a backup
# taken halfway through a crawl would add a snapshot for files that are still changing.
param([switch]$DryRun)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$data = Join-Path $root 'data'
$logDir = Join-Path $data 'raw\refresh_logs'
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir 'hourly_backup.log'

function Write-Log([string]$line) {
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $line" | Tee-Object -FilePath $log -Append
}

$busy = Get-CimInstance Win32_Process |
    Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -match 'courtdelay|weekly_refresh\.ps1|restic' } |
    Where-Object { $_.CommandLine -notmatch 'backup_if_changed\.ps1' }
if ($busy) {
    Write-Log "skipped: busy ($(($busy | Select-Object -First 1).Name))"
    exit 0
}

$markerFile = Join-Path $data '.last_backup'
$last = if (Test-Path $markerFile) {
    [datetime]::Parse((Get-Content $markerFile -TotalCount 1).Trim(), $null,
        [Globalization.DateTimeStyles]::AdjustToUniversal -bor [Globalization.DateTimeStyles]::AssumeUniversal)
} else { [datetime]::MinValue }

$watched = @(Get-Item (Join-Path $data 'manifest.jsonl') -ErrorAction SilentlyContinue)
foreach ($dir in 'processed', 'manifest.d', 'review') {
    $p = Join-Path $data $dir
    if (Test-Path $p) { $watched += Get-ChildItem $p -Recurse -File }
}
$newest = $watched | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
if (-not $newest -or $newest.LastWriteTimeUtc -le $last) {
    # quiet: no log line for an hour with nothing to do
    exit 0
}

$what = "changed: $($newest.FullName.Substring($root.Length + 1)) at $($newest.LastWriteTimeUtc.ToString('u')), last backup $($last.ToString('u'))"
if ($DryRun) {
    Write-Log "would back up; $what"
    exit 0
}
Write-Log "backing up; $what"
# Git's bash, not the WSL launcher that plain `bash` resolves to on Windows
$gitBash = Join-Path (Split-Path -Parent (Split-Path -Parent (Get-Command git).Source)) 'bin\bash.exe'
$out = Join-Path $logDir "hourly_backup_$(Get-Date -Format 'yyyy-MM-dd_HHmm').log"
& $gitBash scripts/backup.sh hourly *> $out
$code = $LASTEXITCODE
if ($code -eq 0) {
    Remove-Item $out  # keep the detailed log only when something went wrong
    Write-Log 'backup finished'
} else {
    Write-Log "BACKUP FAILED, exit code $code; see $out"
}
exit $code
