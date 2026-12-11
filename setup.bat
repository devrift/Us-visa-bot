@echo off
REM One-shot setup for a fresh GitHub download (Windows).
cd /d "%~dp0"
echo [1/4] Creating virtual environment...
py -3 -m venv .venv || (echo Python 3 not found — install it from python.org and tick "Add Python to PATH" & pause & exit /b 1)
call .venv\Scripts\activate || (pause & exit /b 1)
echo [2/4] Installing Python dependencies...
pip install -r requirements.txt || (pause & exit /b 1)
echo [3/4] Installing Chromium (this downloads ~150 MB)...
playwright install chromium || (echo Chromium download failed — check your internet connection and re-run setup.bat & pause & exit /b 1)
echo [4/4] Running the setup doctor...
python check_setup.py
echo.
echo Done. Start the bot:  .venv\Scripts\python bot.py
echo Or the GUI:           .venv\Scripts\python gui.py   (or double-click run_gui.bat)
pause
