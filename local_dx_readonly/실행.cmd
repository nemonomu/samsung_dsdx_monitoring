@echo off
cd /d "%~dp0"
echo DX infrastructure - this PC only, read only
echo Open http://127.0.0.1:18766/ in your browser.
echo Close this window to stop the local view.
python server.py
pause
