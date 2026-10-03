@echo off
rem Double-click to start the bioDYM SystemDefiner and dashboard.
rem Same as running "uv run biodym" in this folder. Close this window
rem (or press Ctrl+C in it) to stop both apps.
setlocal
cd /d "%~dp0"
title bioDYM

where uv >nul 2>&1
if not errorlevel 1 (
    uv run biodym
    goto :end
)

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" "02_src\systemdefiner\launch.py"
    goto :end
)

where conda >nul 2>&1
if not errorlevel 1 (
    conda run --no-capture-output -n biodym_env python "02_src\systemdefiner\launch.py"
    goto :end
)

echo No bioDYM environment was found.
echo Install bioDYM with "uv sync" or create the biodym_env Conda environment.

:end
pause
