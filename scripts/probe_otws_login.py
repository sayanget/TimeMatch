"""Probe OTWS login page for API paths (dev only)."""
import re

import httpx

r = httpx.get("https://otws-us.igofoex.com/login", timeout=15, follow_redirects=True)
html = r.text
print("final_url", r.url, "len", len(html))
scripts = re.findall(r'src="([^"]+\.js[^"]*)"', html)
print("js", scripts[:5])
for js in scripts[:3]:
    if js.startswith("/"):
        js = "https://otws-us.igofoex.com" + js
    try:
        t = httpx.get(js, timeout=20).text
        hits = sorted(set(re.findall(r"/api/v2/[a-zA-Z0-9_/-]+", t)))
        login_hits = [h for h in hits if "login" in h.lower() or "auth" in h.lower()]
        if login_hits:
            print(js[-40:], login_hits[:10])
    except Exception as e:
        print("err", js, e)
