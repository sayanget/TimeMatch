"""
工号 → 门户 worker_id 统一解析（避免重复翻页 OTWS）。

优先级（命中即返回）：
  1. 进程内 TTL 缓存
  2. 本地 user_identity_map（ATTENDANCE 工号 ↔ PORTAL worker_id）
  3. OTWS API（派遣工号筛选 → 考勤分页 → 回溯），成功后写回 2 和 1

对比/门户/同步应只经 resolve_portal_worker_id()，不要直接调 OtwsClient.resolve_worker_id。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date

from loguru import logger
from sqlalchemy.orm import Session

from app.config import get_settings
from app.services import identity as identity_svc


@dataclass(frozen=True)
class WorkerResolveResult:
    worker_id: str | None
    source: str  # memory | db | api | miss
    worker_no: str


_MEMORY: dict[str, tuple[str, float]] = {}  # worker_no -> (worker_id, expires_at)


def _memory_get(worker_no: str) -> str | None:
    key = worker_no.strip().upper()
    entry = _MEMORY.get(key)
    if not entry:
        return None
    wid, expires = entry
    if time.monotonic() > expires:
        _MEMORY.pop(key, None)
        return None
    return wid


def _memory_set(worker_no: str, worker_id: str) -> None:
    ttl = max(60, get_settings().otws_identity_memory_ttl_seconds)
    key = worker_no.strip().upper()
    _MEMORY[key] = (str(worker_id).strip(), time.monotonic() + ttl)


def resolve_portal_worker_id(
    worker_no: str,
    *,
    start_date: date,
    end_date: date,
    db: Session | None = None,
    employee_name: str | None = None,
) -> WorkerResolveResult:
    """解析门户 worker_id；db 可选，提供则读写身份映射表。"""
    no = (worker_no or "").strip().upper()
    if not no:
        return WorkerResolveResult(None, "miss", "")

    cached = _memory_get(no)
    if cached:
        return WorkerResolveResult(cached, "memory", no)

    if db is not None:
        from_db = identity_svc.lookup_portal_worker_id_by_worker_no(db, no)
        if from_db:
            _memory_set(no, from_db)
            logger.debug("worker_id {} from identity db (worker_no={})", from_db, no)
            return WorkerResolveResult(from_db, "db", no)

    settings = get_settings()
    if settings.portal_provider.lower() != "otws" or not settings.otws_bearer_token:
        return WorkerResolveResult(None, "miss", no)

    from app.adapters.otws_client import OtwsClient, OtwsClientError

    try:
        wid = OtwsClient().resolve_worker_id(
            no, start_date=start_date, end_date=end_date
        )
    except OtwsClientError as exc:
        logger.warning("OTWS resolve failed for {}: {}", no, exc)
        return WorkerResolveResult(None, "miss", no)

    if not wid:
        return WorkerResolveResult(None, "miss", no)

    _memory_set(no, wid)
    if db is not None:
        identity_svc.upsert_worker_portal_link(
            db, worker_no=no, portal_worker_id=wid, employee_name=employee_name
        )
        db.commit()
    logger.info("worker_id {} resolved via API for worker_no={}", wid, no)
    return WorkerResolveResult(wid, "api", no)


def remember_worker_id(
    worker_no: str,
    worker_id: str,
    *,
    db: Session | None = None,
    employee_name: str | None = None,
) -> None:
    """门户/对比已拿到 worker_id 时写缓存（如 shift 列表命中）。"""
    no = (worker_no or "").strip().upper()
    wid = str(worker_id or "").strip()
    if not no or not wid:
        return
    _memory_set(no, wid)
    if db is not None:
        identity_svc.upsert_worker_portal_link(
            db, worker_no=no, portal_worker_id=wid, employee_name=employee_name
        )
        db.commit()
