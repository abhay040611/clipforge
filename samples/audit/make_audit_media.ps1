# Builds the integration-audit test media in samples\audit\ (Windows TTS + ffmpeg test patterns).
$ErrorActionPreference = "Stop"
$dir = "$PSScriptRoot"
Add-Type -AssemblyName System.Speech

function Say-ToWav($text, $path) {
    $s = New-Object System.Speech.Synthesis.SpeechSynthesizer
    $s.Rate = 1
    $s.SetOutputToWaveFile($path)
    $s.Speak($text)
    $s.Dispose()
}

# Speech with fillers and pauses of varied length (0.4s, 1.5s, 3s)
$lines = @(
  "Here is the biggest secret about video editing.",
  "Um, most people never learn it.",
  "If you cut every pause, your videos feel twice as fast.",
  "Uh, try it today and watch your retention grow.",
  "The first three seconds decide whether anyone keeps watching.",
  "Start with a bold claim, a number, or a question.",
  "Never open with a long introduction about yourself.",
  "Um, captions matter more than you think, because most people watch on mute.",
  "Loudness should sit around minus fourteen L U F S for social platforms.",
  "Gaming videos need high frame rates, so keep sixty frames per second.",
  "Podcasts should keep natural pauses, or they sound robotic.",
  "Uh, finally, always check your export before you upload it."
)
$pauses = @(0.4, 1.5, 3.0)
$parts = @()
for ($i = 0; $i -lt $lines.Count; $i++) {
    $w = "$dir\tts_$i.wav"; Say-ToWav $lines[$i] $w; $parts += $w
    $p = $pauses[$i % 3]; $sil = "$dir\sil_$i.wav"
    ffmpeg -hide_banner -loglevel error -y -f lavfi -t $p -i "anullsrc=r=22050:cl=mono" $sil; $parts += $sil
}
$list = "$dir\concat.txt"
($parts | % { "file '$($_.Replace('\','/'))'" }) | Set-Content -Encoding ascii $list
ffmpeg -hide_banner -loglevel error -y -f concat -safe 0 -i $list -ar 48000 "$dir\talk.wav"

# ~1 min talking video (youtube / reels / podcast)
ffmpeg -hide_banner -loglevel error -y -f lavfi -i "testsrc2=s=1920x1080:r=30" -i "$dir\talk.wav" -map 0:v -map 1:a -shortest -c:v libx264 -preset veryfast -c:a aac "$dir\audit_talk.mp4"

# ~4 min long video for Shorts (talk repeated 4x with a louder middle section)
ffmpeg -hide_banner -loglevel error -y -stream_loop 3 -i "$dir\talk.wav" -af "volume='if(between(t,90,150),1.6,1)':eval=frame" "$dir\long.wav"
ffmpeg -hide_banner -loglevel error -y -f lavfi -i "testsrc2=s=1920x1080:r=30" -i "$dir\long.wav" -map 0:v -map 1:a -shortest -c:v libx264 -preset veryfast -c:a aac "$dir\audit_long.mp4"

# 60fps gaming clip, 40s: game audio bursts with 6s dead air at 15-21s
ffmpeg -hide_banner -loglevel error -y -f lavfi -i "testsrc2=s=1920x1080:r=60:d=40" `
  -f lavfi -i "aevalsrc='(0.3*sin(2*PI*220*t)+0.2*sin(2*PI*660*t)*gt(mod(t,1),0.5))*not(between(t,15,21))':s=48000:d=40" `
  -c:v libx264 -preset veryfast -c:a aac -shortest "$dir\audit_game.mp4"

# A/V sync clip, 30fps + 60fps: white flash (3 frames) + 1kHz beep (0.1s) at irregular times, silence between
$beeps = @(1.0, 3.3, 4.6, 8.1, 9.4, 13.0, 14.2, 17.9, 19.1, 23.4, 24.9, 28.0)
$a = ($beeps | % { "between(t,$_,$($_ + 0.1))" }) -join "+"
foreach ($fps in 30, 60) {
    ffmpeg -hide_banner -loglevel error -y -f lavfi -i "color=c=0x202020:s=1280x720:r=$($fps):d=30" `
      -f lavfi -i "aevalsrc='0.6*sin(2*PI*1000*t)*($a)':s=48000:d=30" `
      -vf "drawbox=c=white:t=fill:enable='$a'" -c:v libx264 -preset veryfast -c:a aac -shortest "$dir\audit_sync$fps.mp4"
}
($beeps -join ",") | Set-Content "$dir\sync_beeps.txt"

Remove-Item "$dir\tts_*.wav", "$dir\sil_*.wav", $list
Write-Host "Audit media ready in $dir"
