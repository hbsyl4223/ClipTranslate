@echo off
chcp 65001 >nul
title ClipTranslate 卸载
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
del "%STARTUP%\ClipTranslate-Launcher.vbs" >nul 2>nul
echo [OK] 已移除开机自启

REM 只结束运行 clip_translate.py 的 pythonw 进程
for /f "tokens=2 delims=," %%p in ('wmic process where "name='pythonw.exe' and commandline like '%%clip_translate.py%%'" get processid /format:csv 2^>nul ^| findstr /r "[0-9]") do (
    taskkill /f /pid %%p >nul 2>nul
    echo [OK] 已结束进程 PID %%p
)
echo.
echo 要彻底删除，直接关闭窗口后删除整个文件夹即可。
echo 词库缓存在 dict_cache.db；想保留词条可先备份该文件。
pause
