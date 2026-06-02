from datetime import datetime
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.enums import ActionRequired, AuditAction, DisputeStatus, EngineConclusion, OperatorRole
from app.models.recon import ReconAttendanceMaster
from app.services.audit import append_audit
from app.services.reconciliation_engine import MEAL_BREAK_HOURS_THRESHOLD, _hours_between


def supervisor_confirm(
    db: Session,
    *,
    recon_id: str,
    supervisor_feishu_id: str,
    actual_in: datetime,
    actual_out: datetime,
    meal_break_taken: bool,
    meal_break_attestation: bool,
    operator_ip: str | None = None,
    idempotency_key: str | None = None,
) -> ReconAttendanceMaster:
    record = db.get(ReconAttendanceMaster, recon_id)
    if not record:
        raise HTTPException(status_code=404, detail="recon_id not found")
    if record.portal_locked:
        raise HTTPException(status_code=409, detail="record already locked")
    if record.dispute_status not in (
        DisputeStatus.DISPUTED.value,
        DisputeStatus.SUPERVISOR_PENDING.value,
    ):
        raise HTTPException(status_code=400, detail="dispute not in confirmable state")

    hours = _hours_between(actual_in, actual_out) or Decimal("0")
    needs_meal = hours > MEAL_BREAK_HOURS_THRESHOLD and not record.has_meal_punch
    if needs_meal and not meal_break_attestation:
        raise HTTPException(
            status_code=422,
            detail="California meal break attestation required when shift > 5h without meal punch",
        )

    before = {
        "clock_in": str(record.clock_in_actual),
        "clock_out": str(record.clock_out_actual),
        "dispute_status": record.dispute_status,
    }

    record.clock_in_actual = actual_in
    record.clock_out_actual = actual_out
    record.final_settle_hours = hours
    record.dispute_status = DisputeStatus.APPROVED.value
    record.engine_conclusion = EngineConclusion.OK.value
    record.action_required = ActionRequired.NONE.value

    snapshot = dict(record.comparison_snapshot or {})
    snapshot["supervisor_confirm"] = {
        "actual_in": actual_in.isoformat(),
        "actual_out": actual_out.isoformat(),
        "meal_break_taken": meal_break_taken,
        "meal_break_attestation": meal_break_attestation,
    }
    record.comparison_snapshot = snapshot

    append_audit(
        db,
        recon_id=recon_id,
        operator_role=OperatorRole.SUPERVISOR,
        operator_id=supervisor_feishu_id,
        action_type=AuditAction.SUPERVISOR_CONFIRM.value,
        before_value=before,
        after_value={
            "clock_in": actual_in.isoformat(),
            "clock_out": actual_out.isoformat(),
            "final_settle_hours": str(hours),
            "dispute_status": record.dispute_status,
        },
        meal_break_compliant=meal_break_taken or meal_break_attestation,
        operator_ip=operator_ip,
        feishu_open_id=supervisor_feishu_id,
        idempotency_key=idempotency_key,
    )
    db.commit()
    db.refresh(record)
    return record
