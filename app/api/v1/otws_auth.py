"""OTWS 门户登录与凭证配置 API。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.adapters.otws_client import OtwsClientError
from app.services.otws_auth import (
    apply_credentials,
    login_with_password,
    parse_curl_credentials,
    parse_curl_detailed,
    verify_credentials,
)
from app.services.otws_env import mask_token, read_otws_credentials

router = APIRouter(prefix="/api/v1/otws", tags=["otws-auth"])


class PasswordLoginBody(BaseModel):
    username: str = Field(..., min_length=1, description="OTWS 账号/工号/邮箱")
    password: str = Field(..., min_length=1)
    verify: bool = True


class CurlLoginBody(BaseModel):
    curl: str = Field(..., min_length=20, description="浏览器复制的 curl 整段")
    verify: bool = True


class ManualCredentialsBody(BaseModel):
    bearer_token: str = Field(..., min_length=10)
    session_cookie: str = Field(..., min_length=5)
    verify: bool = True


class QrCompleteBody(BaseModel):
    session_id: str
    verify: bool = True


@router.get("/auth/status")
def auth_status():
    """当前 OTWS 凭证是否已配置（不返回完整密钥）。"""
    cred = read_otws_credentials()
    return {
        "code": 200,
        "message": "success",
        "data": {
            "configured": cred["configured"],
            "portal_provider": cred["portal_provider"],
            "bearer_preview": mask_token(cred["bearer_token"]),
            "cookie_preview": mask_token(cred["session_cookie"], head=20, tail=12),
            "has_session": bool(
                cred["session_cookie"]
                and (
                    "SESSION=" in (cred["session_cookie"] or "").upper()
                    or "token=" in (cred["session_cookie"] or "").lower()
                )
            ),
        },
    }


@router.post("/auth/login")
def auth_login_password(body: PasswordLoginBody):
    """账号密码登录 OTWS，成功后写入 .env。"""
    try:
        creds = login_with_password(body.username, body.password)
    except OtwsClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    bearer = creds.get("bearer_token") or ""
    if not bearer.strip():
        raise HTTPException(
            status_code=502,
            detail="登录未返回 Bearer，请使用「粘贴 curl」配置",
        )
    try:
        result = apply_credentials(
            bearer_token=bearer,
            session_cookie=creds["session_cookie"],
            verify=body.verify,
        )
    except (OtwsClientError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {
        "code": 200,
        "message": "success",
        "data": {**result, "mode": creds.get("mode"), "bearer_preview": mask_token(bearer)},
    }


@router.post("/auth/parse-curl")
def auth_parse_curl(body: CurlLoginBody):
    """仅解析 curl，不写入 .env（用于登录页预览）。"""
    try:
        detail = parse_curl_detailed(body.curl)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "code": 200,
        "message": "success",
        "data": {
            **detail,
            "bearer_preview": mask_token(detail["bearer_token"]),
            "cookie_preview": mask_token(detail["session_cookie"], head=24, tail=16),
        },
    }


@router.post("/auth/login-curl")
def auth_login_curl(body: CurlLoginBody):
    """解析 curl，提取 Bearer / Cookie 并写入 .env。"""
    try:
        creds = parse_curl_credentials(body.curl)
        result = apply_credentials(
            bearer_token=creds["bearer_token"],
            session_cookie=creds["session_cookie"],
            verify=body.verify,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OtwsClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {
        "code": 200,
        "message": "success",
        "data": {
            **result,
            "bearer_preview": mask_token(creds["bearer_token"]),
        },
    }


@router.post("/auth/save")
def auth_save_manual(body: ManualCredentialsBody):
    """手动填入 Bearer 与 Cookie 并保存。"""
    try:
        result = apply_credentials(
            bearer_token=body.bearer_token,
            session_cookie=body.session_cookie,
            verify=body.verify,
        )
    except (OtwsClientError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"code": 200, "message": "success", "data": result}


@router.post("/auth/qr/start")
def auth_qr_start():
    """启动 Playwright 扫码登录，返回二维码截图（base64 PNG）。"""
    from app.services.otws_qr_login import start_qr_login

    try:
        data = start_qr_login()
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"code": 200, "message": "success", "data": data}


@router.get("/auth/qr/status/{session_id}")
def auth_qr_status(session_id: str):
    """轮询扫码状态。"""
    from app.services.otws_qr_login import get_qr_status

    try:
        data = get_qr_status(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"code": 200, "message": "success", "data": data}


@router.post("/auth/qr/complete")
def auth_qr_complete(body: QrCompleteBody):
    """扫码成功后写入 .env。"""
    from app.services.otws_qr_login import complete_qr_login

    try:
        result = complete_qr_login(body.session_id, verify=body.verify)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OtwsClientError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"code": 200, "message": "success", "data": result}


@router.post("/auth/qr/cancel/{session_id}")
def auth_qr_cancel(session_id: str):
    from app.services.otws_qr_login import cancel_qr_login

    cancel_qr_login(session_id)
    return {"code": 200, "message": "success", "data": {"session_id": session_id}}


@router.post("/auth/verify")
def auth_verify():
    """用当前 .env 凭证探测 attendance/page。"""
    cred = read_otws_credentials()
    if not cred["session_cookie"]:
        raise HTTPException(status_code=400, detail="未配置 OTWS_SESSION_COOKIE")
    bearer = cred["bearer_token"] or ""
    result = verify_credentials(bearer_token=bearer, session_cookie=cred["session_cookie"])
    if not result.get("ok"):
        raise HTTPException(status_code=502, detail=result.get("message"))
    return {"code": 200, "message": "success", "data": result}
