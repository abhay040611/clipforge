@echo off
rem Fully automatic: drop videos into the folders that open, they get edited by themselves.
cd /d "%~dp0"
for %%d in (youtube podcast gaming reels) do if not exist "input\%%d" mkdir "input\%%d"
title Video Editor - AUTO MODE (keep this window open)
echo.
echo   ================  AUTO MODE  ================
echo.
echo   Put your videos into these folders (the folder is opening now):
echo.
echo      input\youtube   -^> YouTube video + 3 Shorts
echo      input\podcast   -^> Podcast + 3 Shorts
echo      input\gaming    -^> Gaming video + 3 Shorts
echo      input\reels     -^> Reel / Short (vertical, subtitles)
echo.
echo   Finished videos appear in the "output" folder.
echo   Originals move to input\_done (or input\_failed if something went wrong).
echo.
echo   KEEP THIS WINDOW OPEN. Close it to stop.
echo.
start "" explorer.exe "%~dp0input"
set HF_HUB_DISABLE_SYMLINKS_WARNING=1
python -m engine watch --reels 3
pause
