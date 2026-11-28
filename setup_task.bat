@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"

set "WORK_DIR=%~dp0"
if "%WORK_DIR:~-1%"=="\" set "WORK_DIR=%WORK_DIR:~0,-1%"

if not exist "%WORK_DIR%\task.xml.example" (
    echo [ERROR] task.xml.example not found in "%WORK_DIR%".
    pause
    exit /b 1
)

set "PYTHONW_PATH="
for /f "delims=" %%P in ('where pythonw.exe 2^>nul') do (
    if not defined PYTHONW_PATH set "PYTHONW_PATH=%%P"
)
if not defined PYTHONW_PATH (
    echo [ERROR] pythonw.exe not found in PATH. Please install Python 3.10+ and add it to PATH.
    pause
    exit /b 1
)

set "USER_ID=%USERDOMAIN%\%USERNAME%"
echo Generating task.xml from task.xml.example...
echo   WORK_DIR     = %WORK_DIR%
echo   PYTHONW_PATH = %PYTHONW_PATH%
echo   USER_ID      = %USER_ID%

powershell -NoProfile -Command ^
  "$c = Get-Content -LiteralPath '%WORK_DIR%\task.xml.example' -Raw -Encoding UTF8; " ^
  "$c = $c.Replace('__USER_ID__', '%USER_ID%').Replace('__PYTHONW_PATH__', '%PYTHONW_PATH%').Replace('__WORK_DIR__', '%WORK_DIR%'); " ^
  "[System.IO.File]::WriteAllText('%WORK_DIR%\task.xml', $c, [System.Text.Encoding]::Unicode)"

if %ERRORLEVEL% neq 0 (
    echo [ERROR] Failed to generate task.xml.
    pause
    exit /b 1
)

echo Registering Windows Scheduled Task [WeChatTutorFilter] (every 5 minutes)...
schtasks /create /tn "WeChatTutorFilter" /xml "%WORK_DIR%\task.xml" /f

if %ERRORLEVEL% equ 0 (
    echo.
    echo ========================================================
    echo [SUCCESS] Scheduled Task WeChatTutorFilter registered!
    echo Runs filter_tutor.py every 5 minutes automatically.
    echo ========================================================
) else (
    echo.
    echo ========================================================
    echo [FAILED] Registration failed with code: %ERRORLEVEL%
    echo Try running register_task_elevated.vbs as Administrator.
    echo ========================================================
)
echo.
pause
