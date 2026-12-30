@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [1/2] 清理旧产物
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
echo [2/2] 开始打包
python -m PyInstaller --noconfirm itv_desktop.spec
if errorlevel 1 (
    echo 打包失败
    pause
    exit /b 1
)
echo.
echo 完成：dist\ITV桌面.exe
pause
