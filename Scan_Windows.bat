@echo off
cd /d "%~dp0"
if "%~1"=="" (
  echo Ziehe eine GLB/glTF Datei oder einen Projektordner auf diese BAT-Datei.
  pause
  exit /b 2
)
where py >nul 2>nul
if %errorlevel% equ 0 (
  py -3 asset_preflight.py "%~1"
) else (
  python asset_preflight.py "%~1"
)
pause
