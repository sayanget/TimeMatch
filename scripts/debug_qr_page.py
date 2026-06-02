"""调试 OTWS 登录页二维码元素。"""
import re
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402


def main() -> None:
    base = get_settings().otws_base_url.rstrip("/")
    r = httpx.get(f"{base}/login", timeout=30, follow_redirects=True)
    print("status", r.status_code, "len", len(r.text))
    html = r.text
    for pat in [
        r"iframe[^>]+",
        r"ding[a-zA-Z_-]{0,30}",
        r"qr[a-zA-Z_-]{0,30}",
        r"scan[a-zA-Z_-]{0,30}",
    ]:
        hits = sorted(set(re.findall(pat, html, re.I)))
        if hits:
            print(pat, hits[:12])
    (ROOT / "_login_snippet.html").write_text(html[:12000], encoding="utf-8")
    print("wrote _login_snippet.html")

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 900}, locale="zh-CN")
        page.goto(f"{base}/login", wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(4000)
        for sel in ["text=扫码", "text=钉钉", "text=扫码登录", "text=DingTalk"]:
            try:
                loc = page.locator(sel).first
                if loc.is_visible(timeout=800):
                    loc.click(timeout=3000)
                    page.wait_for_timeout(2500)
                    print("clicked", sel)
                    break
            except Exception as exc:
                print("skip", sel, exc)

        info = page.evaluate(
            """() => {
            const out = [];
            for (const el of document.querySelectorAll('canvas, img, iframe, [class*="qr"], [class*="ding"]')) {
              const r = el.getBoundingClientRect();
              if (r.width < 30 || r.height < 30) continue;
              out.push({
                tag: el.tagName,
                cls: String(el.className || '').slice(0, 100),
                id: el.id || '',
                src: (el.src || el.getAttribute('src') || '').slice(0, 80),
                w: Math.round(r.width),
                h: Math.round(r.height),
              });
            }
            return out;
        }"""
        )
        print("visible elements:", info)
        (ROOT / "_qr_debug.png").write_bytes(page.screenshot(type="png"))
        print("wrote _qr_debug.png url=", page.url)
        browser.close()


if __name__ == "__main__":
    main()
