"""批量工号对比：复用单人 compare_portal_and_zkeco。"""

from __future__ import annotations

import re
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from typing import Any

from loguru import logger
from app.adapters.otws_client import OtwsClientError
from app.adapters.zkeco_client import ZkecoClientError
from app.config import get_settings
from app.core.query_range import expand_query_range
from app.services.punch_compare import compare_portal_and_zkeco

_WORKER_NO_RE = re.compile(r"^[A-Za-z0-9_-]+$")

# 按日 issue_code → 批量表「主要问题」中文摘要
ISSUE_CODE_ZH: dict[str, str] = {
    "ok": "已覆盖",
    "missing_portal": "待同步门户",
    "missing_zkeco": "无考勤记录",
    "portal_abnormal": "门户异常",
    "empty": "无记录",
}


def issue_code_zh(code: str | None) -> str:
    if not code:
        return ""
    c = str(code).strip()
    return ISSUE_CODE_ZH.get(c, c)


def parse_worker_nos(values: list[str] | str | None) -> list[str]:
    """解析工号列表：支持数组、逗号/空白/换行分隔字符串。"""
    if values is None:
        return []
    items: list[str] = []
    if isinstance(values, str):
        parts = re.split(r"[\s,;，；]+", values.strip())
        items.extend(parts)
    else:
        for v in values:
            if isinstance(v, str):
                items.extend(re.split(r"[\s,;，；]+", v.strip()))
    seen: set[str] = set()
    out: list[str] = []
    for raw in items:
        no = raw.strip().upper()
        if not no or no in seen:
            continue
        seen.add(no)
        out.append(no)
    return out


def _worker_status(days: list[dict[str, Any]]) -> str:
    if not days:
        return "empty"
    if all(
        d.get("match_status") == "ok" and not (d.get("diffs") or []) for d in days
    ):
        return "ok"
    if any(d.get("match_status") == "error" for d in days):
        return "error"
    return "issues"


def _top_issue_codes(days: list[dict[str, Any]], *, limit: int = 3) -> list[str]:
    codes = [str(d.get("issue_code") or "") for d in days if d.get("issue_code") and d.get("issue_code") != "ok"]
    return [issue_code_zh(c) for c, _ in Counter(codes).most_common(limit)]


def _issue_day_count(days: list[dict[str, Any]]) -> int:
    return sum(
        1
        for d in days
        if d.get("match_status") != "ok" or (d.get("diffs") or [])
    )


def _portal_record_from_day(portal: dict[str, Any], *, work_date: str) -> dict[str, Any]:
    """单日门户考勤记录（批量响应中的显式结构）。"""
    return {
        "has_portal": True,
        "work_date": work_date,
        "portal_attendance_id": portal.get("portal_attendance_id"),
        "portal_person_id": portal.get("portal_person_id"),
        "worker_no": portal.get("worker_no"),
        "employee_name": portal.get("employee_name"),
        "on_work_time": portal.get("on_work_time"),
        "off_work_time": portal.get("off_work_time"),
        "on_work_time_recheck_in": portal.get("on_work_time_recheck_in"),
        "off_work_time_recheck_in": portal.get("off_work_time_recheck_in"),
        "cal_on_work_time": portal.get("cal_on_work_time") or portal.get("shift_start"),
        "cal_off_work_time": portal.get("cal_off_work_time") or portal.get("shift_end"),
        "shift_start": portal.get("shift_start"),
        "shift_end": portal.get("shift_end"),
        "plan_hours": portal.get("plan_hours"),
        "work_shift_name": portal.get("work_shift_name"),
        "attend_status": portal.get("attend_status"),
        "confirm_status": portal.get("confirm_status"),
        "abnormal_cause": portal.get("abnormal_cause"),
        "vendor_id": portal.get("vendor_id"),
    }


def _enrich_days_coverage_flags(days: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """为按日对比补充 has_portal / has_zkeco，便于批量筛选。"""
    out: list[dict[str, Any]] = []
    for day in days:
        d = dict(day)
        d["has_portal"] = d.get("portal") is not None
        d["has_zkeco"] = d.get("zkeco") is not None
        out.append(d)
    return out


def _build_worker_portal(
    days: list[dict[str, Any]],
    *,
    start_date: date,
    end_date: date,
) -> dict[str, Any]:
    """
    批量结果中每人显式的门户区块：
    - records: 有门户记录的日历日列表
    - by_work_date: 展示区间内每日是否有门户（无则为 null）
    """
    records: list[dict[str, Any]] = []
    by_work_date: dict[str, dict[str, Any] | None] = {}
    d = start_date
    while d <= end_date:
        by_work_date[str(d)] = None
        d += timedelta(days=1)

    for day in days:
        wd = str(day.get("work_date") or "")[:10]
        if not wd:
            continue
        portal = day.get("portal")
        if portal and isinstance(portal, dict):
            rec = _portal_record_from_day(portal, work_date=wd)
            records.append(rec)
            by_work_date[wd] = rec
        elif wd in by_work_date:
            by_work_date[wd] = None

    summary = {
        "record_count": len(records),
        "missing_days": sum(1 for day in days if day.get("has_zkeco") and not day.get("has_portal")),
        "portal_only_days": sum(1 for day in days if day.get("has_portal") and not day.get("has_zkeco")),
        "needs_sync_days": sum(1 for day in days if day.get("issue_code") == "missing_portal"),
        "coverage_ok_days": sum(
            1
            for day in days
            if day.get("has_portal") and day.get("has_zkeco") and day.get("issue_code") in ("ok", "portal_abnormal")
        ),
    }
    return {
        **summary,
        "records": records,
        "by_work_date": by_work_date,
    }


def _compare_one_worker(
    worker_no: str,
    start_date: date,
    end_date: date,
) -> dict[str, Any]:
    from app.db.session import SessionLocal

    pin = worker_no
    db = SessionLocal()
    try:
        data = compare_portal_and_zkeco(
            pin=pin,
            start_date=start_date,
            end_date=end_date,
            worker_no=worker_no,
            db=db,
        )
        days = _enrich_days_coverage_flags(data.get("days") or [])
        status = _worker_status(days)
        return {
            "worker_no": worker_no,
            "pin": pin,
            "worker_id": data.get("worker_id"),
            "employee_name": data.get("employee_name") or "",
            "status": status,
            "issue_days": _issue_day_count(days),
            "top_issues": _top_issue_codes(days),
            "summary": data.get("summary") or {},
            "portal": _build_worker_portal(days, start_date=start_date, end_date=end_date),
            "days": days,
            "dispatch": data.get("dispatch"),
            "dispatch_available": data.get("dispatch_available"),
            "worker_resolve_source": data.get("worker_resolve_source"),
            "dispatch_error": data.get("dispatch_error"),
            "error": None,
        }
    except (OtwsClientError, ZkecoClientError) as exc:
        logger.warning("batch compare {} failed: {}", worker_no, exc)
        return {
            "worker_no": worker_no,
            "pin": pin,
            "status": "failed",
            "issue_days": 0,
            "top_issues": [],
            "summary": {},
            "portal": _build_worker_portal([], start_date=start_date, end_date=end_date),
            "days": [],
            "error": {"code": "upstream_error", "message": str(exc)},
        }
    except Exception as exc:
        logger.exception("batch compare {} unexpected error", worker_no)
        return {
            "worker_no": worker_no,
            "pin": pin,
            "status": "failed",
            "issue_days": 0,
            "top_issues": [],
            "summary": {},
            "portal": _build_worker_portal([], start_date=start_date, end_date=end_date),
            "days": [],
            "error": {"code": "internal_error", "message": str(exc)},
        }
    finally:
        db.close()


def _aggregate_summary(workers: list[dict[str, Any]], errors: list[dict[str, Any]]) -> dict[str, int]:
    day_ok = day_warn = day_error = 0
    worker_ok = worker_issues = worker_failed = worker_empty = 0
    portal_record_days = portal_missing_days = portal_only_days = 0
    for w in workers:
        st = w.get("status")
        if st == "ok":
            worker_ok += 1
        elif st == "failed":
            worker_failed += 1
        elif st == "empty":
            worker_empty += 1
        else:
            worker_issues += 1
        for d in w.get("days") or []:
            ms = d.get("match_status") or "ok"
            if ms == "error":
                day_error += 1
            elif ms == "warn":
                day_warn += 1
            else:
                day_ok += 1
        p = w.get("portal") or {}
        portal_record_days += int(p.get("record_count") or 0)
        portal_missing_days += int(p.get("missing_days") or 0)
        portal_only_days += int(p.get("portal_only_days") or 0)
    return {
        "worker_total": len(workers) + len(errors),
        "worker_ok": worker_ok,
        "worker_with_issues": worker_issues,
        "worker_failed": worker_failed + len(errors),
        "worker_empty": worker_empty,
        "worker_parse_errors": len(errors),
        "day_rows": day_ok + day_warn + day_error,
        "day_ok": day_ok,
        "day_warn": day_warn,
        "day_error": day_error,
        "portal_record_days": portal_record_days,
        "portal_missing_days": portal_missing_days,
        "portal_only_days": portal_only_days,
    }


def compare_batch_preview(
    *,
    worker_nos: list[str],
    start_date: date,
    end_date: date | None = None,
    concurrency: int | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    display_end = end_date or start_date
    query = expand_query_range(start_date, display_end)

    parsed = parse_worker_nos(worker_nos)
    errors: list[dict[str, Any]] = []
    valid: list[str] = []
    max_workers = max(1, settings.batch_compare_max_workers)
    for no in parsed:
        if len(valid) >= max_workers:
            errors.append(
                {
                    "worker_no": no,
                    "code": "limit_exceeded",
                    "message": f"超过批量上限 {max_workers}，未处理",
                }
            )
            continue
        if not _WORKER_NO_RE.match(no):
            errors.append(
                {
                    "worker_no": no,
                    "code": "invalid_worker_no",
                    "message": "工号格式无效",
                }
            )
            continue
        valid.append(no)

    if not valid and not errors:
        raise ValueError("请提供至少一个工号")

    conc = concurrency if concurrency is not None else settings.batch_compare_concurrency
    if settings.portal_provider.lower() == "otws" or settings.otws_bearer_token:
        conc = min(conc, max(1, settings.batch_compare_otws_max_concurrency))
    conc = max(1, min(conc, len(valid) or 1))

    workers: list[dict[str, Any]] = []
    if valid:
        with ThreadPoolExecutor(max_workers=conc) as pool:
            futures = {
                pool.submit(_compare_one_worker, no, start_date, display_end): no
                for no in valid
            }
            by_no: dict[str, dict[str, Any]] = {}
            for fut in as_completed(futures):
                no = futures[fut]
                by_no[no] = fut.result()
            workers = [by_no[no] for no in valid]

    summary = _aggregate_summary(workers, errors)
    otws_serial = bool(
        settings.portal_provider.lower() == "otws" or settings.otws_bearer_token
    )
    return {
        "batch_id": str(uuid.uuid4()),
        "source": "list",
        "start_date": str(query.start),
        "end_date": str(query.display_end),
        "fetch_end_date": str(query.fetch_end),
        "query_extend_days": query.extend_days,
        "concurrency": conc,
        "otws_request_mode": "serial_lock" if otws_serial else "parallel",
        "otws_max_concurrency": settings.batch_compare_otws_max_concurrency if otws_serial else None,
        "worker_nos_requested": parsed,
        "summary": summary,
        "workers": workers,
        "errors": errors,
    }
