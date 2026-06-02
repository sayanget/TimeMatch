"""ZKTeco 考勤机：从浏览器 curl 解析 Cookie 并写入 .env。"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from app.adapters.zkeco_client import ZkecoClient, ZkecoClientError
from app.services.otws_env import mask_token, update_env_values

_SKIP_EXTRA_KEYS = frozenset(
    {
        "sessionid",
        "csrftoken",
        "dept_ids",
        "cometime",
        "enddate",
    }
)


def _normalize_curl_text(curl_text: str) -> str:
    text = curl_text.replace("\r\n", "\n").strip()
    text = re.sub(r"\\\s*\n\s*", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text


def _extract_curl_url(text: str) -> str | None:
    m = re.search(r"curl\s+['\"]?(https?://[^'\"\s]+)['\"]?", text, re.IGNORECASE)
    return m.group(1) if m else None


def _extract_cookie_from_curl(text: str) -> str:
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


def _build_extra_cookie(parts: dict[str, str]) -> str:
    """除 sessionid/csrftoken/dept_ids/日期 外的 Cookie 片段（如 acw_tc）。"""
    out: list[str] = []
    for k, v in parts.items():
        kl = k.lower()
        if kl in _SKIP_EXTRA_KEYS:
            continue
        if kl.startswith("search_url") and not v:
            continue
        if not v:
            continue
        out.append(f"{k}={v}")
    return "; ".join(out)


def parse_zkeco_curl(curl_text: str) -> dict[str, Any]:
    """解析 oehr-zkeco 浏览器 curl，提取 sessionid / csrftoken / dept_ids 等。"""
    text = _normalize_curl_text(curl_text)
    if not text:
        raise ValueError("请粘贴完整的 curl 命令")

    url = _extract_curl_url(text)
    cookie = _extract_cookie_from_curl(text)
    if not cookie:
        raise ValueError("未找到 -b / --cookie，请从 F12 复制含 Cookie 的 curl")

    parts = _parse_cookie_parts(cookie)
    session_id = parts.get("sessionid") or parts.get("session_id") or ""
    csrf = parts.get("csrftoken") or parts.get("csrf_token") or ""
    dept_ids = parts.get("dept_ids") or ""

    if not session_id:
        raise ValueError("Cookie 中缺少 sessionid")

    base_url = ""
    if url:
        parsed = urlparse(url)
        if parsed.scheme and parsed.netloc:
            base_url = f"{parsed.scheme}://{parsed.netloc}"

    extra = _build_extra_cookie(parts)
    hints: list[str] = []
    if not csrf:
        hints.append("未找到 csrftoken，部分 POST 可能失败")
    if not dept_ids:
        hints.append("未找到 dept_ids，将沿用 .env 中 ZKECO_DEPT_IDS")
    if "acw_tc" not in {k.lower() for k in parts}:
        hints.append("建议 Cookie 中含 acw_tc（WAF）")

    return {
        "request_url": url,
        "base_url": base_url or None,
        "session_id": session_id,
        "csrf_token": csrf,
        "dept_ids": dept_ids or None,
        "extra_cookie": extra or None,
        "session_preview": mask_token(session_id, head=8, tail=6),
        "csrf_preview": mask_token(csrf, head=8, tail=6) if csrf else None,
        "cookie_parts": {
            "has_sessionid": bool(session_id),
            "has_csrftoken": bool(csrf),
            "has_dept_ids": bool(dept_ids),
            "has_acw_tc": "acw_tc" in parts or "acw_tc" in {k.lower(): v for k, v in parts.items()},
        },
        "hints": hints,
    }


def save_zkeco_credentials(
    *,
    session_id: str,
    csrf_token: str = "",
    dept_ids: str | None = None,
    extra_cookie: str | None = None,
    base_url: str | None = None,
) -> None:
    updates: dict[str, str] = {
        "ZKECO_SESSION_ID": session_id.strip(),
        "ZKECO_CSRF_TOKEN": (csrf_token or "").strip(),
        "ATTENDANCE_PROVIDER": "zkeco",
    }
    if dept_ids:
        updates["ZKECO_DEPT_IDS"] = dept_ids.strip()
    if extra_cookie is not None:
        updates["ZKECO_EXTRA_COOKIE"] = extra_cookie.strip().rstrip(";")
    if base_url:
        updates["ZKECO_BASE_URL"] = base_url.rstrip("/")
    update_env_values(updates)


def apply_zkeco_curl(curl_text: str, *, verify: bool = True) -> dict[str, Any]:
    """解析 curl 并可选校验后写入 .env。"""
    parsed = parse_zkeco_curl(curl_text)
    save_zkeco_credentials(
        session_id=parsed["session_id"],
        csrf_token=parsed.get("csrf_token") or "",
        dept_ids=parsed.get("dept_ids"),
        extra_cookie=parsed.get("extra_cookie") or "",
        base_url=parsed.get("base_url"),
    )

    result: dict[str, Any] = {
        "message": "已写入 .env：ZKECO_SESSION_ID、ZKECO_CSRF_TOKEN 等",
        "session_preview": parsed["session_preview"],
        "csrf_preview": parsed.get("csrf_preview"),
        "dept_ids": parsed.get("dept_ids"),
        "extra_cookie_preview": (
            mask_token(parsed.get("extra_cookie") or "", head=16, tail=8)
            if parsed.get("extra_cookie")
            else None
        ),
        "hints": parsed.get("hints") or [],
    }

    if verify:
        from datetime import date

        from app.config import get_settings

        get_settings.cache_clear()
        try:
            client = ZkecoClient()
            pin = (get_settings().zkeco_default_pins or "WE013207").split(",")[0].strip()
            meta = client.fetch_original_records_meta(
                pin=pin,
                start_date=date(2026, 5, 23),
                end_date=date(2026, 5, 27),
            )
            result["verify_ok"] = bool(meta.get("colModel"))
            result["message"] += "；考勤机接口校验通过"
        except ZkecoClientError as exc:
            result["verify_ok"] = False
            result["verify_error"] = str(exc)
            result["message"] += f"；校验未通过：{exc}"

    return result
