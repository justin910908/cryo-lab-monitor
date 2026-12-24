@echo off
rem Launcher for the three-axis vector magnet control program (magnet_app.py).
rem Double-click it. It finds Anaconda/Miniconda, activates the environment
rem (default qd_meas; or "run_magnet_app.bat <env>"; or set MAGNET_ENV), then starts the program.
rem Without conda it uses the Python launcher (py -3) or the Python on PATH.
setlocal
cd /d "%~dp0"
set "ENV_NAME=%~1"
if "%ENV_NAME%"=="" set "ENV_NAME=%MAGNET_ENV%"
if "%ENV_NAME%"=="" set "ENV_NAME=qd_meas"

rem --- find conda: already on PATH (Anaconda Prompt), or a common install location ---
set "CONDA_BAT="
where conda >nul 2>nul
if not errorlevel 1 set "CONDA_BAT=conda"
if defined CONDA_BAT goto have_conda
for %%D in ("%USERPROFILE%\anaconda3" "%USERPROFILE%\miniconda3" "%LOCALAPPDATA%\anaconda3" "%LOCALAPPDATA%\miniconda3" "%ProgramData%\anaconda3" "%ProgramData%\miniconda3" "C:\anaconda3" "C:\miniconda3") do (
    if exist "%%~D\condabin\conda.bat" (
        set "CONDA_BAT=%%~D\condabin\conda.bat"
        goto have_conda
    )
)

rem --- no conda: prefer the Python launcher (py -3); "python" may be the Microsoft Store stub ---
set "PY=python"
where py >nul 2>nul
if not errorlevel 1 set "PY=py -3"
echo [WARN] conda not found; using %PY%
goto run

:have_conda
call "%CONDA_BAT%" activate %ENV_NAME%
if errorlevel 1 (
    echo [ERROR] Cannot activate the conda environment "%ENV_NAME%".
    echo         Run setup_env.bat first, or give the environment name: run_magnet_app.bat myenv
    pause
    exit /b 1
)
set "PY=python"

:run
%PY% magnet_app.py
if errorlevel 1 (
    echo.
    echo [ERROR] magnet_app.py stopped with an error. See the messages above.
    pause
)
endlocal
