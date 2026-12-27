@echo off
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel% equ 0 (
  py -3 asset_preflight_gui.py
) else (
  python asset_preflight_gui.py
)
if errorlevel 1 (
  echo.
  echo Python 3.10+ mit Tkinter muss installiert sein.
  echo Alternativ: python asset_preflight.py --help
  pause
)
