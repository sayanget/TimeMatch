from datetime import date
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.query_range import expand_query_range
from app.db.session import get_db
from app.schemas.portal import (
    PortalReCheckInRequest,
    PortalReCheckInResult,
    PortalDispatchSaveRequest,
    PortalDispatchSaveResult,
    PortalSyncAttendanceRequest,
    PortalSyncAttendanceResult,
)
from app.services.ingestion import ingest_day


def _query_range_meta(start_date: date, end_date: date | None) -> dict:
    q = expand_query_range(start_date, end_date)
    return {
        "start_date": str(q.start),
        "end_date": str(q.display_end),
        "fetch_end_date": str(q.fetch_end),
        "query_extend_days": q.extend_days,
    }


def _upstream_http_detail(exc: Exception) -> str:
    """502 响应：上游 OTWS/考勤机错误的可读说明。"""
    from app.adapters.otws_client import OtwsClientError
    from app.adapters.zkeco_client import ZkecoClientError

    msg = str(exc).strip()
    if isinstance(exc, OtwsClientError):
        if "403" in msg or "鉴权" in msg or "拒绝" in msg:
            return f"{msg}。请返回 /login 完成门户与考勤机登录"
        return msg
    if isinstance(exc, ZkecoClientError):
        return f"{msg}。更新后取消勾选「强制刷新」可优先使用本地缓存"
    return msg


def _persist_query(
    db: Session,
    *,
    query_type: str,
    payload: dict[str, Any],
    pin: str | None = None,
    worker_no: str | None = None,
    worker_id: str | None = None,
) -> int | None:
    from app.services.query_store import persist_ingestion_query

    log_id = persist_ingestion_query(
        db,
        query_type=query_type,
        payload=payload,
        pin=pin,
        worker_no=worker_no,
        worker_id=worker_id,
    )
    if log_id is not None:
        db.commit()
    return log_id


def _cache_lookup(
    db: Session,
    *,
    query_type: str,
    start_date: date,
    end_date: date,
    force_refresh: bool,
    worker_no: str | None = None,
    pin: str | None = None,
    worker_id: str | None = None,
    batch_worker_nos: list[str] | str | None = None,
) -> tuple[dict[str, Any] | None, int | None]:
    if force_refresh:
        return None, None
    from app.services.query_store import find_cached_query

    return find_cached_query(
        db,
        query_type=query_type,
        start_date=start_date,
        end_date=end_date,
        worker_no=worker_no,
        pin=pin,
        worker_id=worker_id,
        batch_worker_nos=batch_worker_nos,
    )


def _query_result(
    db: Session,
    *,
    query_type: str,
    start_date: date,
    end_date: date,
    force_refresh: bool,
    fetch: Any,
    persist_pin: str | None = None,
    persist_worker_no: str | None = None,
    persist_worker_id: str | None = None,
    batch_worker_nos: list[str] | str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """先读本地库，未命中再执行 fetch() 并入库。"""
    cached, log_id = _cache_lookup(
        db,
        query_type=query_type,
        start_date=start_date,
        end_date=end_date,
        force_refresh=force_refresh,
        worker_no=persist_worker_no,
        pin=persist_pin,
        worker_id=persist_worker_id,
        batch_worker_nos=batch_worker_nos,
    )
    if cached is not None:
        out: dict[str, Any] = {
            "code": 200,
            "message": "success",
            "data": cached,
            "saved_query_id": log_id,
            "from_cache": True,
        }
        if extra:
            out.update(extra)
        return out

    data = fetch()
    saved_id: int | None = None
    try:
        saved_id = _persist_query(
            db,
            query_type=query_type,
            payload=data,
            pin=persist_pin,
            worker_no=persist_worker_no,
            worker_id=persist_worker_id or data.get("worker_id"),
        )
    except Exception as exc:
        logger.warning("{} query persist failed: {}", query_type, exc)
        db.rollback()

    out = {
        "code": 200,
        "message": "success",
        "data": data,
        "saved_query_id": saved_id,
        "from_cache": False,
    }
    if extra:
        out.update(extra)
    return out


router = APIRouter(prefix="/api/v1/ingestion", tags=["ingestion"])


@router.post("/run-daily")
def run_daily_ingestion(work_date: date | None = None, db: Session = Depends(get_db)):
    ids = ingest_day(db, work_date)
    return {"code": 200, "message": "success", "data": {"recon_ids": ids, "count": len(ids)}}


@router.get("/zkeco/departments")
def zkeco_departments(flat: bool = Query(True, description="扁平列表，含 path 面包屑")):
    """拉取 ZKTeco 部门树（对应 getDeptData），用于确认 dept_ids 与站点划分。"""
    settings = get_settings()
    if settings.attendance_provider.lower() != "zkeco":
        raise HTTPException(status_code=400, detail="Set ATTENDANCE_PROVIDER=zkeco in .env")

    from app.adapters.zkeco_client import (
        ZkecoClient,
        ZkecoClientError,
        flatten_departments,
        find_department,
    )

    try:
        tree = ZkecoClient().fetch_department_tree()
        depts = flatten_departments(tree)
    except ZkecoClientError as exc:
        raise HTTPException(status_code=502, detail=_upstream_http_detail(exc)) from exc

    configured = settings.zkeco_dept_ids
    highlight = None
    if configured:
        try:
            highlight = find_department(depts, int(configured.split(",")[0].strip()))
        except ValueError:
            pass

    return {
        "code": 200,
        "message": "success",
        "data": {
            "total": len(depts),
            "configured_dept_ids": configured,
            "configured_dept": highlight.__dict__ if highlight else None,
            "departments": [d.__dict__ for d in depts] if flat else tree,
        },
    }


@router.get("/compare/preview")
def compare_preview(
    pin: str = Query(..., description="考勤 PIN / 工号，如 WE013207"),
    start_date: date = Query(...),
    end_date: date | None = Query(None),
    worker_id: str | None = Query(None, description="门户 worker_id"),
    worker_no: str | None = Query(None, description="工号，默认同 pin"),
    batch_log_id: int | None = Query(
        None, description="批量对比记录 ID；指定时从该批次读取该工号"
    ),
    force_refresh: bool = Query(False, description="为 true 时跳过本地库，强制请求 OTWS/考勤机"),
    db: Session = Depends(get_db),
):
    """同一人在日期区间内：门户确认工时 vs 考勤机打卡，按日对比差异。"""
    from app.adapters.otws_client import OtwsClientError
    from app.adapters.zkeco_client import ZkecoClientError
    from app.services.punch_compare import compare_portal_and_zkeco
    from app.services.query_store import get_batch_worker_compare

    end = end_date or start_date
    wno = (worker_no or pin).strip().upper()

    if batch_log_id is not None:
        cached = get_batch_worker_compare(db, batch_log_id=batch_log_id, worker_no=wno)
        if cached and cached.get("days"):
            return {
                "code": 200,
                "message": "success",
                "data": cached,
                "saved_query_id": batch_log_id,
                "from_cache": True,
            }
        raise HTTPException(
            status_code=404,
            detail=f"批量记录 #{batch_log_id} 中未找到工号 {wno} 的对比数据",
        )

    def _fetch() -> dict[str, Any]:
        return compare_portal_and_zkeco(
            pin=pin,
            start_date=start_date,
            end_date=end,
            worker_id=worker_id,
            worker_no=worker_no or pin,
            db=db,
        )

    try:
        return _query_result(
            db,
            query_type="compare",
            start_date=start_date,
            end_date=end,
            force_refresh=force_refresh,
            fetch=_fetch,
            persist_pin=pin,
            persist_worker_no=wno,
            persist_worker_id=worker_id,
        )
    except (OtwsClientError, ZkecoClientError) as exc:
        raise HTTPException(status_code=502, detail=_upstream_http_detail(exc)) from exc
    except Exception as exc:
        logger.exception("compare/preview failed pin={}", pin)
        raise HTTPException(status_code=500, detail=f"对比查询失败: {exc}") from exc


class CompareExportBody(BaseModel):
    """前端已查询的对比结果，直接导出避免重复拉数。"""

    data: dict[str, Any] = Field(..., description="compare/preview 返回的 data 对象")


class BatchComparePreviewBody(BaseModel):
    """批量对比：工号列表 + 日期区间。"""

    worker_nos: list[str] = Field(
        ...,
        min_length=1,
        description="工号列表，也可传单字符串由服务端按逗号/换行拆分",
    )
    start_date: date
    end_date: date | None = None
    concurrency: int | None = Field(None, ge=1, le=10)
    force_refresh: bool = False


class BatchCompareExportBody(BaseModel):
    data: dict[str, Any] = Field(..., description="batch/preview 返回的 data 对象")


@router.get("/compare/export")
def compare_export_get(
    pin: str = Query(...),
    start_date: date = Query(...),
    end_date: date | None = Query(None),
    worker_id: str | None = Query(None),
    worker_no: str | None = Query(None),
    force_refresh: bool = Query(False),
    db: Session = Depends(get_db),
):
    """按查询条件对比并导出 Excel（默认先读本地库）。"""
    from app.adapters.otws_client import OtwsClientError
    from app.adapters.zkeco_client import ZkecoClientError
    from app.services.punch_compare import compare_portal_and_zkeco

    end = end_date or start_date
    wno = (worker_no or pin).strip().upper()

    def _fetch() -> dict[str, Any]:
        return compare_portal_and_zkeco(
            pin=pin,
            start_date=start_date,
            end_date=end,
            worker_id=worker_id,
            worker_no=worker_no or pin,
            db=db,
        )

    try:
        result = _query_result(
            db,
            query_type="compare",
            start_date=start_date,
            end_date=end,
            force_refresh=force_refresh,
            fetch=_fetch,
            persist_pin=pin,
            persist_worker_no=wno,
            persist_worker_id=worker_id,
        )
    except (OtwsClientError, ZkecoClientError) as exc:
        raise HTTPException(status_code=502, detail=_upstream_http_detail(exc)) from exc
    return _compare_xlsx_response(result["data"])


@router.post("/compare/export")
def compare_export_post(body: CompareExportBody):
    """用已加载的对比结果导出 Excel（推荐，不重复请求 OTWS/考勤机）。"""
    if not body.data.get("days"):
        raise HTTPException(status_code=400, detail="data.days is empty — run compare query first")
    return _compare_xlsx_response(body.data)


@router.post("/compare/batch/preview")
def compare_batch_preview(body: BatchComparePreviewBody, db: Session = Depends(get_db)):
    """多工号批量对比（仅工号列表）。"""
    from app.services.batch_compare import compare_batch_preview as run_batch, parse_worker_nos

    end = body.end_date or body.start_date
    nos: list[str] | str = body.worker_nos
    if len(body.worker_nos) == 1 and ("\n" in body.worker_nos[0] or "," in body.worker_nos[0]):
        nos = body.worker_nos[0]
    parsed_nos = parse_worker_nos(nos)

    cached, log_id = _cache_lookup(
        db,
        query_type="batch_compare",
        start_date=body.start_date,
        end_date=end,
        force_refresh=body.force_refresh,
        batch_worker_nos=parsed_nos,
    )
    if cached is not None:
        return {
            "code": 200,
            "message": "success",
            "data": cached,
            "saved_query_id": log_id,
            "from_cache": True,
            "worker_query_log_ids": [],
        }

    try:
        data = run_batch(
            worker_nos=nos,
            start_date=body.start_date,
            end_date=body.end_date,
            concurrency=body.concurrency,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("compare/batch/preview failed")
        raise HTTPException(status_code=500, detail=f"批量对比失败: {exc}") from exc

    saved_id: int | None = None
    worker_log_ids: list[int] = []
    try:
        saved_id = _persist_query(
            db,
            query_type="batch_compare",
            payload=data,
            worker_no=f"BATCH:{len(data.get('workers') or [])}",
        )
        from app.services.query_store import persist_batch_worker_compares

        worker_log_ids = persist_batch_worker_compares(db, data)
        if saved_id is not None or worker_log_ids:
            db.commit()
    except Exception as exc:
        logger.warning("batch compare persist failed: {}", exc)
        db.rollback()

    return {
        "code": 200,
        "message": "success",
        "data": data,
        "saved_query_id": saved_id,
        "worker_query_log_ids": worker_log_ids,
        "from_cache": False,
    }


@router.get("/compare/batch/worker")
def compare_batch_worker(
    worker_no: str = Query(..., description="工号"),
    batch_log_id: int = Query(..., description="批量对比 saved_query_id"),
    db: Session = Depends(get_db),
):
    """从已保存的批量对比记录读取单人详情（不访问 OTWS/考勤机）。"""
    from app.services.query_store import get_batch_worker_compare

    data = get_batch_worker_compare(db, batch_log_id=batch_log_id, worker_no=worker_no)
    if not data or not data.get("days"):
        raise HTTPException(
            status_code=404,
            detail=f"批量记录 #{batch_log_id} 中未找到工号 {worker_no.strip().upper()} 的数据",
        )
    return {
        "code": 200,
        "message": "success",
        "data": data,
        "from_cache": True,
        "saved_query_id": batch_log_id,
    }


@router.post("/compare/batch/export")
def compare_batch_export_post(body: BatchCompareExportBody):
    """用已加载的批量对比结果导出 Excel。"""
    if not body.data.get("workers"):
        raise HTTPException(
            status_code=400,
            detail="data.workers is empty — run batch compare query first",
        )
    return _batch_xlsx_response(body.data)


def _compare_xlsx_response(data: dict[str, Any]) -> StreamingResponse:
    from app.services.compare_export import build_compare_xlsx

    try:
        content, filename = build_compare_xlsx(data)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"export failed: {exc}") from exc
    ascii_name = filename.encode("ascii", "ignore").decode() or "compare_export.xlsx"
    disp = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"
    return StreamingResponse(
        iter([content]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": disp},
    )


def _batch_xlsx_response(data: dict[str, Any]) -> StreamingResponse:
    from app.services.compare_export import build_batch_compare_xlsx

    try:
        content, filename = build_batch_compare_xlsx(data)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"export failed: {exc}") from exc
    ascii_name = filename.encode("ascii", "ignore").decode() or "batch_compare_export.xlsx"
    disp = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"
    return StreamingResponse(
        iter([content]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": disp},
    )


@router.get("/portal/recheck-in-reasons")
def portal_recheck_in_reasons():
    """探测 OTWS 补考勤原因参数（RE_CHECK_IN_REASON）是否可用。"""
    settings = get_settings()
    if settings.portal_provider.lower() != "otws" and not settings.otws_bearer_token:
        raise HTTPException(
            status_code=400,
            detail="Set PORTAL_PROVIDER=otws and OTWS_BEARER_TOKEN in .env",
        )
    from app.adapters.otws_client import OtwsClient, OtwsClientError

    from app.adapters.otws_client import parse_parameter_list_reasons

    try:
        payload = OtwsClient().fetch_parameter_list("RE_CHECK_IN_REASON")
    except OtwsClientError as exc:
        raise HTTPException(status_code=502, detail=_upstream_http_detail(exc)) from exc
    reasons = parse_parameter_list_reasons(payload)
    return {
        "code": 200,
        "available": bool(reasons),
        "parameter_type": "RE_CHECK_IN_REASON",
        "reasons": reasons,
        "otws_code": payload.get("code"),
        "otws_message": payload.get("message"),
        "attendance_index_url": f"{settings.otws_base_url.rstrip('/')}/attendance/index",
        "recheck_note": "补签在考勤记录列表页的行操作中打开弹窗，不在详情页",
    }


class PortalReCheckInCurlBody(BaseModel):
    curl: str = Field(..., min_length=20, description="浏览器复制的 re_check_in curl 完整命令")


@router.post("/portal/re-check-in/parse-curl")
def portal_recheck_in_parse_curl(body: PortalReCheckInCurlBody):
    """解析浏览器 re_check_in curl，提取请求体与鉴权字段（不调用 OTWS）。"""
    from app.adapters.otws_client import parse_re_check_in_curl

    try:
        parsed = parse_re_check_in_curl(body.curl)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"code": 200, "message": "success", "data": parsed}


@router.post("/portal/re-check-in")
def portal_re_check_in(body: PortalReCheckInRequest):
    """
    调用 OTWS 补签接口 POST /api/v2/attendance/re_check_in。
    与门户考勤列表行「补签」弹窗提交一致。
    """
    settings = get_settings()
    if settings.portal_provider.lower() != "otws" and not settings.otws_bearer_token:
        raise HTTPException(
            status_code=400,
            detail="Set PORTAL_PROVIDER=otws and OTWS_BEARER_TOKEN in .env",
        )

    from app.adapters.otws_client import (
        OtwsClient,
        OtwsClientError,
        build_re_check_in_body,
        build_re_check_in_referer,
    )

    att_ids = list(dict.fromkeys(w.strip() for w in body.attendance_ids if w and w.strip()))
    if body.attendance_id and body.attendance_id.strip():
        aid = body.attendance_id.strip()
        if aid not in att_ids:
            att_ids.insert(0, aid)
    if not att_ids:
        raise HTTPException(status_code=400, detail="attendance_id or attendance_ids is required")

    try:
        otws_body = build_re_check_in_body(
            attendance_ids=att_ids,
            check_in_date=body.check_in_date,
            check_in_time=body.check_in_time,
            check_in_type=body.check_in_type,
            reason=body.reason,
            remark=body.remark,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    referer = build_re_check_in_referer(
        base_url=settings.otws_base_url,
        check_in_date=body.check_in_date,
        attendance_id=att_ids[0],
        worker_id=body.worker_id,
        worker_no=body.worker_no,
    )

    try:
        payload = OtwsClient().submit_re_check_in(otws_body, referer=referer)
    except OtwsClientError as exc:
        raise HTTPException(status_code=502, detail=_upstream_http_detail(exc)) from exc

    result = PortalReCheckInResult(
        otws_code=payload.get("code"),
        otws_message=str(payload.get("message") or ""),
        otws_data=payload.get("data"),
        request_body=otws_body,
    )
    return {"code": 200, "message": "success", "data": result.model_dump()}


class PortalDispatchSaveCurlBody(BaseModel):
    curl: str = Field(..., min_length=20, description="浏览器 saveOrUpdate curl")


@router.get("/portal/dispatch/form-options")
def portal_dispatch_form_options(
    warehouse_code: str = "",
    wp_code: str = "",
    work_type_code: str = "",
    hr_supplier_id: str = "",
    service_provider_id: str = "",
    fields: str = Query(
        "",
        description="逗号分隔：warehouses,wp_codes,work_groups,...；留空则按上下文自动推断",
    ),
    need_service_provider: bool = Query(
        False, description="模板无劳务公司时需传 true 才拉 service_providers"
    ),
    refresh: bool = Query(False, description="true 时跳过本地缓存，重新拉取 OTWS"),
    db: Session = Depends(get_db),
):
    """级联拉取补派遣表单下拉（不全量列出无关选项）。"""
    settings = get_settings()
    if settings.portal_provider.lower() != "otws" and not settings.otws_bearer_token:
        raise HTTPException(
            status_code=400,
            detail="Set PORTAL_PROVIDER=otws and OTWS_BEARER_TOKEN in .env",
        )

    from app.adapters.otws_client import OtwsClient, OtwsClientError
    from app.services.dispatch_form_options import fetch_dispatch_form_options

    field_list = [f.strip() for f in fields.split(",") if f.strip()] or None
    try:
        data = fetch_dispatch_form_options(
            OtwsClient(),
            warehouse_code=warehouse_code.strip(),
            wp_code=wp_code.strip(),
            work_type_code=work_type_code.strip(),
            hr_supplier_id=hr_supplier_id.strip(),
            service_provider_id=service_provider_id.strip(),
            fields=field_list,
            need_service_provider=need_service_provider,
            db=db,
            refresh=refresh,
        )
    except OtwsClientError as exc:
        raise HTTPException(status_code=502, detail=_upstream_http_detail(exc)) from exc
    return {"code": 200, "message": "success", "data": data}


@router.get("/portal/dispatch/save-rules")
def portal_dispatch_save_rules():
    """OTWS tmp_worker_disp/saveOrUpdate 字段说明与入口 URL。"""
    from app.services.dispatch_save import (
        dispatch_form_cascade,
        dispatch_form_sections,
        dispatch_save_field_docs,
    )

    settings = get_settings()
    base = settings.otws_base_url.rstrip("/")
    return {
        "code": 200,
        "message": "success",
        "data": {
            "otws_api": "/api/v2/tmp_worker_disp/saveOrUpdate",
            "arm_api": "/api/v1/ingestion/portal/dispatch/save-or-update",
            "arm_form_options_api": "/api/v1/ingestion/portal/dispatch/form-options",
            "dispatch_index_url": f"{base}/employee/temporaryWorkerDispatch/index",
            "field_docs": dispatch_save_field_docs(),
            "form_sections": dispatch_form_sections(),
            "form_cascade": dispatch_form_cascade(),
            "notes": [
                "type=add 为新增当日派遣；type=update 需明细 id",
                "date / effective_date / invalid_date 通常为同一工作日",
                "worker_id_set 为门户 worker_id 数组，通常仅 1 个",
                "模板字段可从对比查询 day.dispatch_save.template 预填",
            ],
        },
    }


@router.post("/portal/dispatch/save-or-update/parse-curl")
def portal_dispatch_save_parse_curl(body: PortalDispatchSaveCurlBody):
    """解析浏览器 saveOrUpdate curl（不调用 OTWS）。"""
    from app.adapters.otws_client import parse_tmp_worker_disp_save_curl

    try:
        parsed = parse_tmp_worker_disp_save_curl(body.curl)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"code": 200, "message": "success", "data": parsed}


@router.post("/portal/dispatch/save-or-update")
def portal_dispatch_save_or_update(
    body: PortalDispatchSaveRequest,
    db: Session = Depends(get_db),
):
    """
    调用 OTWS POST /api/v2/tmp_worker_disp/saveOrUpdate。
    与门户「临时工派遣」页 saveOrUpdate 一致。
    """
    settings = get_settings()
    if settings.portal_provider.lower() != "otws" and not settings.otws_bearer_token:
        raise HTTPException(
            status_code=400,
            detail="Set PORTAL_PROVIDER=otws and OTWS_BEARER_TOKEN in .env",
        )

    from app.adapters.otws_client import (
        OtwsClient,
        OtwsClientError,
        build_tmp_worker_disp_referer,
        build_tmp_worker_disp_save_body,
    )
    from app.services.dispatch_save import merge_dispatch_save_request
    from app.services.worker_resolve import resolve_portal_worker_id

    merged = merge_dispatch_save_request(
        work_date=body.work_date,
        worker_no=body.worker_no,
        worker_id=body.worker_id,
        save_type=body.save_type,
        template=body.template,
        overrides=body.overrides,
    )
    wid = str(merged.get("worker_id") or body.worker_id or "").strip()
    wno = str(merged.get("worker_no") or body.worker_no or "").strip().upper()
    if not wid and wno:
        resolved = resolve_portal_worker_id(
            wno,
            start_date=body.work_date,
            end_date=body.work_date,
            db=db,
        )
        if resolved.worker_id:
            merged["worker_id"] = resolved.worker_id
            body.worker_id = resolved.worker_id
    if not str(merged.get("worker_id") or "").strip():
        raise HTTPException(
            status_code=400,
            detail=f"无法解析 worker_id（工号 {wno or body.worker_no}）",
        )
    try:
        otws_body = build_tmp_worker_disp_save_body(merged)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    referer = build_tmp_worker_disp_referer(base_url=settings.otws_base_url)
    try:
        payload = OtwsClient().submit_tmp_worker_disp_save_or_update(
            otws_body, referer=referer
        )
    except OtwsClientError as exc:
        raise HTTPException(status_code=502, detail=_upstream_http_detail(exc)) from exc

    result = PortalDispatchSaveResult(
        otws_code=payload.get("code"),
        otws_message=str(payload.get("message") or ""),
        otws_data=payload.get("data"),
        request_body=otws_body,
    )
    return {"code": 200, "message": "success", "data": result.model_dump()}


@router.post("/portal/sync-attendance")
def portal_sync_attendance(body: PortalSyncAttendanceRequest):
    """
    调用 OTWS「更新考勤」：按自定义时间段同步门户考勤数据。
    与门户页面「更新考勤」按钮相同（sync_attendance）。
    """
    settings = get_settings()
    if settings.portal_provider.lower() != "otws" and not settings.otws_bearer_token:
        raise HTTPException(
            status_code=400,
            detail="Set PORTAL_PROVIDER=otws and OTWS_BEARER_TOKEN in .env",
        )

    from app.adapters.otws_client import OtwsClient, OtwsClientError

    warehouse = (body.warehouse_code or settings.otws_default_warehouse_code or "").strip()
    if not warehouse:
        raise HTTPException(status_code=400, detail="warehouse_code is required")

    worker_ids = list(dict.fromkeys(w.strip() for w in body.worker_id_list if w and w.strip()))
    worker_no = (body.worker_no or "").strip()
    explicit_wid = (body.worker_id or "").strip()

    if worker_no:
        from app.services.worker_resolve import resolve_portal_worker_id

        try:
            resolved = resolve_portal_worker_id(
                worker_no, start_date=body.start_date, end_date=body.end_date
            ).worker_id
        except OtwsClientError as exc:
            raise HTTPException(status_code=502, detail=_upstream_http_detail(exc)) from exc
        if not resolved:
            raise HTTPException(
                status_code=404,
                detail=f"worker_no {worker_no} not found in portal for date range",
            )
        if explicit_wid and explicit_wid != resolved:
            logger.warning(
                "sync_attendance: worker_id {} ignored; using {} from worker_no {}",
                explicit_wid,
                resolved,
                worker_no,
            )
        worker_ids = [resolved]
    elif explicit_wid:
        worker_ids = [explicit_wid]

    try:
        payload = OtwsClient().sync_attendance(
            start_date=body.start_date,
            end_date=body.end_date,
            warehouse_code=warehouse,
            wp_code=body.wp_code,
            work_group=body.work_group,
            worker_id_list=worker_ids,
            worker_name_list=body.worker_name_list,
        )
    except OtwsClientError as exc:
        raise HTTPException(status_code=502, detail=_upstream_http_detail(exc)) from exc

    result = PortalSyncAttendanceResult(
        start_date=body.start_date.isoformat(),
        end_date=body.end_date.isoformat(),
        warehouse_code=warehouse,
        wp_code=body.wp_code,
        work_group=body.work_group,
        worker_id_list=worker_ids,
        worker_name_list=body.worker_name_list,
        otws_code=payload.get("code"),
        otws_message=str(payload.get("message") or ""),
        otws_data=payload.get("data"),
    )
    return {"code": 200, "message": "success", "data": result.model_dump()}


@router.get("/query-logs")
def list_query_logs(
    worker_no: str | None = Query(None),
    query_type: str | None = Query(None, description="compare | portal | zkeco"),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    """查询已保存的预览/对比记录列表。"""
    from app.services.query_store import list_query_logs as _list

    return {"code": 200, "message": "success", "data": _list(db, worker_no=worker_no, query_type=query_type, limit=limit)}


@router.get("/query-logs/{log_id}")
def get_query_log(
    log_id: int,
    db: Session = Depends(get_db),
):
    """获取单次查询的完整 payload（含按日明细）。"""
    from app.services.query_store import get_query_log as _get

    row = _get(db, log_id)
    if not row:
        raise HTTPException(status_code=404, detail="query log not found")
    return {"code": 200, "message": "success", "data": row}


@router.get("/portal/preview")
def portal_preview(
    start_date: date = Query(...),
    end_date: date | None = Query(None),
    worker_id: str | None = Query(None, description="门户 worker_id，如 1996629657037832192"),
    worker_no: str | None = Query(None, description="工号，如 WE013207"),
    force_refresh: bool = Query(False, description="为 true 时跳过本地库，强制请求 OTWS"),
    db: Session = Depends(get_db),
):
    """直连 OTWS 门户考勤分页接口，解析按人按日的排班/工时。"""
    settings = get_settings()
    if settings.portal_provider.lower() != "otws" and not settings.otws_bearer_token:
        raise HTTPException(
            status_code=400,
            detail="Set PORTAL_PROVIDER=otws and OTWS_BEARER_TOKEN in .env",
        )
    if not worker_id and not worker_no:
        raise HTTPException(status_code=400, detail="Provide worker_id or worker_no")

    from app.adapters.otws_client import OtwsClientError
    from app.adapters.portal import get_portal_adapter, portal_shift_to_dict

    end = end_date or start_date
    query = expand_query_range(start_date, end_date)
    adapter = get_portal_adapter()
    worker_ids = [worker_id] if worker_id else None

    def _fetch() -> dict[str, Any]:
        shifts = adapter.fetch_shifts_range(
            query.start,
            query.fetch_end,
            worker_id_list=worker_ids,
            worker_no=worker_no,
        )
        shifts_f = [s for s in shifts if query.start <= s.work_date <= query.display_end]
        by_date: dict[str, list] = {}
        for s in shifts_f:
            by_date.setdefault(str(s.work_date), []).append(portal_shift_to_dict(s))
        return {
            "worker_id": worker_id,
            "worker_no": worker_no or (shifts_f[0].worker_no if shifts_f else None),
            "employee_name": shifts_f[0].employee_name if shifts_f else None,
            **_query_range_meta(start_date, end_date),
            "total": len(shifts_f),
            "shifts": [portal_shift_to_dict(s) for s in shifts_f],
            "by_work_date": by_date,
        }

    try:
        return _query_result(
            db,
            query_type="portal",
            start_date=start_date,
            end_date=end,
            force_refresh=force_refresh,
            fetch=_fetch,
            persist_worker_no=worker_no,
            persist_worker_id=worker_id,
        )
    except OtwsClientError as exc:
        raise HTTPException(status_code=502, detail=_upstream_http_detail(exc)) from exc


@router.get("/zkeco/preview")
def zkeco_preview(
    pin: str = Query(..., description="考勤 PIN，如 WE013207"),
    start_date: date = Query(...),
    end_date: date | None = Query(None),
    force_refresh: bool = Query(False, description="为 true 时跳过本地库，强制请求考勤机"),
    db: Session = Depends(get_db),
):
    """直连 ZKTeco 原始打卡接口，用于联调（需配置 .env 中的 ZKECO_*）。"""
    settings = get_settings()
    if settings.attendance_provider.lower() != "zkeco":
        raise HTTPException(
            status_code=400,
            detail="Set ATTENDANCE_PROVIDER=zkeco in .env to use this endpoint",
        )
    from app.adapters.attendance import ZkecoAttendanceAdapter, build_zkeco_by_display_date
    from app.core.timezone_utils import app_tz
    from app.adapters.zkeco_client import ZkecoClientError

    end = end_date or start_date
    query = expand_query_range(start_date, end_date)
    adapter = ZkecoAttendanceAdapter()

    def _fetch() -> dict[str, Any]:
        from app.adapters.zkeco_client import ZkecoClient, pivot_row_to_parsed_cells
        from app.adapters.attendance import apply_next_day_out_punch_borrow

        client = ZkecoClient()
        meta = client.fetch_original_records_meta(
            pin=pin, start_date=query.start, end_date=query.fetch_end
        )
        raw_rows, records_all = adapter.fetch_pin_range(
            pin,
            query.start,
            query.display_end,
            fetch_end_date=query.fetch_end,
        )
        by_display = build_zkeco_by_display_date(
            pin,
            records_all,
            raw_rows,
            query_start=query.start,
            query_display_end=query.display_end,
            query_fetch_end=query.fetch_end,
            tz=app_tz(),
        )
        apply_next_day_out_punch_borrow(by_display)
        records = [by_display[d] for d in sorted(by_display)]
        pivot_row = raw_rows[0] if raw_rows else None
        parsed_cells = pivot_row_to_parsed_cells(
            pivot_row,
            pin=pin,
            start_date=query.start,
            end_date=query.fetch_end,
            tz=app_tz(),
            cutoff_hour=settings.zkeco_work_day_cutoff_hour,
            cutoff_enabled=settings.zkeco_work_day_cutoff_enabled,
        )
        return {
            "pin": pin,
            "worker_no": pin,
            "employee_name": records[0].employee_name if records else None,
            **_query_range_meta(start_date, end_date),
            "col_model": meta.get("colModel") if meta else None,
            "pivot_row": raw_rows[0] if raw_rows else None,
            "parsed_day_cells": parsed_cells,
            "aggregated_by_day": [_record_to_dict(r) for r in records],
        }

    try:
        return _query_result(
            db,
            query_type="zkeco",
            start_date=start_date,
            end_date=end,
            force_refresh=force_refresh,
            fetch=_fetch,
            persist_pin=pin,
            persist_worker_no=pin.strip().upper(),
        )
    except ZkecoClientError as exc:
        raise HTTPException(status_code=502, detail=_upstream_http_detail(exc)) from exc


def _record_to_dict(record) -> dict:
    return {
        "attendance_person_id": record.attendance_person_id,
        "employee_name": record.employee_name,
        "work_date": str(record.work_date),
        "first_punch": record.first_punch.isoformat() if record.first_punch else None,
        "last_punch": record.last_punch.isoformat() if record.last_punch else None,
        "raw_punch_count": len(record.raw_punches),
        "has_meal_punch": record.has_meal_punch,
        "raw_punches": [p.isoformat() for p in record.raw_punches],
        "borrowed_out_punch": (
            record.borrowed_out_punch.isoformat() if record.borrowed_out_punch else None
        ),
    }
