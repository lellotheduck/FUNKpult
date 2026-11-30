@echo off
cd /d "%~dp0"
if not exist .venv call start_windows.bat
.venv\Scripts\python -m pip install pyinstaller pillow
.venv\Scripts\pyinstaller --noconfirm --windowed --name Funkpult --icon icon.png --add-data icon.png;. --collect-all tkinterdnd2 --collect-all imageio_ffmpeg funkpult.py
echo.
echo Fertig: dist\Funkpult\Funkpult.exe
pause
