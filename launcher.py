"""Desktop executable entry point for packaging the Streamlit app with PyInstaller."""

from __future__ import annotations

import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path


def _find_free_port(preferred: int = 8501) -> int:
    """Return preferred port if available, otherwise pick any free localhost port."""
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return int(s.getsockname()[1])
            except OSError:
                continue
    return preferred


def _resolve_app_path() -> Path:
    if getattr(sys, "frozen", False):
        bundle_dir = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        candidate = bundle_dir / "app.py"
        if candidate.exists():
            return candidate
        return Path(sys.executable).resolve().parent / "app.py"
    return Path(__file__).resolve().parent / "app.py"


def _open_browser_when_ready(url: str, health_url: str, timeout_sec: float = 45.0) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=1.5) as resp:
                if resp.status == 200:
                    print(f"\n[OK] 应用已就绪，正在自动打开浏览器：{url}")
                    print("     （如未自动打开，请复制上方网址到 Edge / Chrome 浏览器）")
                    print("     （使用完毕后直接关闭此窗口即可退出程序）\n")
                    webbrowser.open(url)
                    return
        except Exception:
            time.sleep(0.5)


def main() -> None:
    app_path = _resolve_app_path()
    port = int(os.environ.get("GRE_T_PORT", _find_free_port(8501)))
    no_browser = os.environ.get("GRE_T_NO_BROWSER", "").lower() in {"1", "true", "yes"}

    url = f"http://127.0.0.1:{port}"
    health_url = f"{url}/_stcore/health"

    print("============================================================")
    print("  秘鲁 GRE-T 车牌归属与转包合规自动核对系统")
    print("============================================================")
    print(f"正在启动本地服务 ({url})，请稍候...")

    if not no_browser:
        threading.Thread(
            target=_open_browser_when_ready,
            args=(url, health_url),
            daemon=True,
        ).start()

    # Ensure writable data directory exists next to the executable
    exe_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else app_path.parent
    (exe_dir / "data").mkdir(parents=True, exist_ok=True)

    from streamlit.web import cli as stcli

    sys.argv = [
        "streamlit",
        "run",
        str(app_path),
        "--global.developmentMode=false",
        "--server.headless=true",
        "--server.address=127.0.0.1",
        f"--server.port={port}",
        "--server.enableCORS=false",
        "--server.enableXsrfProtection=false",
        "--browser.gatherUsageStats=false",
    ]
    sys.exit(stcli.main())


if __name__ == "__main__":
    main()
