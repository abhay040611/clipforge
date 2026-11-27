# Beginner launcher: pick a video, pick what you want, get a finished video. No commands needed.
# Started by "Edit My Video.bat" (double-click it, or drag video files onto it).
$Files = @($args)   # every dragged file arrives as its own argument
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot
Set-Location $root
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"
$env:PYTHONIOENCODING = "utf-8"
$Host.UI.RawUI.WindowTitle = "Video Editor"

function Say($text, $color = "White") { Write-Host $text -ForegroundColor $color }

# 1. Which video(s)?
$Files = @($Files | Where-Object { $_ -and (Test-Path $_) })
if (-not $Files.Count) {
    Add-Type -AssemblyName System.Windows.Forms
    $dlg = New-Object System.Windows.Forms.OpenFileDialog
    $dlg.Title = "Choose the video(s) you want to edit"
    $dlg.Filter = "Videos|*.mp4;*.mov;*.mkv;*.avi;*.webm;*.m4v|All files|*.*"
    $dlg.Multiselect = $true
    if ($dlg.ShowDialog() -ne "OK") { Say "No video chosen. Closing." Yellow; exit 0 }
    $Files = $dlg.FileNames
}

Say ""
Say "  ================  VIDEO EDITOR  ================" Cyan
Say "  Video(s): $($Files | ForEach-Object { Split-Path $_ -Leaf })"
Say ""
Say "  What do you want to make?" Cyan
Say "   1  YouTube video          (removes pauses, clean sound)"
Say "   2  Podcast                (gentle cuts, keeps natural pauses)"
Say "   3  Gaming video           (keeps 60fps and game sound)"
Say "   4  Reel / Short / TikTok  (vertical, big moving subtitles)"
Say "   5  Cut 3 Shorts out of a long video"
Say "   6  YouTube video + 3 Shorts (both)"
Say ""
do { $choice = Read-Host "  Type a number (1-6) and press Enter" } until ($choice -match '^[1-6]$')

$subs = $false
if ($choice -in "1", "2", "3", "6") {
    $a = Read-Host "  Add subtitles to the video? (y/n, Enter = no)"
    $subs = $a -match '^(y|yes|haan|ha|h)$'
}
$hindi = Read-Host "  Is the video in Hindi / Hinglish? (y/n, Enter = detect automatically)"
$lang = @()
if ($hindi -match '^(y|yes|haan|ha|h)$') { $lang = @("--language", "hi") }

$results = @()
foreach ($f in $Files) {
    Say ""
    Say "  >>> Working on $(Split-Path $f -Leaf) ... (this can take a few minutes, don't close this window)" Cyan
    $jobs = New-Object System.Collections.ArrayList
    $label = @{ "1" = "YouTube"; "2" = "Podcast"; "3" = "Gaming"; "4" = "Reel" }
    switch ($choice) {
        "1" { [void]$jobs.Add(@("edit", $f, "--type", "youtube")) }
        "2" { [void]$jobs.Add(@("edit", $f, "--type", "podcast")) }
        "3" { [void]$jobs.Add(@("edit", $f, "--type", "gaming")) }
        "4" { [void]$jobs.Add(@("edit", $f, "--type", "reels", "--platform", "shorts")) }
        "5" { [void]$jobs.Add(@("clips", $f, "--count", "3", "--auto")) }
        "6" { [void]$jobs.Add(@("edit", $f, "--type", "youtube")); [void]$jobs.Add(@("clips", $f, "--count", "3", "--auto")) }
    }
    foreach ($j in $jobs) {
        $engineArgs = @($j) + $lang
        if ($subs -and $j[0] -eq "edit" -and $j -notcontains "reels") { $engineArgs += "--captions" }
        python -m engine @engineArgs 2>&1 | ForEach-Object {
            $line = "$_"
            if ($line -match 'QC PASS') { Say "  OK  quality check passed" Green }
            elseif ($line -match 'QC FAIL') { Say "  !!  quality check FAILED (see details above)" Red }
            elseif ($line -match '^\[engine\] (Cut plan|Rendering|Done|Transcribed|Captions|Auto-picked|--- Clip)') { Say "      $($line -replace '^\[engine\] ','')" DarkGray }
            elseif ($line -match '\[FAIL\]|ERROR|Error|Traceback') { Say "      $line" Red }
        }
        $what = if ($j[0] -eq "clips") { "Shorts" } else { $label[$choice] }
        if (-not $what) { $what = "YouTube" }
        $results += [pscustomobject]@{ File = (Split-Path $f -Leaf); Job = $what; Ok = ($LASTEXITCODE -eq 0) }
    }
}

Say ""
Say "  ================  FINISHED  ================" Cyan
foreach ($r in $results) {
    if ($r.Ok) { Say "  DONE   $($r.File)  ($($r.Job))" Green } else { Say "  FAILED $($r.File)  ($($r.Job))  -> open Claude in this folder and say: 'check my last failed video'" Red }
}
Say ""
Say "  Your finished videos are in the 'output' folder (opening it now)." Cyan
Say "  Want to fine-tune by hand? Open DaVinci Resolve, open any project, then:" DarkGray
Say "     Workspace > Scripts > Utility > ClipForge Import Latest Edit" DarkGray
if (-not $env:CLIPFORGE_TEST) {  # automated tests skip the window + final pause
    Start-Process explorer.exe (Join-Path $root "output")
    Read-Host "  Press Enter to close"
}
