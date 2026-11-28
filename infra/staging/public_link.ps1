# Public link for the local staging site through a free Cloudflare quick tunnel (no account).
#   powershell -ExecutionPolicy Bypass -File infra\staging\public_link.ps1          # start / renew, prints the link
#   powershell -ExecutionPolicy Bypass -File infra\staging\public_link.ps1 -Stop    # close the public link
# The link (https://<random>.trycloudflare.com) works while this PC is on with Docker running; it changes whenever the
# tunnel restarts, so run this again after a reboot. Needs work\tools\cloudflared\cloudflared.exe.
param([switch]$Stop)
$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$exe = Join-Path $root "work\tools\cloudflared\cloudflared.exe"
$state = Join-Path $root "infra\staging\state"
$envFile = Join-Path $root "infra\prod\prod.env"
$compose = @("compose", "-f", (Join-Path $root "infra\compose.prod.yml"), "--env-file", $envFile, "--profile", "staging")
New-Item -ItemType Directory -Force $state | Out-Null

function Set-PublicUrl([string]$url) {
    $lines = Get-Content $envFile | Where-Object { $_ -notmatch '^PUBLIC_URL=' }
    if ($url) { $lines += "PUBLIC_URL=$url" }
    Set-Content -Path $envFile -Value $lines -Encoding utf8
}

$old = Get-Process cloudflared -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe }
$old | Stop-Process -Force
$old | ForEach-Object { $_.WaitForExit(10000) | Out-Null }
if ($Stop) {
    Set-PublicUrl ""
    docker @compose up -d --wait | Out-Null
    Write-Output "Public link closed. Local site: https://localhost:8443"
    exit 0
}

# a new log file per run: the link is read from this run's log only (never a previous tunnel's)
Get-ChildItem $state -Filter "tunnel*.log" -ErrorAction SilentlyContinue | Remove-Item -ErrorAction SilentlyContinue
$log = Join-Path $state ("tunnel-{0}.log" -f (Get-Date -Format "yyyyMMdd-HHmmss"))
# Started by Windows (WMI), not as a child of this shell: it keeps running after this window or session closes,
# and it writes its own log, so no console pipe is held open.
$cmd = "`"$exe`" tunnel --url http://127.0.0.1:8090 --no-autoupdate --logfile `"$log`""
$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmd }
if ($r.ReturnValue -ne 0) { throw "could not start cloudflared (code $($r.ReturnValue))" }
$url = $null
for ($i = 0; $i -lt 60 -and -not $url; $i++) {
    Start-Sleep 1
    if (Test-Path $log) { $m = Select-String -Path $log -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' | Select-Object -First 1 }
    if ($m) { $url = $m.Matches[0].Value }
}
if (-not $url) { throw "No tunnel link after 60 s; see $log" }
Set-PublicUrl $url
docker @compose up -d --wait | Out-Null   # API, workers, proxy pick up the new address (bucket CORS too)
Set-Content -Path (Join-Path $state "public_url.txt") -Value $url -Encoding utf8
Write-Output "PUBLIC LINK: $url"
