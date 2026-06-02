"""ZKTeco 考勤机凭证配置 API。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.adapters.zkeco_client import ZkecoClientError
from app.config import get_settings
from app.services.otws_env import mask_token
from app.services.zkeco_auth import apply_zkeco_curl, parse_zkeco_curl

router = APIRouter(prefix="/api/v1/zkeco", tags=["zkeco-auth"])


class CurlBody(BaseModel):
    curl: str = Field(..., min_length=20, description="浏览器复制的 curl 整段")
    verify: bool = True


@router.get("/auth/status")
def auth_status():
    """当前 ZKTeco 凭证是否已配置（不返回完整密钥）。"""
    s = get_settings()
    session_id = (s.zkeco_session_id or "").strip()
    csrf = (s.zkeco_csrf_token or "").strip()
    return {
        "code": 200,
        "message": "success",
        "data": {
            "configured": bool(session_id),
            "attendance_provider": s.attendance_provider,
            "base_url": s.zkeco_base_url,
            "session_preview": mask_token(session_id, head=8, tail=6),
            "csrf_preview": mask_token(csrf, head=8, tail=6) if csrf else None,
            "dept_ids": s.zkeco_dept_ids or None,
            "extra_cookie_preview": (
                mask_token(s.zkeco_extra_cookie, head=16, tail=8)
                if s.zkeco_extra_cookie
                else None
            ),
        },
    }


@router.post("/auth/parse-curl")
def auth_parse_curl(body: CurlBody):
    """仅解析 curl，不写入 .env。"""
    try:
        detail = parse_zkeco_curl(body.curl)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"code": 200, "message": "success", "data": detail}


@router.post("/auth/login-curl")
def auth_login_curl(body: CurlBody):
    """解析 curl 并写入 .env。"""
    try:
        result = apply_zkeco_curl(body.curl, verify=body.verify)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ZkecoClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if body.verify and result.get("verify_ok") is False:
        raise HTTPException(
            status_code=502,
            detail=result.get("verify_error") or "考勤机接口校验失败",
        )
    return {"code": 200, "message": "success", "data": result}


@router.post("/auth/verify")
def auth_verify():
    """用当前 .env 凭证探测 original_records 列定义。"""
    from datetime import date

    from app.adapters.zkeco_client import ZkecoClient

    s = get_settings()
    if not (s.zkeco_session_id or "").strip():
        raise HTTPException(status_code=400, detail="未配置 ZKECO_SESSION_ID")

    pin = (s.zkeco_default_pins or "WE013207").split(",")[0].strip()
    try:
        client = ZkecoClient()
        meta = client.fetch_original_records_meta(
            pin=pin,
            start_date=date.today(),
            end_date=date.today(),
        )
    except ZkecoClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    ok = bool(meta.get("colModel"))
    if not ok:
        raise HTTPException(status_code=502, detail="接口未返回 colModel")
    return {
        "code": 200,
        "message": "success",
        "data": {"ok": True, "pin": pin, "columns": len(meta.get("colModel") or [])},
    }
