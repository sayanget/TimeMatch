"""工号 ↔ 门户 worker_id 身份映射（本地缓存）。"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services.worker_resolve import resolve_portal_worker_id

router = APIRouter(prefix="/api/v1/identity", tags=["identity"])


@router.get("/portal-worker-id")
def lookup_portal_worker_id(
    worker_no: str = Query(..., description="工号，如 WE026778"),
    start_date: date | None = Query(None, description="API 回退时的区间起点"),
    end_date: date | None = Query(None, description="API 回退时的区间终点"),
    refresh: bool = Query(False, description="true 时跳过内存缓存，仍会用 DB"),
    db: Session = Depends(get_db),
):
    """
    解析并缓存 worker_id。
    优先内存 → SQLite 身份表 → OTWS（仅未命中）。
    """
    from app.services import identity as identity_svc
    from app.services.worker_resolve import _memory_get, remember_worker_id

    no = worker_no.strip().upper()
    if refresh:
        from app.services.worker_resolve import _MEMORY

        _MEMORY.pop(no, None)

    if not refresh:
        cached = _memory_get(no)
        if cached:
            return {
                "code": 200,
                "message": "success",
                "data": {"worker_no": no, "worker_id": cached, "source": "memory"},
            }
        from_db = identity_svc.lookup_portal_worker_id_by_worker_no(db, no)
        if from_db:
            remember_worker_id(no, from_db, db=db)
            return {
                "code": 200,
                "message": "success",
                "data": {"worker_no": no, "worker_id": from_db, "source": "db"},
            }

    end = end_date or date.today()
    start = start_date or end
    result = resolve_portal_worker_id(no, start_date=start, end_date=end, db=db)
    if not result.worker_id:
        raise HTTPException(
            status_code=404,
            detail=f"worker_no {no} not resolved (tried memory, db, OTWS)",
        )
    return {
        "code": 200,
        "message": "success",
        "data": {
            "worker_no": no,
            "worker_id": result.worker_id,
            "source": result.source,
        },
    }
