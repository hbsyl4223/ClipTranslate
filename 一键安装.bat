@echo off
chcp 65001 >nul
title ClipTranslate 一键安装
echo ============================================
echo   ClipTranslate 划词翻译 - 一键安装
echo ============================================
echo.

set "DIR=%~dp0"
set "PY=pythonw.exe"

REM 若内置路径不存在，尝试系统 Python
if not exist "%PY%" (
    where pythonw >nul 2>nul
    if %errorlevel%==0 (
        for /f "delims=" %%i in ('where pythonw') do set "PY=%%i"
    ) else (
        echo [错误] 未找到 Python，请先安装 Python 3.8+ 并勾选 Add to PATH
        pause
        exit /b 1
    )
)
echo Python: %PY%

REM 配置文件
if not exist "%DIR%llm_config.json" (
    copy "%DIR%llm_config.example.json" "%DIR%llm_config.json" >nul
    echo [提示] 已生成 llm_config.json，请填入你的 API Key
    notepad "%DIR%llm_config.json"
)

REM 生成静默启动脚本
set "VBS=%DIR%启动.vbs"
> "%VBS%" echo ' Silent launcher for ClipTranslate. Pure ASCII.
>> "%VBS%" echo Option Explicit
>> "%VBS%" echo Dim ws, py, script
>> "%VBS%" echo Set ws = CreateObject("WScript.Shell")
>> "%VBS%" echo py = "%PY%"
>> "%VBS%" echo script = "%DIR%clip_translate.py"
>> "%VBS%" echo ws.Run """" ^& py ^& """ """ ^& script ^& """", 0, False
echo [OK] 已生成 启动.vbs

REM 注册开机自启（当前用户）
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
copy "%VBS%" "%STARTUP%\ClipTranslate-Launcher.vbs" >nul
echo [OK] 已注册开机自启

REM 立即启动
start "" explorer.exe "%VBS%"
echo [OK] 已启动 ClipTranslate
echo.
echo 完成。选中英文文字后点浮动「复制」按钮，或直接 Ctrl+C 即会弹出词典卡片。
pause
