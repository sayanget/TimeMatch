"""统一鉴权：门户 + 考勤机就绪状态与全量校验。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.services.auth_gate import get_auth_readiness

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.get("/readiness")
def auth_readiness(
    verify: bool | None = Query(
        None,
        description="None=自动（有参数则探测）；true=强制探测；false=仅看 .env",
    ),
):
    """返回门户 / 考勤机鉴权状态。默认先验证已有参数，失效项才需重新登录。"""
    data = get_auth_readiness(verify=verify)
    return {"code": 200, "message": "success", "data": data}


@router.post("/verify-all")
def auth_verify_all():
    """探测门户 attendance/page 与考勤机 original_records。"""
    data = get_auth_readiness(verify=True)
    if not data.get("can_enter"):
        parts: list[str] = []
        portal = data.get("portal") or {}
        zkeco = data.get("zkeco") or {}
        if portal.get("needs_login"):
            parts.append(portal.get("message") or "门户未就绪")
        if zkeco.get("needs_login"):
            parts.append(zkeco.get("message") or "考勤机未就绪")
        raise HTTPException(status_code=502, detail="；".join(parts) or "鉴权未通过")
    return {"code": 200, "message": "success", "data": data}
