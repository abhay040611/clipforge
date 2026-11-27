@echo off
rem ClipForge launcher.
rem   Drag one or more videos (or a folder) onto this file, or use right-click > Send to > ClipForge.
rem   Double-click with nothing dropped: process every video waiting in input\clipforge.
rem   Results: output\clipforge\   Details: work\clipforge\<name>\report.json
setlocal
cd /d "%~dp0"
if "%~1"=="" (
  if not exist "input\clipforge" mkdir "input\clipforge"
  echo No video dropped: processing everything in input\clipforge
  ".venv\Scripts\python.exe" clipforge.py "input\clipforge"
) else (
  ".venv\Scripts\python.exe" clipforge.py %*
)
set RC=%ERRORLEVEL%
echo.
if %RC%==0 echo All videos finished and passed the platform check. Outputs are in output\clipforge
if %RC%==2 echo Finished, but some videos failed a platform check (see the summary above).
if %RC%==1 echo Some videos failed (see the summary above).
if not defined CLIPFORGE_NOPAUSE (
  if %RC%==0 start "" explorer "%~dp0output\clipforge"
  pause
)
exit /b %RC%
