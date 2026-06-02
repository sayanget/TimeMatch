from datetime import date

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.identity import VendorMaster
from app.models.recon import ReconAttendanceMaster, ReconDisputeDetail


def build_compare_result(db: Session, *, recon_id: str | None = None, user_uid: str | None = None, work_date: date | None = None) -> dict:
    if recon_id:
        record = db.get(ReconAttendanceMaster, recon_id)
    elif user_uid and work_date:
        record = db.scalars(
            select(ReconAttendanceMaster).where(
                ReconAttendanceMaster.user_uid == user_uid,
                ReconAttendanceMaster.work_date_local == work_date,
            )
        ).first()
    else:
        raise HTTPException(status_code=400, detail="provide recon_id or (user_uid + work_date)")

    if not record:
        raise HTTPException(status_code=404, detail="record not found")

    vendor = db.get(VendorMaster, record.vendor_id)
    dispute = (
        db.query(ReconDisputeDetail)
        .filter(ReconDisputeDetail.recon_id == record.recon_id)
        .order_by(ReconDisputeDetail.id.desc())
        .first()
    )

    matrix = dict(record.comparison_snapshot or {})
    if dispute and "vendor_claim" not in matrix:
        matrix["vendor_claim"] = {
            "claim_hours": float(dispute.claim_hours) if dispute.claim_hours else None,
            "reason": dispute.claim_reason,
        }

    return {
        "recon_id": record.recon_id,
        "employee_name": record.employee_name,
        "vendor_name": vendor.vendor_name if vendor else record.vendor_id,
        "comparison_matrix": matrix,
        "engine_conclusion": record.engine_conclusion,
        "action_required": record.action_required,
        "dispute_status": record.dispute_status,
        "final_settle_hours": float(record.final_settle_hours) if record.final_settle_hours else None,
        "portal_locked": record.portal_locked,
    }
