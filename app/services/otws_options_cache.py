"""OTWS 下拉选项 SQLite 缓存。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.otws_cache import OtwsOptionsCache


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def cache_get(db: Session, cache_key: str) -> list[dict[str, Any]] | None:
    settings = get_settings()
    if db and not settings.otws_dispatch_options_cache_enabled:
        return None
    row = db.get(OtwsOptionsCache, cache_key)
    if not row:
        return None
    expires = row.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if _utcnow() >= expires:
        db.delete(row)
        db.commit()
        return None
    try:
        data = json.loads(row.payload_json)
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(data, list):
        return None
    parsed = [item for item in data if isinstance(item, dict)]
    # 空列表不视为有效缓存（避免错误缓存导致下拉永久为空）
    if not parsed:
        db.delete(row)
        db.commit()
        return None
    return parsed


def cache_set(
    db: Session,
    cache_key: str,
    options: list[dict[str, Any]],
    *,
    ttl_seconds: int | None = None,
) -> None:
    settings = get_settings()
    if not settings.otws_dispatch_options_cache_enabled:
        return
    ttl = ttl_seconds if ttl_seconds is not None else settings.otws_dispatch_options_cache_ttl_seconds
    ttl = max(60, int(ttl))
    now = _utcnow()
    payload = json.dumps(options, ensure_ascii=False)
    row = db.get(OtwsOptionsCache, cache_key)
    if row:
        row.payload_json = payload
        row.fetched_at = now
        row.expires_at = now + timedelta(seconds=ttl)
    else:
        db.add(
            OtwsOptionsCache(
                cache_key=cache_key,
                payload_json=payload,
                fetched_at=now,
                expires_at=now + timedelta(seconds=ttl),
            )
        )
    db.commit()
