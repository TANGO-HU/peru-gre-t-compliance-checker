@echo off
chcp 65001 >nul
echo ============================================================
echo   打包 Windows 免安装程序 (GRE_T_Checker.exe)
echo ============================================================
echo.

if not exist ".venv-build" (
    python -m venv .venv-build
)
call .venv-build\Scripts\activate.bat

python -m pip install --upgrade pip
python -m pip install -r requirements-exe.txt

python -m PyInstaller --noconfirm --clean ^
    --onedir ^
    --console ^
    --name "GRE_T_Checker" ^
    --collect-all streamlit ^
    --copy-metadata streamlit ^
    --copy-metadata altair ^
    --copy-metadata packaging ^
    --hidden-import lxml._elementpath ^
    --hidden-import openpyxl ^
    --hidden-import requests ^
    --add-data "app.py;." ^
    --add-data "config.py;." ^
    --add-data "modules;modules" ^
    --add-data "samples;samples" ^
    --add-data ".streamlit;.streamlit" ^
    --exclude-module playwright ^
    --exclude-module pytest ^
    --exclude-module tkinter ^
    launcher.py

if exist "dist\GRE_T_Checker\GRE_T_Checker.exe" (
    xcopy /E /I /Y samples dist\GRE_T_Checker\samples >nul
    echo.
    echo [成功] 已生成 Windows 绿色免安装程序：dist\GRE_T_Checker\GRE_T_Checker.exe
    echo        可将整个 dist\GRE_T_Checker 文件夹打包发给同事，无需安装 Python！
) else (
    echo [失败] 打包未成功，请检查上方日志。
)
pause
