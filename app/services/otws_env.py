"""读写项目根目录 .env 中的 OTWS 凭证。"""

from __future__ import annotations

import re
from pathlib import Path

from app.config import _PROJECT_ROOT, get_settings

_ENV_PATH = _PROJECT_ROOT / ".env"

_OTWS_KEYS = (
    "OTWS_BEARER_TOKEN",
    "OTWS_SESSION_COOKIE",
    "PORTAL_PROVIDER",
)


def env_file_path() -> Path:
    return _ENV_PATH


def read_otws_credentials() -> dict[str, str | None]:
    settings = get_settings()
    token = (settings.otws_bearer_token or "").strip() or None
    cookie = (settings.otws_session_cookie or "").strip() or None
    return {
        "bearer_token": token,
        "session_cookie": cookie,
        "portal_provider": settings.portal_provider,
        "configured": bool(token and cookie),
    }


def mask_token(token: str | None, *, head: int = 12, tail: int = 8) -> str:
    if not token:
        return ""
    if len(token) <= head + tail + 3:
        return token[:4] + "…"
    return f"{token[:head]}…{token[-tail:]}"


def normalize_otws_cookie(cookie: str) -> str:
    """
    去重 Cookie 键（保留最后一次出现）。
    扫码/SSO 登录后 Playwright 常合并多域 Cookie，导致重复 SESSION/acw_tc，OTWS 会 403。
    """
    if not cookie:
        return ""
    pairs: dict[str, str] = {}
    order: list[str] = []
    for seg in cookie.split(";"):
        seg = seg.strip()
        if not seg or "=" not in seg:
            continue
        k, _, v = seg.partition("=")
        k = k.strip()
        if k not in pairs:
            order.append(k)
        pairs[k] = v.strip()
    return "; ".join(f"{k}={pairs[k]}" for k in order)


def sync_token_cookie(*, bearer_token: str, session_cookie: str) -> str:
    """确保 Cookie 中 token= 与 Authorization Bearer 一致。"""
    bearer = (bearer_token or "").strip()
    cookie = normalize_otws_cookie(session_cookie)
    if not bearer or not cookie:
        return cookie
    parts: dict[str, str] = {}
    order: list[str] = []
    for seg in cookie.split(";"):
        seg = seg.strip()
        if not seg or "=" not in seg:
            continue
        k, _, v = seg.partition("=")
        k = k.strip()
        if k not in parts:
            order.append(k)
        parts[k] = v.strip()
    if "token" in parts:
        parts["token"] = bearer
    else:
        order.insert(0, "token")
        parts["token"] = bearer
    return "; ".join(f"{k}={parts[k]}" for k in order)


def update_env_values(updates: dict[str, str]) -> None:
    """更新 .env 中指定键，保留其余行与注释。"""
    path = _ENV_PATH
    lines: list[str] = []
    if path.exists():
        lines = path.read_text(encoding="utf-8").splitlines()

    done: set[str] = set()
    out: list[str] = []
    key_re = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=")

    for line in lines:
        m = key_re.match(line.strip())
        if m and m.group(1) in updates:
            key = m.group(1)
            out.append(f"{key}={updates[key]}")
            done.add(key)
        else:
            out.append(line)

    for key, val in updates.items():
        if key not in done:
            out.append(f"{key}={val}")

    path.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
    get_settings.cache_clear()


def save_otws_credentials(*, bearer_token: str, session_cookie: str) -> None:
    cookie = sync_token_cookie(
        bearer_token=bearer_token.strip(),
        session_cookie=session_cookie.strip().rstrip(";"),
    )
    update_env_values(
        {
            "OTWS_BEARER_TOKEN": bearer_token.strip(),
            "OTWS_SESSION_COOKIE": cookie,
            "PORTAL_PROVIDER": "otws",
        }
    )
