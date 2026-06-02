from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.adapters.portal import PortalWritebackAdapter
from app.config import get_settings
from app.core.enums import AuditAction, DisputeStatus, OperatorRole, WritebackQueueStatus
from app.models.recon import ReconAttendanceMaster
from app.models.writeback import PortalWritebackQueue
from app.services.audit import append_audit


def execute_writeback_and_lock(db: Session, recon_id: str, *, operator_id: str = "system") -> ReconAttendanceMaster:
    record = db.get(ReconAttendanceMaster, recon_id)
    if not record:
        raise HTTPException(status_code=404, detail="recon_id not found")
    if record.portal_locked:
        return record
    if record.dispute_status not in (
        DisputeStatus.APPROVED.value,
        DisputeStatus.NONE.value,
    ):
        raise HTTPException(status_code=400, detail="record not approved for writeback")

    payload = {
        "recon_id": recon_id,
        "user_uid": record.user_uid,
        "work_date": str(record.work_date_local),
        "final_settle_hours": float(record.final_settle_hours or 0),
        "engine_conclusion": record.engine_conclusion,
        "reason_code": record.engine_conclusion,
    }

    queue = PortalWritebackQueue(recon_id=recon_id, payload=payload, status=WritebackQueueStatus.PENDING.value)
    db.add(queue)
    db.flush()

    adapter = PortalWritebackAdapter()
    settings = get_settings()
    before = {"dispute_status": record.dispute_status, "portal_locked": record.portal_locked}

    try:
        if settings.portal_writeback_enabled:
            update_result = adapter.update_attendance(payload)
            lock_result = adapter.lock_attendance(recon_id, update_result.get("portal_record_id"))
            if not lock_result.get("success"):
                raise RuntimeError("portal lock failed")
        record.dispute_status = DisputeStatus.WRITTEN_BACK.value
        record.portal_locked = True
        record.dispute_status = DisputeStatus.LOCKED.value
        queue.status = WritebackQueueStatus.SUCCESS.value
        append_audit(
            db,
            recon_id=recon_id,
            operator_role=OperatorRole.SYSTEM,
            operator_id=operator_id,
            action_type=AuditAction.WRITEBACK.value,
            before_value=before,
            after_value={"dispute_status": record.dispute_status, "portal_locked": True},
        )
        append_audit(
            db,
            recon_id=recon_id,
            operator_role=OperatorRole.SYSTEM,
            operator_id=operator_id,
            action_type=AuditAction.LOCK.value,
            after_value={"portal_locked": True},
        )
    except Exception as exc:
        queue.status = WritebackQueueStatus.FAILED.value
        queue.attempt_count += 1
        queue.last_error = str(exc)
        db.commit()
        raise HTTPException(status_code=502, detail=f"writeback failed: {exc}") from exc

    db.commit()
    db.refresh(record)
    return record
