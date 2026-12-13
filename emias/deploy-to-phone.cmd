@echo off
chcp 65001 >nul
set "ADB=%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe"
"%ADB%" shell mkdir -p /sdcard/vkshare/EMIAS/termux
"%ADB%" push "%~dp0export.py" /sdcard/vkshare/EMIAS/termux/export.py
"%ADB%" push "%~dp0termux-setup.sh" /sdcard/vkshare/EMIAS/termux/termux-setup.sh
python "%~dp0export.py" sync
pause
