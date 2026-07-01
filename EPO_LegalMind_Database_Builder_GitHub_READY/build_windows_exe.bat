@echo off
setlocal
cd /d "%~dp0"

echo Installing build dependencies...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

echo Building executable...
pyinstaller --noconfirm --clean --onefile --windowed --name "EPO_LegalMind_Database_Builder" src\epo_legalmind_builder.py

echo.
echo Done. Your executable is here:
echo %cd%\dist\EPO_LegalMind_Database_Builder.exe
pause
