@echo off
rem ClipForge watch folder: leave this window open and drop videos into input\clipforge.
rem Each video is edited automatically, then moved to input\clipforge\_done (or _failed).
rem Results: output\clipforge\   Close the window or press Ctrl+C to stop.
setlocal
cd /d "%~dp0"
if not exist "input\clipforge" mkdir "input\clipforge"
start "" explorer "%~dp0input\clipforge"
".venv\Scripts\python.exe" clipforge.py --watch
