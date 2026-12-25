@echo off
cd /d "%~dp0"
echo Signing Jarvis in to Spotify. A browser window will open - log in and click Agree.
".venv\Scripts\python.exe" -m pip install -q spotipy
".venv\Scripts\python.exe" tools\spotify.py login
pause
