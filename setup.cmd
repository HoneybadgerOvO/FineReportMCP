@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul
cd /d "%~dp0"

title FineReport MCP 一键启动与配置

set "VENV_DIR=%CD%\.venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"
set "REINSTALL=0"

for %%A in (%*) do (
    if /i "%%~A"=="--reinstall" set "REINSTALL=1"
)

if not exist "%VENV_PY%" (
    call :find_python
    if not defined SYS_PY (
        echo.
        echo [错误] 未检测到可用的 Python 3.10+ 运行环境。
        echo 请前往 https://www.python.org/downloads/ 下载安装 Python 3.11 或 3.12（安装时勾选 Add python.exe to PATH），
        echo 或者直接下载 GitHub Releases 中的独立版 FineReport-MCP.exe（无需安装 Python）。
        echo.
        pause
        exit /b 1
    )
    echo [1/3] 正在使用 !SYS_PY! 创建虚拟环境 .venv ...
    "!SYS_PY!" -m venv "%VENV_DIR%"
    if errorlevel 1 (
        echo [错误] 创建虚拟环境失败。
        pause
        exit /b 1
    )
    set "REINSTALL=1"
)

if "!REINSTALL!"=="0" (
    "%VENV_PY%" -c "import finereport_mcp, fastmcp, tkinter" >nul 2>&1
    if errorlevel 1 set "REINSTALL=1"
)

if "!REINSTALL!"=="1" (
    echo [2/3] 正在安装 / 更新 finereport-mcp 依赖...
    "%VENV_PY%" -m pip install --upgrade pip
    if errorlevel 1 (
        echo [错误] 升级 pip 失败，请检查网络连接。
        pause
        exit /b 1
    )
    "%VENV_PY%" -m pip install -e .
    if errorlevel 1 (
        echo [错误] 安装 finereport-mcp 失败，请检查网络或 Python 版本（需 3.10+）。
        pause
        exit /b 1
    )
)

echo [3/3] 启动 FineReport MCP 配置工具...
if "%~1"=="" (
    "%VENV_PY%" -B -m finereport_mcp.setup_gui --python "%VENV_PY%"
) else if /i "%~1"=="--reinstall" (
    "%VENV_PY%" -B -m finereport_mcp.setup_gui --python "%VENV_PY%"
) else (
    "%VENV_PY%" -B -m finereport_mcp.app_entry %*
)

set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo [提示] 工具退出码为 %RC%。
    pause
)
exit /b %RC%

:find_python
set "SYS_PY="
where py >nul 2>&1
if not errorlevel 1 (
    for %%V in (-3.13 -3.12 -3.11 -3.10 -3) do (
        if not defined SYS_PY (
            for /f "delims=" %%P in ('py %%V -c "import sys; print(sys.executable if sys.version_info >= (3, 10) else '')" 2^>nul') do (
                if not "%%P"=="" set "SYS_PY=%%P"
            )
        )
    )
)
if not defined SYS_PY (
    for %%C in (python python3) do (
        if not defined SYS_PY (
            where %%C >nul 2>&1
            if not errorlevel 1 (
                for /f "delims=" %%P in ('%%C -c "import sys; print(sys.executable if sys.version_info >= (3, 10) else '')" 2^>nul') do (
                    if not "%%P"=="" set "SYS_PY=%%P"
                )
            )
        )
    )
)
exit /b 0
