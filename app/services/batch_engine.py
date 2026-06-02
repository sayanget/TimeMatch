from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.enums import AuditAction, OperatorRole
from app.models.recon import ReconAttendanceMaster
from app.services.audit import append_audit
from app.services.reconciliation_engine import evaluate_record


def run_batch_engine(db: Session, work_date: date) -> int:
    records = db.scalars(
        select(ReconAttendanceMaster).where(ReconAttendanceMaster.work_date_local == work_date)
    ).all()
    count = 0
    for record in records:
        if record.portal_locked:
            continue
        before = record.engine_conclusion
        conclusion, action, snapshot = evaluate_record(record)
        record.engine_conclusion = conclusion
        record.action_required = action
        record.comparison_snapshot = snapshot
        append_audit(
            db,
            recon_id=record.recon_id,
            operator_role=OperatorRole.SYSTEM,
            operator_id="batch_engine",
            action_type=AuditAction.ENGINE_RUN.value,
            before_value={"engine_conclusion": before},
            after_value={"engine_conclusion": conclusion, "action_required": action},
        )
        count += 1
    db.commit()
    return count
