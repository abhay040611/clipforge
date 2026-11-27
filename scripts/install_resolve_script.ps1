# Adds "ClipForge Import Latest Edit" to DaVinci Resolve's Workspace > Scripts > Utility menu.
# Safe to re-run. Remove by deleting the .lua file from the Utility folder printed below.
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot
$dest = Join-Path $env:APPDATA "Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility"
if (-not (Test-Path (Split-Path $dest))) { Write-Host "DaVinci Resolve user scripts folder not found. Is Resolve installed and opened once?"; exit 1 }
New-Item -ItemType Directory -Force $dest | Out-Null
$src = Join-Path $PSScriptRoot "resolve\ClipForge Import Latest Edit.lua"
$text = (Get-Content $src -Raw).Replace("__CLIPFORGE_OUTPUT__", (Join-Path $root "output"))
Set-Content -Path (Join-Path $dest "ClipForge Import Latest Edit.lua") -Value $text -Encoding ascii
Write-Host "Installed: $dest\ClipForge Import Latest Edit.lua"
Write-Host "In Resolve: Workspace > Scripts > Utility > ClipForge Import Latest Edit"
