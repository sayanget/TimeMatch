import httpx

base = "https://otws-us.igofoex.com"
with httpx.Client(timeout=20, follow_redirects=True) as c:
    c.get(f"{base}/login")
    for path in ["/api/v2/login", "/api/v2/auth/login", "/api/v2/user/login"]:
        r = c.post(
            f"{base}{path}",
            json={"username": "x", "password": "y"},
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Origin": base,
                "Referer": f"{base}/login",
            },
        )
        print(path, r.status_code, (r.text or "")[:100])
