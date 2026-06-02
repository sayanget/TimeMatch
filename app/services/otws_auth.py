"""OTWS 登录：账号密码尝试、curl 解析、凭证校验。"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

import httpx
from loguru import logger

from app.adapters.otws_client import OtwsClient, OtwsClientError
from app.config import get_settings
from app.services.otws_env import save_otws_credentials, sync_token_cookie

_CURL_AUTH_RE = re.compile(
    r"Authorization:\s*Bearer\s+([^\s\\'\"]+)",
    re.IGNORECASE,
)


def _normalize_curl_text(curl_text: str) -> str:
    """合并换行续行符，便于解析多行 curl。"""
    text = curl_text.replace("\r\n", "\n").strip()
    text = re.sub(r"\\\s*\n\s*", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text


def _extract_curl_url(text: str) -> str | None:
    m = re.search(r"curl\s+['\"]?(https?://[^'\"\s]+)['\"]?", text, re.IGNORECASE)
    return m.group(1) if m else None


def _extract_cookie_from_curl(text: str) -> str:
    """支持 -b 'token=…; SESSION=…' 整段引号包裹（OTWS 常见）。"""
    for pat in (
        r"(?:-b|--cookie)\s+'([^']*)'",
        r'(?:-b|--cookie)\s+"([^"]*)"',
        r"(?:-b|--cookie)\s+([^\s]+)",
    ):
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            return m.group(1).strip()
    return ""


def _parse_cookie_parts(cookie: str) -> dict[str, str]:
    parts: dict[str, str] = {}
    for seg in cookie.split(";"):
        seg = seg.strip()
        if "=" not in seg:
            continue
        k, _, v = seg.partition("=")
        parts[k.strip()] = v.strip()
    return parts


def parse_curl_detailed(curl_text: str) -> dict[str, Any]:
    """
    解析浏览器 curl（支持 attendance/page、login/current_user_info 等）。
    返回 Bearer、完整 Cookie 及分项说明。
    """
    text = _normalize_curl_text(curl_text)
    if not text:
        raise ValueError("请粘贴完整的 curl 命令")

    url = _extract_curl_url(text)
    bearer_match = _CURL_AUTH_RE.search(text)
    if not bearer_match:
        bearer_match = re.search(
            r"Bearer\s+(eyJ[A-Za-z0-9_\-\.]+)",
            text,
            re.IGNORECASE,
        )

    cookie = _extract_cookie_from_curl(text)
    bearer = (bearer_match.group(1) if bearer_match else "").strip().strip("'\"")
    parts = _parse_cookie_parts(cookie) if cookie else {}
    if not bearer and parts.get("token", "").startswith("eyJ"):
        bearer = parts["token"]

    if not bearer:
        raise ValueError(
            "未找到 Bearer Token：请确认 curl 含 Authorization: Bearer … 或 Cookie 中的 token="
        )
    if not cookie:
        raise ValueError("未找到 -b / --cookie，请复制完整 curl")

    cookie = sync_token_cookie(bearer_token=bearer, session_cookie=cookie)
    parts = _parse_cookie_parts(cookie)

    # token= 与 Authorization 应一致（OTWS 门户惯例）
    token_cookie = parts.get("token", "")
    if token_cookie and token_cookie != bearer:
        logger.warning("Cookie token= 与 Authorization Bearer 不一致，以 Authorization 为准")

    hints: list[str] = []
    raw_cookie = _extract_cookie_from_curl(text)
    if raw_cookie.upper().count("SESSION=") > 1:
        hints.append("Cookie 含多个 SESSION（SSO+门户），保存时将自动去重")
    if not parts.get("SESSION"):
        hints.append("Cookie 中无 SESSION，建议重新登录后复制 curl")
    if not parts.get("acw_tc"):
        hints.append("Cookie 中无 acw_tc（WAF），部分环境可能 403")
    if url and "current_user_info" in url:
        hints.append("此为登录态探测接口，可用于校验凭证；批量对比仍建议另拷 attendance/page 的 curl")

    return {
        "bearer_token": bearer,
        "session_cookie": cookie,
        "request_url": url,
        "cookie_parts": {
            "has_token": bool(parts.get("token")),
            "has_session": bool(parts.get("SESSION")),
            "has_acw_tc": bool(parts.get("acw_tc")),
            "session_preview": (
                f"{parts.get('SESSION', '')[:8]}…{parts.get('SESSION', '')[-6:]}"
                if parts.get("SESSION")
                else None
            ),
        },
        "hints": hints,
    }


def parse_curl_credentials(curl_text: str) -> dict[str, str]:
    """从浏览器复制的 curl 命令提取 Bearer 与 Cookie。"""
    detail = parse_curl_detailed(curl_text)
    return {
        "bearer_token": detail["bearer_token"],
        "session_cookie": detail["session_cookie"],
    }


def _cookie_header_from_jar(jar: httpx.Cookies) -> str:
    parts = [f"{name}={value}" for name, value in jar.items()]
    return "; ".join(parts)


def _extract_bearer_from_payload(payload: dict[str, Any]) -> str | None:
    candidates: list[Any] = [
        payload.get("access_token"),
        payload.get("token"),
        payload.get("data", {}).get("access_token") if isinstance(payload.get("data"), dict) else None,
        payload.get("data", {}).get("token") if isinstance(payload.get("data"), dict) else None,
    ]
    for item in candidates:
        if isinstance(item, str) and item.startswith("eyJ"):
            return item
    return None


def _login_body_variants(username: str, password: str) -> list[dict[str, Any]]:
    u = username.strip()
    p = password
    return [
        {"username": u, "password": p},
        {"account": u, "password": p},
        {"userName": u, "password": p},
        {"loginName": u, "password": p},
        {"email": u, "password": p},
    ]


def login_with_password(username: str, password: str) -> dict[str, str]:
    """
    尝试 OTWS 账号密码登录（先访问 /login 拿 WAF Cookie，再 POST 常见登录 API）。
    成功则返回 bearer_token + session_cookie。
    """
    settings = get_settings()
    base = settings.otws_base_url.rstrip("/")
    paths = [
        p.strip()
        for p in (settings.otws_login_paths or "").split(",")
        if p.strip()
    ] or ["/api/v2/login", "/api/v2/auth/login", "/api/v2/user/login"]

    headers_base = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN",
        "Content-Type": "application/json",
        "Origin": base,
        "Referer": f"{base}/login",
        "Time-Zone": settings.otws_time_zone,
        "X-Requested-With": "XMLHttpRequest",
    }

    last_error = "未知错误"
    with httpx.Client(timeout=settings.otws_request_timeout, follow_redirects=True) as client:
        client.get(f"{base}/login", headers=headers_base)

        for path in paths:
            url = f"{base}{path}"
            for body in _login_body_variants(username, password):
                try:
                    resp = client.post(url, json=body, headers=headers_base)
                except httpx.HTTPError as exc:
                    last_error = str(exc)
                    continue

                if resp.status_code == 403:
                    last_error = "网关拒绝 (403)，请改用「粘贴 curl」方式配置"
                    continue
                if resp.status_code >= 400:
                    last_error = f"HTTP {resp.status_code}: {(resp.text or '')[:200]}"
                    continue

                bearer: str | None = None
                try:
                    payload = resp.json()
                    if isinstance(payload, dict):
                        bearer = _extract_bearer_from_payload(payload)
                        code = payload.get("code")
                        if code not in (0, "0", None) and not bearer:
                            last_error = str(payload.get("message") or payload)
                            continue
                except Exception:
                    payload = None

                auth_header = resp.headers.get("Authorization") or resp.headers.get("authorization")
                if auth_header and auth_header.lower().startswith("bearer "):
                    bearer = auth_header.split(" ", 1)[1].strip()

                cookie_str = _cookie_header_from_jar(client.cookies)
                if not cookie_str:
                    last_error = "登录响应未包含 Session Cookie"
                    continue

                if not bearer:
                    last_error = "登录响应未包含 Bearer Token，请改用「粘贴 curl」"
                    continue

                return {
                    "bearer_token": bearer,
                    "session_cookie": cookie_str,
                    "mode": "password",
                }

    raise OtwsClientError(
        f"账号密码登录失败：{last_error}。"
        "建议在浏览器登录 OTWS 后，从 F12 复制 attendance/page 的 curl 到本页「粘贴 curl」。"
    )


def _probe_session_only(cookie_str: str) -> dict[str, Any]:
    """仅用 Cookie 探测 attendance/page 是否可用。"""
    settings = get_settings()
    end = date.today()
    start = end - timedelta(days=7)
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "Cookie": cookie_str,
        "Origin": settings.otws_base_url.rstrip("/"),
        "Referer": f"{settings.otws_base_url.rstrip('/')}/attendance/index",
        "Time-Zone": settings.otws_time_zone,
    }
    body = {
        "attend_status": ["NORMAL", "ABNORMAL", "NO_ATTENDANCE"],
        "confirm_status": settings.otws_attend_confirm_status,
        "attend_date_start": start.isoformat(),
        "attend_date_end": end.isoformat(),
        "worker_id_list": [],
        "page_size": 1,
        "page_index": 1,
    }
    url = f"{settings.otws_base_url.rstrip('/')}/api/v2/attendance/page"
    try:
        with httpx.Client(timeout=settings.otws_request_timeout, follow_redirects=True) as client:
            resp = client.post(url, json=body, headers=headers)
        if resp.status_code in (401, 403):
            return {"session_ok": False}
        payload = resp.json()
        if isinstance(payload, dict) and payload.get("code") in (0, "0", None):
            return {"session_ok": True, "bearer_token": ""}
    except Exception:
        return {"session_ok": False}
    return {"session_ok": False}


def _verify_current_user_info(*, bearer_token: str, session_cookie: str) -> dict[str, Any]:
    settings = get_settings()
    base = settings.otws_base_url.rstrip("/")
    url = f"{base}/api/v2/login/current_user_info"
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Authorization": f"Bearer {bearer_token}",
        "Content-Type": "application/json",
        "Cookie": session_cookie,
        "Origin": base,
        "Referer": f"{base}/home",
        "Time-Zone": settings.otws_time_zone,
    }
    with httpx.Client(timeout=settings.otws_request_timeout, follow_redirects=True) as client:
        resp = client.post(url, json={}, headers=headers)
    if resp.status_code in (401, 403):
        return {"ok": False, "message": f"current_user_info HTTP {resp.status_code}"}
    payload = resp.json()
    if isinstance(payload, dict) and payload.get("code") not in (0, "0", None):
        return {
            "ok": False,
            "message": str(payload.get("message") or payload),
        }
    data = payload.get("data") if isinstance(payload, dict) else None
    name = None
    if isinstance(data, dict):
        name = data.get("userName") or data.get("username") or data.get("name")
    return {"ok": True, "user_name": name, "via": "current_user_info"}


def verify_credentials(*, bearer_token: str, session_cookie: str) -> dict[str, Any]:
    """写入前校验：先 current_user_info，再 attendance/page。"""
    get_settings.cache_clear()
    save_otws_credentials(bearer_token=bearer_token, session_cookie=session_cookie)

    user_probe = _verify_current_user_info(
        bearer_token=bearer_token, session_cookie=session_cookie
    )
    if not user_probe.get("ok"):
        return {"ok": False, "message": user_probe.get("message")}

    try:
        end = date.today()
        start = end - timedelta(days=7)
        client = OtwsClient()
        payload = client.fetch_attendance_page(
            start_date=start,
            end_date=end,
            page_index=1,
            page_size=1,
        )
        data = payload.get("data") or {}
        msg = "凭证有效，已写入 .env"
        if user_probe.get("user_name"):
            msg += f"（用户 {user_probe['user_name']}）"
        return {
            "ok": True,
            "total": data.get("total"),
            "user_name": user_probe.get("user_name"),
            "message": msg,
        }
    except OtwsClientError as exc:
        return {"ok": False, "message": str(exc)}


def apply_credentials(
    *, bearer_token: str, session_cookie: str, verify: bool = True
) -> dict[str, Any]:
    bearer = bearer_token.strip()
    cookie = session_cookie.strip()
    if not cookie:
        raise ValueError("SESSION Cookie 不能为空")
    if not bearer:
        raise ValueError("Bearer Token 不能为空（请从 curl 的 Authorization 头复制）")
    if verify:
        return verify_credentials(bearer_token=bearer, session_cookie=cookie)
    save_otws_credentials(bearer_token=bearer, session_cookie=cookie)
    return {"ok": True, "message": "已写入 .env（未校验）"}
