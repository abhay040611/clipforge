# Resume the regression suite: runs only the tests that did not finish, appending to run_log.txt.
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = 1
$root = Split-Path (Split-Path $PSScriptRoot); Set-Location $root
$log = "$PSScriptRoot\run_log.txt"
"===== RESUMED $(Get-Date -Format 'yyyy-MM-dd HH:mm')" | Add-Content $log
$tests = @(
  @{n="youtube_30min"; a="edit samples\audit\audit_30min.mp4 --type youtube --captions"},
  @{n="shorts_30min";  a="clips samples\audit\audit_30min.mp4 --count 3 --auto"}
)
foreach ($t in $tests) {
    $sw = [Diagnostics.Stopwatch]::StartNew()
    "===== TEST $($t.n): python -m engine $($t.a)" | Add-Content $log
    $out = & python -m engine $($t.a -split ' ') 2>&1 | Out-String
    $code = $LASTEXITCODE
    ($out -split "`n" | ? { $_ -notmatch 'huggingface|warnings.warn|symlinks|HF_TOKEN|degraded' }) -join "`n" | Add-Content $log
    "===== RESULT $($t.n): exit=$code secs=$([int]$sw.Elapsed.TotalSeconds)" | Add-Content $log
}
"===== TEST watch" | Add-Content $log
New-Item -ItemType Directory -Force input\podcast | Out-Null
Remove-Item input\_done\audit_watch.mp4, input\_failed\audit_watch.mp4 -ErrorAction SilentlyContinue
Copy-Item samples\audit\audit_podcast.mp4 input\podcast\audit_watch.mp4
$p = Start-Process python -ArgumentList "-m engine watch --interval 2" -NoNewWindow -PassThru -RedirectStandardOutput "$PSScriptRoot\watch.out" -RedirectStandardError "$PSScriptRoot\watch.err"
$deadline = (Get-Date).AddMinutes(5)
while ((Get-Date) -lt $deadline -and -not (Test-Path input\_done\audit_watch.mp4) -and -not (Test-Path input\_failed\audit_watch.mp4)) { Start-Sleep 2 }
Stop-Process -Id $p.Id -Force
Get-Content "$PSScriptRoot\watch.out" | Add-Content $log
"===== RESULT watch: done=$(Test-Path input\_done\audit_watch.mp4) failed=$(Test-Path input\_failed\audit_watch.mp4)" | Add-Content $log
"===== ALL DONE" | Add-Content $log
