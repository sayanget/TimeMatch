"""安装 Playwright 与 Chromium（扫码登录依赖）。"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    py = sys.executable
    print("Using Python:", py)
    subprocess.check_call([py, "-m", "pip", "install", "playwright"], cwd=ROOT)
    subprocess.check_call([py, "-m", "playwright", "install", "chromium"], cwd=ROOT)
    print("Done. Open http://127.0.0.1:9090/login and use the QR login tab.")


if __name__ == "__main__":
    main()
