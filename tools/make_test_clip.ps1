# Builds samples/test_input.mp4: a 1920x1080 clip with three visually distinct scenes and
# Windows text-to-speech narration containing deliberate 2.5 s pauses (for silence cutting).
# Uses only Windows' built-in System.Speech and the installed ffmpeg; downloads nothing.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$out = Join-Path $root "samples"
New-Item -ItemType Directory -Force $out | Out-Null
$wav = Join-Path $out "narration.wav"
$mp4 = Join-Path $out "test_input.mp4"

Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$synth.Rate = 0
$ssml = @"
<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US">
Welcome to ClipForge, an automatic video editor running on your own computer.
<break time="2500ms"/>
First it transcribes every word, then it finds the scene changes.
<break time="2500ms"/>
Long pauses like the one you just heard are cut out automatically.
<break time="2500ms"/>
Finally it renders a vertical video with animated captions and exports an MP4.
</speak>
"@
$synth.SetOutputToWaveFile($wav)
$synth.SpeakSsml($ssml)
$synth.Dispose()

$dur = [double](& ffprobe -v error -show_entries format=duration -of csv=p=0 $wav)
$seg = [math]::Round($dur / 3, 3)
Write-Host "narration: $dur s; three scenes of $seg s"

& ffmpeg -hide_banner -loglevel error -y `
  -f lavfi -i "testsrc2=size=1920x1080:rate=30:duration=$seg" `
  -f lavfi -i "smptehdbars=size=1920x1080:rate=30:duration=$seg" `
  -f lavfi -i "mandelbrot=size=1920x1080:rate=30,trim=duration=$seg,setpts=PTS-STARTPTS" `
  -i $wav `
  -filter_complex "[0:v]format=yuv420p[a];[1:v]format=yuv420p[b];[2:v]format=yuv420p[c];[a][b][c]concat=n=3:v=1:a=0[v]" `
  -map "[v]" -map 3:a -c:v libx264 -preset veryfast -crf 20 -c:a aac -b:a 160k -ar 48000 -ac 2 -shortest $mp4
if ($LASTEXITCODE -ne 0) { throw "ffmpeg failed" }
Write-Host "wrote $mp4 (scene changes expected near $seg s and $([math]::Round(2*$seg,3)) s)"
