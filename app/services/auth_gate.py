"""统一鉴权门禁：门户 OTWS + 考勤机 ZKTeco 均就绪后才可进入核对页。"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.config import get_settings
from app.services.otws_env import mask_token, read_otws_credentials


def _portal_required() -> bool:
    return get_settings().portal_provider.lower() == "otws"


def _zkeco_required() -> bool:
    return get_settings().attendance_provider.lower() == "zkeco"


def _portal_configured() -> bool:
    cred = read_otws_credentials()
    cookie = cred.get("session_cookie") or ""
    return bool(
        cred.get("configured")
        and cred.get("bearer_token")
        and cookie
        and "SESSION=" in cookie.upper()
    )


def _zkeco_configured() -> bool:
    s = get_settings()
    return bool((s.zkeco_session_id or "").strip())


def _verify_portal() -> dict[str, Any]:
    from app.adapters.otws_client import OtwsClient, OtwsClientError
    from app.services.otws_auth import _verify_current_user_info
    from app.services.otws_env import read_otws_credentials

    cred = read_otws_credentials()
    bearer = cred.get("bearer_token") or ""
    cookie = cred.get("session_cookie") or ""
    if not bearer or not cookie:
        return {"ok": False, "message": "未配置 Bearer 或 Cookie"}

    user = _verify_current_user_info(bearer_token=bearer, session_cookie=cookie)
    if not user.get("ok"):
        return {"ok": False, "message": user.get("message") or "门户登录态无效"}

    try:
        end = date.today()
        start = end - timedelta(days=7)
        payload = OtwsClient().fetch_attendance_page(
            start_date=start, end_date=end, page_index=1, page_size=1
        )
        total = (payload.get("data") or {}).get("total")
        return {
            "ok": True,
            "message": "门户凭证有效",
            "user_name": user.get("user_name"),
            "attendance_total": total,
        }
    except OtwsClientError as exc:
        return {"ok": False, "message": str(exc)}


def _verify_zkeco() -> dict[str, Any]:
    from app.adapters.zkeco_client import ZkecoClient, ZkecoClientError

    s = get_settings()
    if not (s.zkeco_session_id or "").strip():
        return {"ok": False, "message": "未配置 ZKECO_SESSION_ID"}

    pin = (s.zkeco_default_pins or "WE013207").split(",")[0].strip()
    try:
        client = ZkecoClient()
        meta = client.fetch_original_records_meta(
            pin=pin,
            start_date=date.today(),
            end_date=date.today(),
        )
        if not meta.get("colModel"):
            return {"ok": False, "message": "考勤机接口未返回列定义"}
        return {
            "ok": True,
            "message": "考勤机凭证有效",
            "columns": len(meta.get("colModel") or []),
        }
    except ZkecoClientError as exc:
        return {"ok": False, "message": str(exc)}


def portal_status(*, verify: bool = False) -> dict[str, Any]:
    required = _portal_required()
    if not required:
        return {
            "required": False,
            "configured": True,
            "verified": True,
            "ready": True,
            "session_valid": True,
            "needs_relogin": False,
            "needs_login": False,
            "provider": get_settings().portal_provider,
            "message": "当前为 mock 门户，无需登录",
        }

    configured = _portal_configured()
    cred = read_otws_credentials()
    out: dict[str, Any] = {
        "required": True,
        "configured": configured,
        "verified": False,
        "ready": False,
        "session_valid": False,
        "needs_relogin": False,
        "needs_login": not configured,
        "provider": "otws",
        "bearer_preview": mask_token(cred.get("bearer_token")),
        "cookie_preview": mask_token(cred.get("session_cookie"), head=20, tail=12),
        "has_session": "SESSION=" in (cred.get("session_cookie") or "").upper(),
    }
    if not configured:
        out["message"] = "请完成门户登录（Bearer + Cookie）"
        return out

    if verify:
        probe = _verify_portal()
        out["verified"] = bool(probe.get("ok"))
        out["verify_message"] = probe.get("message")
        out["session_valid"] = out["verified"]
        out["needs_relogin"] = not out["verified"]
        out["needs_login"] = not out["verified"]
        out["ready"] = out["verified"]
        out["user_name"] = probe.get("user_name")
        if not out["verified"]:
            out["message"] = probe.get("message") or "门户凭证已失效，请重新登录"
        else:
            out["message"] = probe.get("message") or "门户凭证有效"
    else:
        out["verified"] = None
        out["ready"] = True
        out["message"] = "门户凭证已配置（未探测）"
    return out


def zkeco_status(*, verify: bool = False) -> dict[str, Any]:
    required = _zkeco_required()
    if not required:
        return {
            "required": False,
            "configured": True,
            "verified": True,
            "ready": True,
            "session_valid": True,
            "needs_relogin": False,
            "needs_login": False,
            "provider": get_settings().attendance_provider,
            "message": "当前为 mock 考勤，无需登录",
        }

    s = get_settings()
    configured = _zkeco_configured()
    out: dict[str, Any] = {
        "required": True,
        "configured": configured,
        "verified": False,
        "ready": False,
        "session_valid": False,
        "needs_relogin": False,
        "needs_login": not configured,
        "provider": "zkeco",
        "session_preview": mask_token(s.zkeco_session_id, head=8, tail=6),
        "csrf_preview": mask_token(s.zkeco_csrf_token, head=8, tail=6) if s.zkeco_csrf_token else None,
        "dept_ids": s.zkeco_dept_ids or None,
    }
    if not configured:
        out["message"] = "请配置考勤机 Cookie（sessionid / csrftoken）"
        return out

    if verify:
        probe = _verify_zkeco()
        out["verified"] = bool(probe.get("ok"))
        out["verify_message"] = probe.get("message")
        out["session_valid"] = out["verified"]
        out["needs_relogin"] = not out["verified"]
        out["needs_login"] = not out["verified"]
        out["ready"] = out["verified"]
        if not out["verified"]:
            out["message"] = probe.get("message") or "考勤机凭证已失效，请重新登录"
        else:
            out["message"] = probe.get("message") or "考勤机凭证有效"
    else:
        out["verified"] = None
        out["ready"] = True
        out["message"] = "考勤机凭证已配置（未探测）"
    return out


def get_auth_readiness(*, verify: bool | None = None) -> dict[str, Any]:
    """
    汇总两端鉴权状态。

    verify=None（默认）：若 .env 中已有参数则先调用上游验证；无参数则要求登录。
    verify=True：强制探测（save / 进入核对前）。
    verify=False：仅看是否已写入 .env，不探测。
    """
    get_settings.cache_clear()
    portal_req = _portal_required()
    zkeco_req = _zkeco_required()
    portal_cfg = _portal_configured() if portal_req else True
    zkeco_cfg = _zkeco_configured() if zkeco_req else True
    configured = portal_cfg and zkeco_cfg

    if verify is None:
        portal_verify = portal_cfg if portal_req else False
        zkeco_verify = zkeco_cfg if zkeco_req else False
        probed = portal_verify or zkeco_verify
    elif verify:
        portal_verify = zkeco_verify = True
        probed = True
    else:
        portal_verify = zkeco_verify = False
        probed = False

    portal = portal_status(verify=portal_verify)
    zkeco = zkeco_status(verify=zkeco_verify)

    pending_steps: list[str] = []
    if portal.get("needs_login"):
        pending_steps.append("portal")
    if zkeco.get("needs_login"):
        pending_steps.append("zkeco")

    session_valid = bool(
        (not portal.get("required") or portal.get("session_valid"))
        and (not zkeco.get("required") or zkeco.get("session_valid"))
    )
    can_enter = session_valid if probed else False
    ready = can_enter if probed else configured

    return {
        "ready": ready,
        "configured": configured,
        "probed": probed,
        "verify": verify,
        "portal": portal,
        "zkeco": zkeco,
        "pending_steps": pending_steps,
        "can_enter": can_enter,
        "message": (
            "鉴权有效，可进入核对"
            if can_enter
            else (
                "部分凭证已失效，请仅重新登录失效项"
                if probed and configured and pending_steps
                else "请完成登录配置"
            )
        ),
    }
