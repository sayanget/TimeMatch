from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.attendance import get_attendance_adapter
from app.adapters.portal import get_portal_adapter
from app.config import get_settings
from app.core.enums import AuditAction, DisputeStatus, OperatorRole
from app.core.timezone_utils import local_date
from app.models.identity import UserIdentityMap, VendorMaster, VendorUserBinding
from app.models.recon import ReconAttendanceMaster
from app.services.audit import append_audit
from app.services.identity import resolve_user_uid
from app.services.reconciliation_engine import evaluate_record


def _new_recon_id(work_date: date, user_uid: str) -> str:
    suffix = "".join(c for c in user_uid if c.isalnum())[:16]
    return f"REC{work_date.strftime('%Y%m%d')}_{suffix}"


def seed_demo_identity(db: Session) -> None:
    if not db.get(VendorMaster, "VENDOR-XYZ"):
        db.add(VendorMaster(vendor_id="VENDOR-XYZ", vendor_name="XYZ劳务公司"))

    mappings = [
        ("UID-001", "PORTAL", "PORTAL-001", "张三"),
        ("UID-001", "ATTENDANCE", "ATT-001", "张三"),
        ("UID-001", "FEISHU", "ou_vendor_001", "张三"),
        ("UID-002", "PORTAL", "PORTAL-002", "李四"),
        ("UID-002", "ATTENDANCE", "ATT-002", "李四"),
        ("UID-003", "ATTENDANCE", "ATT-003", "王五"),
        # OTWS 联调示例（worker_id / worker_no）
        ("UID-WE013207", "PORTAL", "1996629657037832192", "（CNO.H DJ）MINHHOANG"),
        ("UID-WE013207", "ATTENDANCE", "WE013207", "（CNO.H DJ）MINHHOANG"),
        ("UID-WE013191", "PORTAL", "1996629656849088512", "（CNO.H DJ）CARLOS RAMOS"),
        ("UID-WE013191", "ATTENDANCE", "WE013191", "（CNO.H DJ）CARLOS RAMOS"),
        ("UID-WE026778", "PORTAL", "2055806822131388417", "WE026778"),
        ("UID-WE026778", "ATTENDANCE", "WE026778", "WE026778"),
    ]
    for uid, src, ext, name in mappings:
        exists = db.execute(
            select(UserIdentityMap.id).where(
                UserIdentityMap.source_system == src,
                UserIdentityMap.external_id == ext,
            )
        ).scalar_one_or_none()
        if exists:
            continue
        db.add(
            UserIdentityMap(
                user_uid=uid,
                source_system=src,
                external_id=ext,
                employee_name=name,
            )
        )

    for uid in ("UID-001", "UID-002"):
        bound = db.execute(
            select(VendorUserBinding.id).where(
                VendorUserBinding.user_uid == uid,
                VendorUserBinding.vendor_id == "VENDOR-XYZ",
            )
        ).scalar_one_or_none()
        if bound:
            continue
        db.add(
            VendorUserBinding(
                user_uid=uid,
                vendor_id="VENDOR-XYZ",
                supervisor_feishu_id="ou_supervisor_001",
            )
        )
    db.flush()


def ingest_day(db: Session, work_date: date | None = None) -> list[str]:
    settings = get_settings()
    work_date = work_date or local_date()
    seed_demo_identity(db)

    portal = get_portal_adapter()
    attendance = get_attendance_adapter()
    created_ids: list[str] = []

    portal_worker_ids = list(
        db.scalars(
            select(UserIdentityMap.external_id).where(UserIdentityMap.source_system == "PORTAL")
        ).all()
    )
    attendance_pins = list(
        db.scalars(
            select(UserIdentityMap.external_id).where(UserIdentityMap.source_system == "ATTENDANCE")
        ).all()
    )
    punch_by_att_id = {
        p.attendance_person_id: p
        for p in attendance.fetch_punches(work_date, pins=attendance_pins or None)
    }
    processed_uids: set[str] = set()

    for shift in portal.fetch_shifts(work_date, worker_id_list=portal_worker_ids or None):
        user_uid = resolve_user_uid(db, "PORTAL", shift.portal_person_id)
        if not user_uid:
            user_uid = f"UNMATCHED-{shift.portal_person_id}"
        recon_id = _new_recon_id(work_date, user_uid)
        att_id_row = db.scalars(
            select(UserIdentityMap.external_id).where(
                UserIdentityMap.user_uid == user_uid,
                UserIdentityMap.source_system == "ATTENDANCE",
            )
        ).first()
        punch = punch_by_att_id.get(att_id_row) if att_id_row else None

        record = db.get(ReconAttendanceMaster, recon_id)
        if not record:
            record = ReconAttendanceMaster(
                recon_id=recon_id,
                user_uid=user_uid,
                vendor_id=shift.vendor_id,
                employee_name=shift.employee_name,
                work_date_local=work_date,
                timezone=settings.app_timezone,
            )
            db.add(record)

        record.portal_shift_start = shift.shift_start
        record.portal_shift_end = shift.shift_end
        record.portal_plan_hours = shift.plan_hours
        if punch:
            record.clock_in_actual = punch.first_punch
            record.clock_out_actual = punch.last_punch
            record.raw_punch_count = len(punch.raw_punches)
            record.has_meal_punch = punch.has_meal_punch

        conclusion, action, snapshot = evaluate_record(record)
        record.engine_conclusion = conclusion
        record.action_required = action
        record.comparison_snapshot = snapshot
        if record.dispute_status == DisputeStatus.NONE.value:
            record.final_settle_hours = record.portal_plan_hours

        append_audit(
            db,
            recon_id=recon_id,
            operator_role=OperatorRole.SYSTEM,
            operator_id="ingestion",
            action_type=AuditAction.INGEST.value,
            after_value=snapshot,
        )
        created_ids.append(recon_id)
        processed_uids.add(user_uid)

    from app.services.identity import get_vendor_for_user

    for att_id, punch in punch_by_att_id.items():
        user_uid = resolve_user_uid(db, "ATTENDANCE", att_id)
        if not user_uid or user_uid in processed_uids:
            continue
        vendor_id = get_vendor_for_user(db, user_uid) or "UNKNOWN"
        recon_id = _new_recon_id(work_date, user_uid)
        record = ReconAttendanceMaster(
            recon_id=recon_id,
            user_uid=user_uid,
            vendor_id=vendor_id,
            employee_name=punch.employee_name,
            work_date_local=work_date,
            timezone=settings.app_timezone,
            clock_in_actual=punch.first_punch,
            clock_out_actual=punch.last_punch,
            raw_punch_count=len(punch.raw_punches),
            has_meal_punch=punch.has_meal_punch,
        )
        conclusion, action, snapshot = evaluate_record(record)
        record.engine_conclusion = conclusion
        record.action_required = action
        record.comparison_snapshot = snapshot
        db.add(record)
        created_ids.append(recon_id)

    db.commit()
    return created_ids
