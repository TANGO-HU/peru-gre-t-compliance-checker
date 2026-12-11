#!/usr/bin/env bash
set -e

echo "============================================================"
echo "  秘鲁 GRE-T 车牌归属与转包合规自动核对系统 - 启动脚本"
echo "============================================================"

if ! command -v python3 >/dev/null 2>&1; then
  echo "[错误] 未检测到 python3，请先安装 Python 3.10+"
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "[1/3] 正在创建本地虚拟环境 .venv ..."
  python3 -m venv .venv
fi

source .venv/bin/activate

echo "[2/3] 正在检查并安装依赖包 ..."
python -m pip install -r requirements.txt
python -m playwright install chromium

echo "[3/3] 正在启动本地 Web 应用 ..."
python -m streamlit run app.py --server.headless false
