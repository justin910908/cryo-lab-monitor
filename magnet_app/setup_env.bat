@echo off
rem First-time setup on a new computer for the magnet control program.
rem  1. activate the conda environment (default qd_meas; or "setup_env.bat <env>"); offer to create it if missing
rem  2. install the packages in requirements.txt that are missing (already installed packages are NOT upgraded)
rem  3. run the environment check and the unit tests (check_env.py --tests)
rem No instrument is contacted; only the Python package index is used to download missing packages.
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
echo [WARN] conda not found; packages will be installed for %PY%
goto install

:have_conda
call "%CONDA_BAT%" activate %ENV_NAME%
if not errorlevel 1 goto activated
echo The conda environment "%ENV_NAME%" does not exist. Create it now with Python 3.11? [Y/N]
choice /c YN /n
if errorlevel 2 exit /b 1
call "%CONDA_BAT%" create -y -n %ENV_NAME% python=3.11
call "%CONDA_BAT%" activate %ENV_NAME%
if errorlevel 1 (
    echo [ERROR] Cannot activate "%ENV_NAME%".
    pause
    exit /b 1
)
:activated
set "PY=python"

:install
%PY% -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Package installation failed. Check the network or proxy, then run setup_env.bat again.
    pause
    exit /b 1
)
%PY% -m pip install pytest
if errorlevel 1 echo [WARN] pytest could not be installed; the unit tests will be skipped.
%PY% check_env.py --tests
if errorlevel 1 (
    echo.
    echo [ERROR] The environment check reported [FAIL]. Fix the items marked [FAIL] above, then run setup_env.bat again.
    pause
    exit /b 1
)
echo.
echo Done. Start the program with run_magnet_app.bat
pause
endlocal
