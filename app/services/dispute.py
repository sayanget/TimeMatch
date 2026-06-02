from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.enums import ActionRequired, AuditAction, DisputeStatus, EngineConclusion, OperatorRole
from app.models.recon import ReconAttendanceMaster, ReconDisputeDetail
from app.services.audit import append_audit
from app.services.reconciliation_engine import evaluate_record


def submit_dispute(
    db: Session,
    *,
    recon_id: str,
    vendor_id: str,
    claim_hours: Decimal | None,
    claim_reason: str,
    vendor_operator_id: str,
    idempotency_key: str,
    claim_in_time=None,
    claim_out_time=None,
    operator_ip: str | None = None,
) -> ReconAttendanceMaster:
    existing = (
        db.query(ReconDisputeDetail)
        .filter(ReconDisputeDetail.idempotency_key == idempotency_key)
        .first()
    )
    if existing:
        record = db.get(ReconAttendanceMaster, recon_id)
        if not record:
            raise HTTPException(status_code=404, detail="recon_id not found")
        return record

    record = db.get(ReconAttendanceMaster, recon_id)
    if not record:
        raise HTTPException(status_code=404, detail="recon_id not found")
    if record.vendor_id != vendor_id:
        raise HTTPException(status_code=403, detail="vendor mismatch")
    if record.portal_locked:
        raise HTTPException(status_code=409, detail="record already locked")

    before = _record_snapshot(record)
    db.add(
        ReconDisputeDetail(
            recon_id=recon_id,
            claim_hours=claim_hours,
            claim_reason=claim_reason,
            claim_in_time=claim_in_time,
            claim_out_time=claim_out_time,
            vendor_operator_id=vendor_operator_id,
            idempotency_key=idempotency_key,
        )
    )

    record.dispute_status = DisputeStatus.DISPUTED.value
    if record.engine_conclusion in (
        EngineConclusion.MISSING_OUT_PUNCH.value,
        EngineConclusion.MISSING_IN_PUNCH.value,
    ):
        record.dispute_status = DisputeStatus.SUPERVISOR_PENDING.value

    snapshot = dict(record.comparison_snapshot or {})
    snapshot["vendor_claim"] = {
        "claim_hours": float(claim_hours) if claim_hours else None,
        "reason": claim_reason,
    }
    record.comparison_snapshot = snapshot

    append_audit(
        db,
        recon_id=recon_id,
        operator_role=OperatorRole.VENDOR,
        operator_id=vendor_operator_id,
        action_type=AuditAction.SUBMIT_DISPUTE.value,
        before_value=before,
        after_value=_record_snapshot(record),
        operator_ip=operator_ip,
        idempotency_key=idempotency_key,
    )
    db.commit()
    db.refresh(record)
    return record


def _record_snapshot(record: ReconAttendanceMaster) -> dict:
    return {
        "dispute_status": record.dispute_status,
        "engine_conclusion": record.engine_conclusion,
        "final_settle_hours": str(record.final_settle_hours) if record.final_settle_hours else None,
    }
