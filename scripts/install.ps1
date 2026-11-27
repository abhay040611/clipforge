# One-time setup for the Claude Code Editing Engine (Windows, PowerShell). Safe to re-run.
# Run from the project root:  powershell -ExecutionPolicy Bypass -File scripts\install.ps1
# Installs into SYSTEM Python. Does not touch ClipForge's .venv or its requirements.txt.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Host "Installing Python 3.12..."
    winget install -e --id Python.Python.3.12 --accept-source-agreements
    Write-Host "Python installed. Close and reopen the terminal, then run this script again."
    exit 0
}
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Host "Installing FFmpeg..."
    winget install -e --id Gyan.FFmpeg --accept-source-agreements
    Write-Host "FFmpeg installed. Close and reopen the terminal so it is on PATH, then run this script again."
    exit 0
}

python -m pip install -r requirements-engine.txt
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

# NVIDIA GPU present -> CUDA 12 libraries for GPU transcription (the engine finds them automatically)
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    Write-Host "NVIDIA GPU found: installing CUDA 12 cuBLAS + cuDNN 9 for faster-whisper (~1 GB)..."
    python -m pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12>=9,<10"
    if ($LASTEXITCODE -ne 0) { throw "CUDA library install failed" }
}

foreach ($d in "input\youtube", "input\podcast", "input\gaming", "input\reels", "output", "work\engine") {
    New-Item -ItemType Directory -Force $d | Out-Null
}

# DaVinci Resolve installed -> add the "ClipForge Import Latest Edit" menu script
if (Test-Path (Join-Path $env:APPDATA "Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts")) {
    & (Join-Path $PSScriptRoot "install_resolve_script.ps1")
}

ffmpeg -version | Select-Object -First 1
python -c "import faster_whisper; print('faster-whisper', faster_whisper.__version__, 'OK')"
python -c "import sys; sys.path.insert(0, '.'); from engine.transcribe import _enable_cuda_dlls; _enable_cuda_dlls(); import ctranslate2; n = ctranslate2.get_cuda_device_count(); print('GPU transcription:', 'available' if n else 'not available (CPU will be used)')"
python -m engine --help | Select-Object -First 1
Write-Host "`nReady. Try:  python -m engine edit <video.mp4> --type youtube"
