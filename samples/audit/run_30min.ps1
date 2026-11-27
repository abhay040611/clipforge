# 30-minute stress test: build a ~31 min 1080p30 talk video, edit it (YouTube + captions), cut 3 Shorts, measure.
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = 1
$root = Split-Path (Split-Path $PSScriptRoot); Set-Location $root
$log = "$PSScriptRoot\run_30min_log.txt"; "" | Set-Content $log
function Step($name, [scriptblock]$b) {
    $sw = [Diagnostics.Stopwatch]::StartNew(); "===== $name" | Add-Content $log
    $out = & $b 2>&1 | Out-String
    ($out -split "`n" | ? { $_ -notmatch 'huggingface|warnings.warn|symlinks|HF_TOKEN|degraded' }) -join "`n" | Add-Content $log
    "===== DONE $name exit=$LASTEXITCODE secs=$([int]$sw.Elapsed.TotalSeconds)" | Add-Content $log
}
Step "build" { ffmpeg -hide_banner -loglevel error -y -stream_loop 27 -i samples\audit\talk.wav -f lavfi -i "testsrc2=s=1920x1080:r=30" -map 1:v -map 0:a -shortest -c:v libx264 -preset ultrafast -crf 28 -c:a aac samples\audit\audit_30min.mp4; ffprobe -v error -show_entries format=duration -of csv=p=0 samples\audit\audit_30min.mp4 }
Step "youtube_30min" { python -m engine edit samples\audit\audit_30min.mp4 --type youtube --captions }
Step "shorts_30min" { python -m engine clips samples\audit\audit_30min.mp4 --count 3 --auto }
Step "export_check" { python samples\audit\analyze.py export output\youtube\audit_30min_youtube.mp4 }
"===== ALL DONE" | Add-Content $log
