"""探测 OTWS 登录页扫码相关 API。"""
import re

import httpx

base = "https://otws-us.igofoex.com"
r = httpx.get(f"{base}/login", timeout=20)
html = r.text
for pat in [
    r"/api/v2/[a-zA-Z0-9_/]+",
    r"qr[a-zA-Z_]*",
    r"ding[a-zA-Z_]*",
    r"scan[a-zA-Z_]*",
    r"login[a-zA-Z_/]*",
]:
    hits = sorted(set(re.findall(pat, html, re.I)))
    if hits:
        print(pat, hits[:20])

# common qr login paths
paths = [
    "/api/v2/login/qrcode",
    "/api/v2/login/qr",
    "/api/v2/auth/qrcode",
    "/api/v2/dingtalk/qrcode",
    "/api/v2/oauth/qrcode",
]
with httpx.Client(timeout=15) as c:
    c.get(f"{base}/login")
    for p in paths:
        try:
            resp = c.get(f"{base}{p}")
            print(p, resp.status_code, (resp.text or "")[:80])
        except Exception as e:
            print(p, e)
