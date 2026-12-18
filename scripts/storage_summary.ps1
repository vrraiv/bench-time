# Storage report for the Sunday summary (owner decision 2026-12-18): the size of each R2 bucket in
# the account, the account total against the 10 GB-month free allowance (shared by every bucket in
# the account, not just this project's), and the size of the secondary backup folder.
#
#   pwsh -File scripts\storage_summary.ps1
#
# Reads bucket sizes with wrangler (the owner's Cloudflare login on this machine); no restic
# password is needed. Prints one line per item; never fails the weekly run (exit 0 always).
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$site = Join-Path $root 'site'
$freeGB = 10

function ConvertTo-Bytes([string]$text) {
    # wrangler prints sizes like "616 kB", "329 MB", "1.22 GB" (decimal units)
    if ($text -notmatch '([\d.]+)\s*(B|kB|KB|MB|GB|TB)') { return $null }
    # PowerShell hash keys ignore case, so "kB" and "KB" are one key
    $mult = @{ B = 1; KB = 1e3; MB = 1e6; GB = 1e9; TB = 1e12 }[$Matches[2]]
    return [double]$Matches[1] * $mult
}

Push-Location $site
try {
    $names = npx wrangler r2 bucket list 2>$null | Select-String '^name:\s+(\S+)' |
        ForEach-Object { $_.Matches[0].Groups[1].Value }
    if (-not $names) {
        'R2 storage: could not list buckets (wrangler not logged in?)'
    } else {
        $total = 0.0
        $parts = foreach ($n in $names) {
            $line = npx wrangler r2 bucket info $n 2>$null | Select-String 'bucket_size:\s+(.+)$'
            $bytes = if ($line) { ConvertTo-Bytes $line.Matches[0].Groups[1].Value } else { $null }
            if ($null -eq $bytes) { "$n ?" } else { $total += $bytes; '{0} {1:N2} GB' -f $n, ($bytes / 1e9) }
        }
        $ours = $parts | Where-Object { $_ -like 'bench-time-*' }
        $flag = if ($total / 1e9 -gt $freeGB) { '; OVER the free allowance, billed per GB-month above it' } else { '' }
        'R2 storage (this project): ' + ($ours -join ', ')
        'R2 storage (whole account): {0:N2} GB of the {1} GB-month free allowance{2}' -f ($total / 1e9), $freeGB, $flag
    }
} finally {
    Pop-Location
}

$secondary = [Environment]::GetEnvironmentVariable('COURTDELAY_RESTIC_SECONDARY')
if ($secondary -and (Test-Path $secondary)) {
    $bytes = (Get-ChildItem $secondary -Recurse -File | Measure-Object Length -Sum).Sum
    'Secondary backup folder: {0:N2} GB' -f ($bytes / 1e9)
}
exit 0
