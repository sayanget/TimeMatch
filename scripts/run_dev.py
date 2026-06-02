"""无 Docker 本地启动：python scripts/run_dev.py（监听 0.0.0.0，局域网/外网网卡均可访问）"""

import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

# 开发环境固定监听所有网卡，避免 .env 误设为 127.0.0.1 导致仅本机可访问
os.environ["APP_HOST"] = "0.0.0.0"
BIND_HOST = "0.0.0.0"


def _collect_lan_ips() -> list[str]:
    seen: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                seen.add(ip)
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                seen.add(ip)
    except OSError:
        pass
    return sorted(seen)


def _access_urls(port: int) -> list[str]:
    urls = [f"http://127.0.0.1:{port}/"]
    for ip in _collect_lan_ips():
        urls.append(f"http://{ip}:{port}/")
    return urls


def _open_browser_when_ready(port: int, path: str = "/") -> None:
    if os.environ.get("ARM_OPEN_BROWSER", "1").strip().lower() in ("0", "false", "no"):
        return
    health_url = f"http://127.0.0.1:{port}/health"
    app_url = f"http://127.0.0.1:{port}{path}"
    for _ in range(60):
        try:
            with urllib.request.urlopen(health_url, timeout=1) as resp:
                if resp.status == 200:
                    webbrowser.open(app_url)
                    print(f"已打开浏览器: {app_url}")
                    return
        except (urllib.error.URLError, OSError, TimeoutError):
            time.sleep(0.5)


if __name__ == "__main__":
    import uvicorn

    from app.config import get_settings

    get_settings.cache_clear()
    settings = get_settings()
    port = settings.app_port

    print(f"监听地址: {BIND_HOST}:{port} （所有网卡，任意 IP 可访问）")
    print("访问入口:")
    for url in _access_urls(port):
        print(f"  - {url}")
    print("按 Ctrl+C 停止服务")

    threading.Thread(target=_open_browser_when_ready, args=(port,), daemon=True).start()

    uvicorn.run(
        "app.main:app",
        host=BIND_HOST,
        port=port,
        reload=True,
        reload_dirs=[str(ROOT / "app")],
    )
