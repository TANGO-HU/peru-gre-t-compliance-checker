@echo off
chcp 65001 >nul
echo ============================================================
echo   秘鲁 GRE-T 车牌归属与转包合规自动核对系统 - Windows 启动脚本
echo ============================================================
echo.

where python >nul 2>nul
if %errorlevel% neq 0 (
    echo [错误] 未检测到 Python，请先安装 Python 3.10+ 并勾选 "Add Python to PATH"。
    pause
    exit /b 1
)

if not exist ".venv" (
    echo [1/3] 正在创建本地虚拟环境 .venv ...
    python -m venv .venv
)

call .venv\Scripts\activate.bat

echo [2/3] 正在检查并安装依赖包 ...
python -m pip install -r requirements.txt
python -m playwright install chromium

echo [3/3] 正在启动本地 Web 应用 ...
echo 启动后浏览器将自动打开；若未自动打开，请手动访问终端提示的 Local URL。
echo.
python -m streamlit run app.py --server.headless false
pause
