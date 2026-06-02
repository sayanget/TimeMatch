from datetime import datetime
from decimal import Decimal

from app.core.enums import ActionRequired, AttendanceStatus, EngineConclusion, PortalPlanStatus
from app.models.recon import ReconAttendanceMaster

HOURS_MISMATCH_THRESHOLD = Decimal("0.25")
MEAL_BREAK_HOURS_THRESHOLD = Decimal("5.00")


def _hours_between(start: datetime | None, end: datetime | None) -> Decimal | None:
    if not start or not end:
        return None
    delta = end - start
    return Decimal(str(round(delta.total_seconds() / 3600, 2)))


def evaluate_record(record: ReconAttendanceMaster) -> tuple[str, str, dict]:
    has_plan = record.portal_shift_start is not None
    has_in = record.clock_in_actual is not None
    has_out = record.clock_out_actual is not None

    portal_status = PortalPlanStatus.HAS_PLAN if has_plan else PortalPlanStatus.NO_PLAN
    if has_in and has_out:
        att_status = AttendanceStatus.COMPLETE
    elif has_in and not has_out:
        att_status = AttendanceStatus.MISSING_OUT
    elif not has_in and has_out:
        att_status = AttendanceStatus.MISSING_IN
    elif not has_in and not has_out:
        att_status = AttendanceStatus.NO_PUNCH
    else:
        att_status = AttendanceStatus.MISSING_PUNCH

    actual_hours = _hours_between(record.clock_in_actual, record.clock_out_actual)
    plan_hours = record.portal_plan_hours

    conclusion = EngineConclusion.OK
    action = ActionRequired.NONE

    if has_plan and has_in and not has_out:
        conclusion = EngineConclusion.MISSING_OUT_PUNCH
        action = ActionRequired.NEED_SUPERVISOR_CONFIRM
    elif not has_plan and has_in:
        conclusion = EngineConclusion.UNPLANNED_SHIFT
        action = ActionRequired.NEED_HR_SCHEDULE
    elif has_plan and not has_in:
        conclusion = EngineConclusion.MISSING_IN_PUNCH
        action = ActionRequired.NEED_SUPERVISOR_CONFIRM
    elif has_plan and actual_hours and plan_hours:
        if abs(actual_hours - plan_hours) > HOURS_MISMATCH_THRESHOLD:
            conclusion = EngineConclusion.HOURS_MISMATCH
            action = ActionRequired.NEED_VENDOR_REVIEW

    settle_hours = actual_hours or plan_hours
    if settle_hours and settle_hours > MEAL_BREAK_HOURS_THRESHOLD and not record.has_meal_punch:
        if conclusion == EngineConclusion.OK:
            conclusion = EngineConclusion.MEAL_BREAK_RISK
            action = ActionRequired.NEED_MEAL_BREAK_ATTESTATION

    snapshot = {
        "portal_system": {
            "status": portal_status.value,
            "plan_hours": float(plan_hours) if plan_hours else None,
            "shift_display": _shift_display(record.portal_shift_start, record.portal_shift_end),
        },
        "attendance_system": {
            "status": att_status.value,
            "first_punch": _fmt(record.clock_in_actual),
            "last_punch": _fmt(record.clock_out_actual),
            "raw_stream_count": record.raw_punch_count,
        },
        "engine": {
            "actual_hours": float(actual_hours) if actual_hours else None,
            "has_meal_punch": record.has_meal_punch,
        },
    }
    return conclusion.value, action.value, snapshot


def _fmt(dt: datetime | None) -> str | None:
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else None


def _shift_display(start: datetime | None, end: datetime | None) -> str | None:
    if not start or not end:
        return None
    return f"{start.strftime('%H:%M')} - {end.strftime('%H:%M')}"
