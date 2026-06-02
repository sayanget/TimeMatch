"""将对比/门户/考勤机预览结果写入数据库，并支持先读库再拉数。"""

from __future__ import annotations

from datetime import date
from typing import Any

from loguru import logger
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.query_log import IngestionQueryDay, IngestionQueryLog


def cache_read_enabled() -> bool:
    settings = get_settings()
    return bool(settings.query_log_persist_enabled and settings.query_cache_read_enabled)


def normalize_worker_nos(values: list[str] | str | None) -> tuple[str, ...]:
    if values is None:
        return ()
    items: list[str] = []
    if isinstance(values, str):
        import re

        items.extend(re.split(r"[\s,;，；]+", values.strip()))
    else:
        for v in values:
            if isinstance(v, str):
                import re

                items.extend(re.split(r"[\s,;，；]+", v.strip()))
    seen: set[str] = set()
    out: list[str] = []
    for raw in items:
        no = raw.strip().upper()
        if not no or no in seen:
            continue
        seen.add(no)
        out.append(no)
    return tuple(sorted(out))


def _worker_nos_from_batch_payload(payload: dict[str, Any]) -> tuple[str, ...]:
    requested = payload.get("worker_nos_requested")
    if requested:
        return normalize_worker_nos(list(requested) if isinstance(requested, list) else str(requested))
    workers = payload.get("workers") or []
    nos = [str(w.get("worker_no") or "").strip().upper() for w in workers if w.get("worker_no")]
    return tuple(sorted(set(nos)))


def payload_has_data(query_type: str, payload: dict[str, Any]) -> bool:
    if query_type == "compare":
        return bool(payload.get("days"))
    if query_type == "portal":
        return "shifts" in payload or "by_work_date" in payload
    if query_type == "zkeco":
        return "aggregated_by_day" in payload
    if query_type == "batch_compare":
        return bool(payload.get("workers") is not None or payload.get("worker_nos_requested"))
    return bool(payload)


def _tag_cached(payload: dict[str, Any], log_id: int) -> dict[str, Any]:
    out = dict(payload)
    out["cached_from_query_log_id"] = log_id
    out["from_cache"] = True
    return out


def find_cached_query(
    db: Session,
    *,
    query_type: str,
    start_date: date,
    end_date: date,
    worker_no: str | None = None,
    pin: str | None = None,
    worker_id: str | None = None,
    batch_worker_nos: list[str] | str | None = None,
) -> tuple[dict[str, Any] | None, int | None]:
    """按类型与查询条件取最近一次缓存；返回 (payload, log_id)。"""
    if not cache_read_enabled():
        return None, None

    if query_type == "batch_compare":
        want = normalize_worker_nos(batch_worker_nos)
        if not want:
            return None, None
        rows = db.execute(
            select(IngestionQueryLog)
            .where(
                IngestionQueryLog.query_type == "batch_compare",
                IngestionQueryLog.start_date == start_date,
                IngestionQueryLog.end_date == end_date,
            )
            .order_by(IngestionQueryLog.id.desc())
            .limit(30)
        ).scalars().all()
        for row in rows:
            payload = dict(row.payload or {})
            if _worker_nos_from_batch_payload(payload) == want and payload_has_data(query_type, payload):
                return _tag_cached(payload, row.id), row.id
        return None, None

    stmt = (
        select(IngestionQueryLog)
        .where(
            IngestionQueryLog.query_type == query_type,
            IngestionQueryLog.start_date == start_date,
            IngestionQueryLog.end_date == end_date,
        )
        .order_by(IngestionQueryLog.id.desc())
        .limit(1)
    )

    if query_type in ("compare", "zkeco"):
        key = (worker_no or pin or "").strip().upper()
        if not key:
            return None, None
        stmt = stmt.where(IngestionQueryLog.worker_no == key)
    elif query_type == "portal":
        wno = (worker_no or "").strip().upper()
        wid = (worker_id or "").strip()
        if wno:
            stmt = stmt.where(IngestionQueryLog.worker_no == wno)
        elif wid:
            stmt = stmt.where(IngestionQueryLog.worker_id == wid)
        else:
            return None, None
    else:
        return None, None

    row = db.execute(stmt).scalars().first()
    if not row:
        return None, None
    payload = dict(row.payload or {})
    if not payload_has_data(query_type, payload):
        return None, None
    return _tag_cached(payload, row.id), row.id


def find_cached_compare(
    db: Session,
    *,
    worker_no: str,
    start_date: date,
    end_date: date,
) -> dict[str, Any] | None:
    payload, _ = find_cached_query(
        db,
        query_type="compare",
        start_date=start_date,
        end_date=end_date,
        worker_no=worker_no,
    )
    return payload


def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _extract_day_rows(query_type: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if query_type == "compare":
        for day in payload.get("days") or []:
            if not isinstance(day, dict):
                continue
            wd = _parse_date(day.get("work_date"))
            if not wd:
                continue
            diffs = day.get("diffs") or []
            rows.append(
                {
                    "work_date": wd,
                    "match_status": day.get("match_status"),
                    "diffs_text": "；".join(str(d) for d in diffs) if diffs else None,
                    "day_payload": day,
                }
            )
    elif query_type == "portal":
        for shift in payload.get("shifts") or []:
            if not isinstance(shift, dict):
                continue
            wd = _parse_date(shift.get("work_date"))
            if not wd:
                continue
            rows.append(
                {
                    "work_date": wd,
                    "match_status": shift.get("attend_status"),
                    "diffs_text": shift.get("abnormal_cause"),
                    "day_payload": shift,
                }
            )
    elif query_type == "batch_compare":
        for w in payload.get("workers") or []:
            if not isinstance(w, dict):
                continue
            wno = str(w.get("worker_no") or "").strip().upper()
            name = w.get("employee_name")
            for day in w.get("days") or []:
                if not isinstance(day, dict):
                    continue
                wd = _parse_date(day.get("work_date"))
                if not wd:
                    continue
                diffs = day.get("diffs") or []
                day_payload = dict(day)
                day_payload["worker_no"] = wno
                day_payload["employee_name"] = name
                rows.append(
                    {
                        "work_date": wd,
                        "match_status": day.get("match_status"),
                        "diffs_text": "；".join(str(d) for d in diffs) if diffs else None,
                        "day_payload": day_payload,
                    }
                )
    elif query_type == "zkeco":
        for rec in payload.get("aggregated_by_day") or []:
            if not isinstance(rec, dict):
                continue
            wd = _parse_date(rec.get("work_date"))
            if not wd:
                continue
            rows.append(
                {
                    "work_date": wd,
                    "match_status": None,
                    "diffs_text": None,
                    "day_payload": rec,
                }
            )
    return rows


def persist_ingestion_query(
    db: Session,
    *,
    query_type: str,
    payload: dict[str, Any],
    pin: str | None = None,
    worker_no: str | None = None,
    worker_id: str | None = None,
) -> int | None:
    """保存一次查询；返回 query_log.id，未启用时返回 None。"""
    settings = get_settings()
    if not settings.query_log_persist_enabled:
        return None

    start = _parse_date(payload.get("start_date"))
    end = _parse_date(payload.get("end_date"))
    fetch_end = _parse_date(payload.get("fetch_end_date"))

    day_rows = _extract_day_rows(query_type, payload)
    log = IngestionQueryLog(
        query_type=query_type,
        pin=(pin or payload.get("pin") or "").strip() or None,
        worker_no=(
            (worker_no or payload.get("worker_no") or pin or "").strip().upper() or None
        ),
        worker_id=(worker_id or payload.get("worker_id") or "").strip() or None,
        employee_name=(payload.get("employee_name") or "").strip() or None,
        start_date=start,
        end_date=end,
        fetch_end_date=fetch_end,
        day_count=len(day_rows),
        summary=payload.get("summary") if query_type in ("compare", "batch_compare") else None,
        payload=payload,
    )
    db.add(log)
    db.flush()

    for dr in day_rows:
        db.add(
            IngestionQueryDay(
                query_log_id=log.id,
                work_date=dr["work_date"],
                match_status=dr.get("match_status"),
                diffs_text=dr.get("diffs_text"),
                day_payload=dr["day_payload"],
            )
        )

    logger.info(
        "persisted query log id={} type={} worker_no={} days={}",
        log.id,
        query_type,
        log.worker_no,
        len(day_rows),
    )
    return log.id


def list_query_logs(
    db: Session,
    *,
    worker_no: str | None = None,
    query_type: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    q = select(IngestionQueryLog).order_by(IngestionQueryLog.id.desc()).limit(min(limit, 200))
    if worker_no:
        q = q.where(IngestionQueryLog.worker_no == (worker_no or "").strip().upper())
    if query_type:
        q = q.where(IngestionQueryLog.query_type == query_type)
    rows = db.execute(q).scalars().all()
    return [
        {
            "id": r.id,
            "query_type": r.query_type,
            "worker_no": r.worker_no,
            "worker_id": r.worker_id,
            "employee_name": r.employee_name,
            "start_date": str(r.start_date) if r.start_date else None,
            "end_date": str(r.end_date) if r.end_date else None,
            "day_count": r.day_count,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


def batch_worker_to_compare_payload(
    batch_payload: dict[str, Any],
    worker: dict[str, Any] | str,
) -> dict[str, Any] | None:
    """将批量结果中的单人数据转为 compare/preview 同构结构（供详情页复用）。"""
    if isinstance(worker, str):
        key = worker.strip().upper()
        worker = next(
            (
                w
                for w in batch_payload.get("workers") or []
                if str(w.get("worker_no") or "").strip().upper() == key
            ),
            None,
        )
    if not worker or not isinstance(worker, dict):
        return None
    worker_no = str(worker.get("worker_no") or "").strip().upper()
    if not worker_no:
        return None
    return {
        "pin": worker.get("pin") or worker_no,
        "worker_no": worker_no,
        "worker_id": worker.get("worker_id"),
        "employee_name": worker.get("employee_name") or "",
        "start_date": batch_payload.get("start_date"),
        "end_date": batch_payload.get("end_date"),
        "fetch_end_date": batch_payload.get("fetch_end_date"),
        "query_extend_days": batch_payload.get("query_extend_days"),
        "summary": worker.get("summary") or {},
        "days": worker.get("days") or [],
        "dispatch": worker.get("dispatch"),
        "dispatch_available": worker.get("dispatch_available"),
        "dispatch_error": worker.get("dispatch_error"),
        "worker_resolve_source": worker.get("worker_resolve_source"),
        "from_batch_cache": True,
        "batch_id": batch_payload.get("batch_id"),
    }


def get_batch_worker_compare(
    db: Session,
    *,
    batch_log_id: int,
    worker_no: str,
) -> dict[str, Any] | None:
    """从已保存的批量对比记录中提取单人 compare 数据。"""
    row = get_query_log(db, batch_log_id)
    if not row or row.get("query_type") != "batch_compare":
        return None
    payload = row.get("payload") or {}
    data = batch_worker_to_compare_payload(payload, worker_no)
    if data:
        data["cached_from_batch_log_id"] = batch_log_id
        data["from_cache"] = True
    return data


def persist_batch_worker_compares(db: Session, batch_payload: dict[str, Any]) -> list[int]:
    """批量对比后，按工号各存一条 compare 记录，便于单人详情直读库。"""
    settings = get_settings()
    if not settings.query_log_persist_enabled:
        return []

    ids: list[int] = []
    for w in batch_payload.get("workers") or []:
        if w.get("status") == "failed" and not (w.get("days") or []):
            continue
        compare_payload = batch_worker_to_compare_payload(batch_payload, w)
        if not compare_payload or not compare_payload.get("days"):
            continue
        log_id = persist_ingestion_query(
            db,
            query_type="compare",
            payload=compare_payload,
            pin=compare_payload.get("pin"),
            worker_no=compare_payload.get("worker_no"),
            worker_id=compare_payload.get("worker_id"),
        )
        if log_id is not None:
            ids.append(log_id)
    return ids


def get_query_log(db: Session, log_id: int) -> dict[str, Any] | None:
    row = db.get(IngestionQueryLog, log_id)
    if not row:
        return None
    return {
        "id": row.id,
        "query_type": row.query_type,
        "worker_no": row.worker_no,
        "worker_id": row.worker_id,
        "employee_name": row.employee_name,
        "start_date": str(row.start_date) if row.start_date else None,
        "end_date": str(row.end_date) if row.end_date else None,
        "fetch_end_date": str(row.fetch_end_date) if row.fetch_end_date else None,
        "day_count": row.day_count,
        "summary": row.summary,
        "payload": row.payload,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
