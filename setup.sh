#!/usr/bin/env bash
# One-shot setup for a fresh GitHub download (Linux/macOS).
set -e
cd "$(dirname "$0")"
echo "[1/4] Creating virtual environment..."
python3 -m venv .venv
source .venv/bin/activate
echo "[2/4] Installing Python dependencies..."
pip install -r requirements.txt
echo "[3/4] Installing Chromium (this downloads ~150 MB)..."
playwright install chromium
echo "[4/4] Running the setup doctor..."
python check_setup.py
echo
echo "Done. Start the bot:  source .venv/bin/activate && python bot.py"
echo "Or the GUI:           source .venv/bin/activate && python gui.py"
