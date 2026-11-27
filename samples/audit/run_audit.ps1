# Runs every engine profile on the audit media; logs exit code + time per test, then measurements.
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = 1
$root = Split-Path (Split-Path $PSScriptRoot)
Set-Location $root
$log = "$PSScriptRoot\run_log.txt"
"" | Set-Content $log
$tests = @(
  @{n="youtube";        a="edit samples\audit\audit_talk.mp4 --type youtube"},
  @{n="podcast";        a="edit samples\audit\audit_podcast.mp4 --type podcast"},
  @{n="gaming";         a="edit samples\audit\audit_game.mp4 --type gaming"},
  @{n="reels";          a="edit samples\audit\audit_talk.mp4 --type reels --platform shorts"},
  @{n="reels_crop";     a="edit samples\audit\audit_talk.mp4 --type reels --platform tiktok --reframe crop"},
  @{n="vertical_to_yt"; a="edit samples\audit\audit_vertical.mp4 --type youtube --reframe blur"},
  @{n="youtube_long";   a="edit samples\audit\audit_long.mp4 --type youtube --captions"},
  @{n="shorts_auto";    a="clips samples\audit\audit_long.mp4 --count 3 --auto"},
  @{n="shorts_claude";  a="clips samples\audit\audit_long.mp4 --clips-file samples\audit\claude_clips.json"},
  @{n="sync30";         a="edit samples\audit\audit_sync30.mp4 --type youtube"},
  @{n="sync60";         a="edit samples\audit\audit_sync60.mp4 --type gaming"},
  @{n="sync30_reels";   a="edit samples\audit\audit_sync30.mp4 --type reels --no-captions"},
  @{n="synclong_50cuts";a="edit samples\audit\audit_synclong.mp4 --type youtube"},
  @{n="real_hindi_reels";   a="edit samples\audit\real\real_hindi.mp4 --type reels --platform shorts"},
  @{n="real_hindi_youtube"; a="edit samples\audit\real\real_hindi.mp4 --type youtube --reframe blur"},
  @{n="youtube_30min";      a="edit samples\audit\audit_30min.mp4 --type youtube --captions"},
  @{n="shorts_30min";       a="clips samples\audit\audit_30min.mp4 --count 3 --auto"}
)
foreach ($t in $tests) {
    $sw = [Diagnostics.Stopwatch]::StartNew()
    "===== TEST $($t.n): python -m engine $($t.a)" | Add-Content $log
    $out = & python -m engine $($t.a -split ' ') 2>&1 | Out-String
    $code = $LASTEXITCODE
    ($out -split "`n" | ? { $_ -notmatch 'huggingface|warnings.warn|symlinks|HF_TOKEN|degraded' }) -join "`n" | Add-Content $log
    "===== RESULT $($t.n): exit=$code secs=$([int]$sw.Elapsed.TotalSeconds)" | Add-Content $log
}

# Watch-folder test: drop a file, run the watcher until it is processed (max 5 min)
"===== TEST watch" | Add-Content $log
New-Item -ItemType Directory -Force input\podcast | Out-Null
Copy-Item samples\audit\audit_podcast.mp4 input\podcast\audit_watch.mp4
$p = Start-Process python -ArgumentList "-m engine watch --interval 2" -NoNewWindow -PassThru -RedirectStandardOutput "$PSScriptRoot\watch.out" -RedirectStandardError "$PSScriptRoot\watch.err"
$deadline = (Get-Date).AddMinutes(5)
while ((Get-Date) -lt $deadline -and -not (Test-Path input\_done\audit_watch.mp4) -and -not (Test-Path input\_failed\audit_watch.mp4)) { Start-Sleep 2 }
Stop-Process -Id $p.Id -Force
Get-Content "$PSScriptRoot\watch.out" | Add-Content $log
"===== RESULT watch: done=$(Test-Path input\_done\audit_watch.mp4) failed=$(Test-Path input\_failed\audit_watch.mp4)" | Add-Content $log
"===== ALL DONE" | Add-Content $log
