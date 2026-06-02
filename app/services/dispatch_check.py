"""OTWS 临时工派遣（tmp_worker_disp）解析与考勤对比联动。"""

from __future__ import annotations

from datetime import date
from typing import Any

from app.adapters.otws_client import OtwsClient, OtwsClientError
from app.config import get_settings
from app.services.dispatch_save import extract_day_save_fields, extract_worker_save_defaults


def parse_disp_day_detail(
    detail: dict[str, Any] | None, *, work_date: str
) -> dict[str, Any]:
    """解析 worker_disp_detail_map 中单日派遣明细。"""
    if not detail:
        return {
            "work_date": work_date,
            "status": "none",
            "dispatched": False,
            "dispatch_flag": False,
            "label": "未派遣",
            "save_fields": {},
        }

    flag = bool(detail.get("is_dispatch_flag"))
    rec_id = detail.get("id")
    has_id = rec_id not in (None, "", "null")
    disp_status = detail.get("disp_status")
    disp_status_str = (detail.get("disp_status_str") or "").strip()

    confirmed = (
        has_id
        or disp_status in (1, "1")
        or ("确认" in disp_status_str if disp_status_str else False)
    )

    if confirmed:
        status = "confirmed"
        label = disp_status_str or "已确认派遣"
        dispatched = True
    elif flag:
        status = "flag_only"
        label = "有派遣位但未确认明细"
        dispatched = False
    else:
        status = "none"
        label = "未派遣"
        dispatched = False

    return {
        "work_date": work_date,
        "status": status,
        "dispatched": dispatched,
        "dispatch_flag": flag,
        "label": label,
        "disp_status_str": disp_status_str or None,
        "disp_status": disp_status,
        "record_id": str(rec_id) if has_id else None,
        "work_shift_name": detail.get("work_shift_name"),
        "work_type_name": detail.get("work_type_name"),
        "warehouse_name": detail.get("warehouse_code_name"),
        "wp_code_name": detail.get("wp_code_name"),
        "work_group_name": detail.get("work_group_name"),
        "hr_supplier_name": detail.get("hr_supplier_name"),
        "service_provider_name": detail.get("service_provider_name"),
        "pricing_proposal_name": detail.get("pricing_proposal_name"),
        "attend_scheme_name": detail.get("attend_scheme_name"),
        "effective_date": detail.get("effective_date"),
        "invalid_date": detail.get("invalid_date"),
        "disp_date_str": detail.get("disp_date_str"),
        "use_status": detail.get("use_status"),
        "save_fields": extract_day_save_fields(detail),
    }


def parse_disp_worker_row(row: dict[str, Any]) -> dict[str, Any]:
    """解析 pageList 单条工人记录及按日 map。"""
    detail_map = row.get("worker_disp_detail_map") or {}
    by_date: dict[str, dict[str, Any]] = {}
    if isinstance(detail_map, dict):
        for day_key, detail in detail_map.items():
            if isinstance(detail, dict):
                by_date[str(day_key)] = parse_disp_day_detail(
                    detail, work_date=str(day_key)
                )
            else:
                by_date[str(day_key)] = parse_disp_day_detail(
                    None, work_date=str(day_key)
                )

    return {
        "worker_id": str(row.get("worker_id", "")),
        "worker_no": row.get("worker_no"),
        "worker_name": row.get("worker_name"),
        "job_status": row.get("job_status"),
        "job_status_name": row.get("job_status_name"),
        "supplier_employee_number": row.get("supplier_employee_number"),
        "service_provider_id": row.get("service_provider_id"),
        "service_provider_name": row.get("service_provider_name"),
        "service_provider_code": row.get("service_provider_code"),
        "warehouse_code": row.get("warehouse_code"),
        "warehouse_name": row.get("warehouse_name"),
        "save_defaults": extract_worker_save_defaults(row),
        "by_date": by_date,
    }


def _find_dispatch_row(
    client: OtwsClient,
    *,
    worker_id: str,
    worker_no: str | None,
    start_date: date,
    end_date: date,
) -> dict[str, Any] | None:
    """按 worker_id / 工号在派遣列表中定位单行（worker_id_set 过滤常返回空，需回退扫描）。"""
    target_id = str(worker_id).strip()
    target_no = (worker_no or "").strip().upper()

    rows = client.fetch_tmp_worker_disp_list(
        start_date=start_date,
        end_date=end_date,
        worker_id_set=[target_id],
    )
    for row in rows:
        if str(row.get("worker_id", "")).strip() == target_id:
            return row

    rows = client.fetch_tmp_worker_disp_list(
        start_date=start_date,
        end_date=end_date,
        worker_id_set=[],
    )
    for row in rows:
        if str(row.get("worker_id", "")).strip() == target_id:
            return row
        if target_no and str(row.get("worker_no", "")).strip().upper() == target_no:
            return row
    return None


def fetch_worker_dispatch_by_worker_no(
    client: OtwsClient,
    *,
    worker_no: str,
    start_date: date,
    end_date: date,
) -> dict[str, Any] | None:
    """按工号 + 派遣日期区间查 pageList（优先 supplier_employee_number 服务端筛选）。"""
    target_no = (worker_no or "").strip().upper()
    if not target_no:
        return None

    settings = get_settings()
    use_filter = settings.otws_dispatch_resolve_use_worker_no_filter
    page_cap = 1 if use_filter else max(1, settings.otws_max_pages)
    page_size = settings.otws_page_size
    total: int | None = None
    page_num = 1

    while page_num <= page_cap:
        payload = client.fetch_tmp_worker_disp_page(
            start_date=start_date,
            end_date=end_date,
            worker_id_set=[],
            page_num=page_num,
            page_size=page_size,
            supplier_employee_number=target_no if use_filter else "",
        )
        data = payload.get("data") or {}
        batch = data.get("list") or []
        if not isinstance(batch, list):
            break
        for row in batch:
            if not isinstance(row, dict):
                continue
            row_no = str(row.get("worker_no", "")).strip().upper()
            supplier_no = str(row.get("supplier_employee_number", "")).strip().upper()
            if row_no == target_no or supplier_no == target_no:
                return parse_disp_worker_row(row)
        if total is None:
            try:
                total = int(data.get("total") or 0)
            except (TypeError, ValueError):
                total = 0
        if page_num * page_size >= total or len(batch) < page_size:
            break
        page_num += 1

    return None


def fetch_worker_dispatch(
    client: OtwsClient,
    *,
    worker_id: str,
    start_date: date,
    end_date: date,
    worker_no: str | None = None,
) -> dict[str, Any] | None:
    """拉取单人在日期区间内的派遣信息；无记录返回 None。"""
    row = _find_dispatch_row(
        client,
        worker_id=worker_id,
        worker_no=worker_no,
        start_date=start_date,
        end_date=end_date,
    )
    if not row:
        return None
    return parse_disp_worker_row(row)


def fetch_worker_dispatch_for_query(
    client: OtwsClient,
    *,
    worker_no: str,
    start_date: date,
    end_date: date,
    worker_id: str | None = None,
) -> dict[str, Any] | None:
    """
    对比查询用：优先按工号+时间段从派遣 pageList 取 worker_id/worker_no，
    再回退 worker_id 精确查找。
    """
    parsed = fetch_worker_dispatch_by_worker_no(
        client, worker_no=worker_no, start_date=start_date, end_date=end_date
    )
    if parsed:
        return parsed
    wid = str(worker_id or "").strip()
    if not wid:
        return None
    return fetch_worker_dispatch(
        client,
        worker_id=wid,
        start_date=start_date,
        end_date=end_date,
        worker_no=worker_no,
    )


def dispatch_diffs_for_day(
    dispatch: dict[str, Any] | None,
    *,
    has_portal: bool,
    has_zkeco: bool,
) -> list[str]:
    """根据派遣状态与门户/考勤有无，生成核对提示。"""
    if not dispatch:
        return []
    diffs: list[str] = []
    status = dispatch.get("status")
    dispatched = dispatch.get("dispatched")
    has_work = has_portal or has_zkeco

    if has_portal and has_zkeco and not dispatched:
        if status == "flag_only":
            diffs.append("门户与考勤已覆盖，但派遣仅有空标记、未确认明细")
        elif status == "none":
            diffs.append("门户与考勤已覆盖，但当日未确认派遣")
    elif dispatched and not has_work:
        shift = dispatch.get("work_shift_name") or "—"
        diffs.append(f"当日已确认派遣（{shift}），但门户与考勤机均无记录")
    elif status == "flag_only" and not has_work:
        diffs.append("当日有派遣位标记，但未确认派遣且无门户/考勤记录")

    return diffs


def dispatch_day_for_date(
    worker_dispatch: dict[str, Any] | None, work_date: date
) -> dict[str, Any]:
    key = work_date.isoformat()
    if worker_dispatch:
        by_date = worker_dispatch.get("by_date") or {}
        if key in by_date:
            return by_date[key]
    return parse_disp_day_detail(None, work_date=key)
