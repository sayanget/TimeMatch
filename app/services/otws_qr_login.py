"""OTWS 扫码登录：Playwright 打开门户/SSO 登录页，抓取飞书二维码与登录后凭证。"""

from __future__ import annotations

import base64
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from loguru import logger

from app.config import get_settings
from app.services.otws_env import sync_token_cookie

_lock = threading.Lock()
_sessions: dict[str, "QrLoginSession"] = {}


@dataclass
class QrLoginSession:
    session_id: str
    status: str = "starting"  # starting | pending | success | failed | expired | cancelled
    message: str | None = None
    qr_image_base64: str | None = None
    bearer_token: str | None = None
    session_cookie: str | None = None
    created_at: float = field(default_factory=time.monotonic)
    deadline: float = 0.0
    _thread: threading.Thread | None = field(default=None, repr=False)


def _playwright_available() -> bool:
    try:
        import playwright  # noqa: F401

        return True
    except ImportError:
        return False


def _format_cookies(cookies: list[dict[str, Any]]) -> str:
    return "; ".join(f"{c['name']}={c['value']}" for c in cookies if c.get("name"))


def _cookie_domain_matches(domain: str, host: str) -> bool:
    d = (domain or "").strip()
    if not d:
        return True
    if d.startswith("."):
        base = d[1:]
        return host == base or host.endswith(d)
    return host == d


def _format_cookies_for_host(cookies: list[dict[str, Any]], host: str) -> str:
    """只保留会随请求发往 OTWS 主机的 Cookie，并按 name 去重（后者覆盖）。"""
    matched = [
        c
        for c in cookies
        if c.get("name") and _cookie_domain_matches(str(c.get("domain") or ""), host)
    ]

    def _domain_score(c: dict[str, Any]) -> tuple[int, int]:
        dom = str(c.get("domain") or "")
        return (0 if dom.startswith(".") else 1, len(dom))

    matched.sort(key=_domain_score)
    pairs: dict[str, str] = {}
    order: list[str] = []
    for c in matched:
        name = str(c["name"])
        if name not in pairs:
            order.append(name)
        pairs[name] = str(c.get("value") or "")
    return "; ".join(f"{k}={pairs[k]}" for k in order)


@dataclass
class _CapturedApiAuth:
    bearer: str | None = None
    cookie: str | None = None


def _capture_attendance_api_auth(page: Any, base: str, timeout_ms: int = 45_000) -> _CapturedApiAuth:
    """进入考勤页，截取浏览器真实发出的 API 请求头（最可靠）。"""
    from urllib.parse import urlparse

    host = urlparse(base).hostname or ""
    captured = _CapturedApiAuth()
    api_markers = ("/api/v2/attendance/page", "/api/v2/login/current_user_info")

    def on_request(request: Any) -> None:
        try:
            url = request.url or ""
            if not any(m in url for m in api_markers):
                return
            auth = request.headers.get("authorization") or ""
            if auth.lower().startswith("bearer ey") and not captured.bearer:
                captured.bearer = auth.split(" ", 1)[1].strip()
            ck = request.headers.get("cookie") or ""
            if ck and not captured.cookie:
                captured.cookie = ck.strip()
        except Exception:
            pass

    page.on("request", on_request)
    try:
        page.goto(f"{base}/attendance/index", wait_until="domcontentloaded", timeout=timeout_ms)
        page.wait_for_timeout(4000)
    except Exception:
        pass
    finally:
        try:
            page.remove_listener("request", on_request)
        except Exception:
            pass

    if not captured.cookie:
        cookies = page.context.cookies()
        captured.cookie = _format_cookies_for_host(cookies, host)
    return captured


def _cookies_ready(cookies: list[dict[str, Any]]) -> bool:
    names = {c.get("name") for c in cookies}
    has_session = "SESSION" in names
    has_token = "token" in names
    return bool(has_session and has_token)


def _extract_bearer(cookies: list[dict[str, Any]], page: Any) -> str | None:
    for c in cookies:
        if c.get("name") == "token":
            val = str(c.get("value") or "")
            if val.startswith("eyJ"):
                return val
    try:
        for key in ("token", "access_token", "Authorization", "authorization"):
            val = page.evaluate(f"() => localStorage.getItem('{key}')")
            if val and str(val).startswith("eyJ"):
                return str(val).replace("Bearer ", "").strip()
    except Exception:
        pass
    return None


def _click_feishu_qr_tab(page: Any) -> None:
    """切换到飞书扫码（SSO 页为「飞书扫码」，勿用宽泛的 class*=qr 以免误点）。"""
    selectors = [
        "text=飞书扫码",
        "text=飞书",
        "text=扫码登录",
        "text=钉钉",
        "text=扫码",
        "text=DingTalk",
    ]
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=1200):
                loc.click(timeout=3000)
                page.wait_for_timeout(2000)
                logger.info("OTWS QR: clicked tab {}", sel)
                return
        except Exception:
            continue


def _wait_for_login_surface(page: Any, timeout_ms: int = 45_000) -> None:
    """等待跳转到 SSO 或二维码区域出现。"""
    try:
        page.wait_for_function(
            """() => {
                const url = location.href || '';
                if (/sso\\.igofoex\\.com/i.test(url)) return true;
                const qr = document.querySelector('.qrcode');
                if (qr && qr.offsetWidth > 80) return true;
                const iframe = document.querySelector('iframe[src*="feishu"], iframe[src*="passport"]');
                if (iframe && iframe.offsetWidth > 80) return true;
                return false;
            }""",
            timeout=timeout_ms,
        )
    except Exception:
        page.wait_for_timeout(3000)


def _capture_qr_png(page: Any) -> bytes | None:
    """优先截取 .qrcode 容器（含飞书 iframe），避免整页图过小难扫。"""
    selectors = [
        ".qrcode",
        "div.qrcode",
        '[class*="qrcode"]',
        "iframe[src*='feishu']",
        "iframe[src*='passport']",
    ]
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            loc.wait_for(state="visible", timeout=5000)
            box = loc.bounding_box()
            if box and box.get("width", 0) >= 120 and box.get("height", 0) >= 120:
                return loc.screenshot(type="png")
        except Exception:
            continue

    # 视口居中裁剪（登录卡片大致在中部）
    try:
        vp = page.viewport_size or {"width": 1280, "height": 900}
        w, h = int(vp["width"]), int(vp["height"])
        clip_w, clip_h = min(520, w), min(560, h)
        return page.screenshot(
            type="png",
            clip={
                "x": max(0, (w - clip_w) // 2),
                "y": max(0, (h - clip_h) // 3),
                "width": clip_w,
                "height": clip_h,
            },
        )
    except Exception:
        return page.screenshot(type="png", full_page=False)


def _update_qr_image(session_id: str, png: bytes | None) -> None:
    if not png:
        return
    b64 = base64.b64encode(png).decode("ascii")
    with _lock:
        session = _sessions.get(session_id)
        if session and session.status not in ("cancelled", "success", "expired", "failed"):
            session.qr_image_base64 = b64


def _qr_worker(session_id: str) -> None:
    settings = get_settings()
    base = settings.otws_base_url.rstrip("/")
    captured_bearer: list[str] = []

    def on_request(request: Any) -> None:
        try:
            auth = request.headers.get("authorization") or ""
            if auth.lower().startswith("bearer ey"):
                captured_bearer.append(auth.split(" ", 1)[1].strip())
        except Exception:
            pass

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        with _lock:
            s = _sessions.get(session_id)
            if s:
                s.status = "failed"
                s.message = "未安装 playwright，请运行 scripts\\install_playwright.bat"
        return

    try:
        with sync_playwright() as p:
            launch_args: dict[str, Any] = {"headless": settings.otws_qr_headless}
            if settings.otws_qr_headless:
                launch_args["args"] = ["--disable-blink-features=AutomationControlled"]

            browser = p.chromium.launch(**launch_args)
            context = browser.new_context(
                viewport={"width": 1280, "height": 900},
                locale="zh-CN",
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
                ),
            )
            page = context.new_page()
            page.on("request", on_request)

            page.goto(f"{base}/login", wait_until="domcontentloaded", timeout=60_000)
            _wait_for_login_surface(page)
            _click_feishu_qr_tab(page)
            page.wait_for_timeout(1500)

            with _lock:
                session = _sessions.get(session_id)
                if not session or session.status == "cancelled":
                    browser.close()
                    return
                session.status = "pending"
                session.message = "请使用飞书 App 扫描二维码"

            png0 = _capture_qr_png(page)
            _update_qr_image(session_id, png0)

            last_shot = time.monotonic()
            while True:
                with _lock:
                    session = _sessions.get(session_id)
                    if not session or session.status == "cancelled":
                        break
                    if time.monotonic() >= session.deadline:
                        if session.status == "pending":
                            session.status = "expired"
                            session.message = "二维码已超时，请重新生成"
                        break

                cookies = context.cookies()
                url = page.url or ""
                logged_in = _cookies_ready(cookies) or "/home" in url or "/attendance" in url

                if logged_in:
                    if "/home" not in url and "/attendance" not in url:
                        try:
                            page.goto(f"{base}/home", wait_until="domcontentloaded", timeout=30_000)
                            page.wait_for_timeout(2000)
                        except Exception:
                            pass

                    from urllib.parse import urlparse

                    host = urlparse(base).hostname or ""
                    api_auth = _capture_attendance_api_auth(page, base)
                    cookies = context.cookies()
                    bearer = (
                        api_auth.bearer
                        or (captured_bearer[-1] if captured_bearer else None)
                        or _extract_bearer(cookies, page)
                    )
                    if not bearer:
                        with _lock:
                            session.status = "failed"
                            session.message = "已登录但未捕获 Bearer，请改用粘贴 curl"
                        break

                    raw_cookie = api_auth.cookie or _format_cookies_for_host(cookies, host)
                    cookie_str = sync_token_cookie(bearer_token=bearer, session_cookie=raw_cookie)
                    with _lock:
                        session.bearer_token = bearer
                        session.session_cookie = cookie_str
                        session.status = "success"
                        session.message = "扫码登录成功"
                    logger.info("OTWS QR login success session_id={}", session_id)
                    break

                now = time.monotonic()
                if now - last_shot >= 3:
                    _update_qr_image(session_id, _capture_qr_png(page))
                    last_shot = now

                time.sleep(1.2)

            browser.close()
    except Exception as exc:
        logger.exception("OTWS QR login failed: {}", exc)
        with _lock:
            s = _sessions.get(session_id)
            if s and s.status not in ("success", "cancelled"):
                s.status = "failed"
                err = str(exc)
                if "Executable doesn't exist" in err or "browserType.launch" in err:
                    s.message = "Chromium 未安装，请执行: .venv\\Scripts\\python.exe -m playwright install chromium"
                elif "Timeout" in err:
                    s.message = "打开登录页超时，请检查网络能否访问 OTWS/SSO"
                else:
                    s.message = err


def start_qr_login() -> dict[str, Any]:
    """启动扫码登录；立即返回 session_id，前端轮询获取二维码。"""
    if not _playwright_available():
        raise RuntimeError(
            "未安装 Playwright。请在项目根目录执行（Windows PowerShell）：\n"
            "  .\\.venv\\Scripts\\pip.exe install playwright\n"
            "  .\\.venv\\Scripts\\python.exe -m playwright install chromium\n"
            "或运行 scripts\\install_playwright.bat"
        )

    settings = get_settings()
    session_id = str(uuid.uuid4())
    session = QrLoginSession(
        session_id=session_id,
        status="starting",
        message="正在打开 GOFO 统一认证页…",
        deadline=time.monotonic() + max(30, settings.otws_qr_login_timeout_seconds),
    )
    with _lock:
        _purge_expired_sessions()
        _sessions[session_id] = session

    thread = threading.Thread(target=_qr_worker, args=(session_id,), daemon=True)
    session._thread = thread
    thread.start()

    return get_qr_status(session_id)


def get_qr_status(session_id: str) -> dict[str, Any]:
    with _lock:
        s = _sessions.get(session_id)
        if not s:
            raise KeyError("扫码会话不存在或已结束")
        return _session_public(s)


def _session_public(s: QrLoginSession) -> dict[str, Any]:
    return {
        "session_id": s.session_id,
        "status": s.status,
        "message": s.message,
        "qr_image_base64": s.qr_image_base64,
        "has_qr": bool(s.qr_image_base64),
        "expires_in": max(0, int(s.deadline - time.monotonic())),
        "bearer_preview": (
            f"{s.bearer_token[:12]}…{s.bearer_token[-8:]}" if s.bearer_token and len(s.bearer_token) > 24 else None
        ),
        "ready_to_save": s.status == "success" and bool(s.bearer_token and s.session_cookie),
    }


def complete_qr_login(session_id: str, *, verify: bool = True) -> dict[str, Any]:
    """扫码成功后写入 .env。"""
    from app.services.otws_auth import apply_credentials

    with _lock:
        s = _sessions.get(session_id)
        if not s:
            raise KeyError("扫码会话不存在")
        if s.status != "success":
            raise RuntimeError(s.message or f"当前状态: {s.status}")
        bearer = s.bearer_token or ""
        cookie = s.session_cookie or ""
        _sessions.pop(session_id, None)

    return apply_credentials(bearer_token=bearer, session_cookie=cookie, verify=verify)


def cancel_qr_login(session_id: str) -> None:
    with _lock:
        s = _sessions.get(session_id)
        if s:
            s.status = "cancelled"
            s.message = "已取消"
            _sessions.pop(session_id, None)


def _purge_expired_sessions() -> None:
    now = time.monotonic()
    expired = [sid for sid, s in _sessions.items() if now > s.deadline + 60]
    for sid in expired:
        _sessions.pop(sid, None)
