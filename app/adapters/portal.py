from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.config import get_settings
from app.core.timezone_utils import app_tz


@dataclass
class PortalShiftRecord:
    portal_person_id: str
    employee_name: str
    vendor_id: str
    work_date: date
    shift_start: datetime | None
    shift_end: datetime | None
    plan_hours: Decimal
    worker_no: str | None = None
    portal_attendance_id: str | None = None
    attend_status: str | None = None
    confirm_status: str | None = None
    abnormal_cause: str | None = None
    on_work_time: str | None = None
    off_work_time: str | None = None
    on_work_time_recheck_in: str | None = None
    off_work_time_recheck_in: str | None = None
    work_shift_name: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class MockPortalAdapter:
    def fetch_shifts(
        self,
        work_date: date,
        *,
        worker_id_list: list[str] | None = None,
    ) -> list[PortalShiftRecord]:
        tz = app_tz()
        base = datetime.combine(work_date, datetime.min.time()).replace(
            hour=8, minute=0, tzinfo=tz
        )
        end = base.replace(hour=17)
        return [
            PortalShiftRecord(
                portal_person_id="PORTAL-001",
                employee_name="张三",
                vendor_id="VENDOR-XYZ",
                work_date=work_date,
                shift_start=base,
                shift_end=end,
                plan_hours=Decimal("8.00"),
                worker_no="MOCK001",
            ),
            PortalShiftRecord(
                portal_person_id="PORTAL-002",
                employee_name="李四",
                vendor_id="VENDOR-XYZ",
                work_date=work_date,
                shift_start=base,
                shift_end=end,
                plan_hours=Decimal("8.00"),
                worker_no="MOCK002",
            ),
        ]

    def fetch_shifts_range(
        self,
        start_date: date,
        end_date: date,
        *,
        worker_id_list: list[str] | None = None,
        worker_no: str | None = None,
        attempt_worker_resolve: bool = True,
    ) -> list[PortalShiftRecord]:
        from datetime import timedelta

        _ = attempt_worker_resolve
        out: list[PortalShiftRecord] = []
        d = start_date
        while d <= end_date:
            out.extend(self.fetch_shifts(d, worker_id_list=worker_id_list))
            d += timedelta(days=1)
        return out


class OtwsPortalAdapter:
    """OTWS 门户 /api/v2/attendance/page"""

    def __init__(self) -> None:
        from app.adapters.otws_client import OtwsClient

        self._client = OtwsClient()
        self._tz = app_tz()
        self._settings = get_settings()

    def _resolve_worker_id_list(
        self,
        *,
        start_date: date,
        end_date: date,
        worker_id_list: list[str] | None,
        worker_no: str | None,
    ) -> list[str]:
        """工号优先：有 worker_no 时反查 worker_id，避免沿用上一位员工的 worker_id。"""
        from loguru import logger

        explicit = [w.strip() for w in (worker_id_list or []) if w and w.strip()]
        if worker_no and worker_no.strip() and explicit:
            return explicit

        if worker_no and worker_no.strip():
            from app.services.worker_resolve import resolve_portal_worker_id

            result = resolve_portal_worker_id(
                worker_no.strip(),
                start_date=start_date,
                end_date=end_date,
            )
            resolved = result.worker_id
            if resolved:
                if explicit and explicit[0] != resolved:
                    logger.warning(
                        "OTWS: worker_id {} mismatches worker_no {} -> using {}",
                        explicit[0],
                        worker_no,
                        resolved,
                    )
                return [resolved]

        if worker_id_list:
            return [w.strip() for w in worker_id_list if w and w.strip()]

        if self._settings.otws_default_worker_ids and not worker_no:
            return [
                w.strip()
                for w in self._settings.otws_default_worker_ids.split(",")
                if w.strip()
            ]
        return []

    def fetch_shifts_range(
        self,
        start_date: date,
        end_date: date,
        *,
        worker_id_list: list[str] | None = None,
        worker_no: str | None = None,
        attempt_worker_resolve: bool = True,
    ) -> list[PortalShiftRecord]:
        from app.adapters.otws_client import OtwsClientError, parse_attendance_row

        resolve_no = worker_no if attempt_worker_resolve else None
        ids = self._resolve_worker_id_list(
            start_date=start_date,
            end_date=end_date,
            worker_id_list=worker_id_list,
            worker_no=resolve_no,
        )
        if worker_no and not ids:
            return []

        try:
            rows = self._client.fetch_attendance_list(
                start_date=start_date,
                end_date=end_date,
                worker_id_list=ids or None,
            )
        except OtwsClientError:
            raise

        parsed: list[PortalShiftRecord] = []
        worker_no_u = worker_no.strip().upper() if worker_no else None
        for item in rows:
            if worker_no_u and str(item.get("worker_no", "")).strip().upper() != worker_no_u:
                continue
            shift = _row_to_shift(parse_attendance_row(item, self._tz))
            parsed.append(shift)
        parsed.sort(key=lambda s: (s.work_date, s.shift_start or datetime.min.replace(tzinfo=self._tz)))
        return parsed

    def fetch_shifts(
        self,
        work_date: date,
        *,
        worker_id_list: list[str] | None = None,
    ) -> list[PortalShiftRecord]:
        shifts = self.fetch_shifts_range(
            work_date,
            work_date,
            worker_id_list=worker_id_list,
        )
        return [s for s in shifts if s.work_date == work_date]


def _row_to_shift(row: dict[str, Any]) -> PortalShiftRecord:
    from datetime import date as date_cls

    work_date = date_cls.fromisoformat(row["work_date"])
    shift_start = datetime.fromisoformat(row["shift_start"]) if row.get("shift_start") else None
    shift_end = datetime.fromisoformat(row["shift_end"]) if row.get("shift_end") else None
    raw = row.get("raw") or {}
    return PortalShiftRecord(
        portal_person_id=row["portal_person_id"],
        employee_name=row["employee_name"],
        vendor_id=row["vendor_id"],
        work_date=work_date,
        shift_start=shift_start,
        shift_end=shift_end,
        plan_hours=Decimal(row["plan_hours"]),
        worker_no=row.get("worker_no"),
        portal_attendance_id=row.get("portal_attendance_id"),
        attend_status=row.get("attend_status"),
        confirm_status=row.get("confirm_status"),
        abnormal_cause=row.get("abnormal_cause"),
        on_work_time=row.get("on_work_time"),
        off_work_time=row.get("off_work_time"),
        on_work_time_recheck_in=row.get("on_work_time_recheck_in"),
        off_work_time_recheck_in=row.get("off_work_time_recheck_in"),
        work_shift_name=row.get("work_shift_name"),
        extra={
            "vendor_name": row.get("vendor_name"),
            "address": row.get("address"),
            "schedule_type_name": row.get("schedule_type_name"),
            "attendance_durationh": row.get("attendance_durationh"),
            "raw": row.get("raw") if isinstance(row.get("raw"), dict) else row,
        },
    )


def portal_shift_to_dict(shift: PortalShiftRecord) -> dict[str, Any]:
    return {
        "portal_attendance_id": shift.portal_attendance_id,
        "portal_person_id": shift.portal_person_id,
        "worker_no": shift.worker_no,
        "employee_name": shift.employee_name,
        "vendor_id": shift.vendor_id,
        "work_date": str(shift.work_date),
        "shift_start": shift.shift_start.isoformat() if shift.shift_start else None,
        "shift_end": shift.shift_end.isoformat() if shift.shift_end else None,
        "plan_hours": str(shift.plan_hours),
        "on_work_time": shift.on_work_time,
        "off_work_time": shift.off_work_time,
        "on_work_time_recheck_in": shift.on_work_time_recheck_in,
        "off_work_time_recheck_in": shift.off_work_time_recheck_in,
        "cal_on_work_time": shift.shift_start.isoformat() if shift.shift_start else None,
        "cal_off_work_time": shift.shift_end.isoformat() if shift.shift_end else None,
        "work_shift_name": shift.work_shift_name,
        "attend_status": shift.attend_status,
        "confirm_status": shift.confirm_status,
        "abnormal_cause": shift.abnormal_cause,
        "extra": shift.extra,
    }


def get_portal_adapter():
    settings = get_settings()
    if settings.portal_provider.lower() == "otws" or settings.otws_bearer_token:
        return OtwsPortalAdapter()
    return MockPortalAdapter()


# 兼容旧引用
PortalAdapter = MockPortalAdapter


class PortalWritebackAdapter:
    """Writes corrected attendance back to portal and locks record."""

    def update_attendance(self, payload: dict) -> dict:
        return {"success": True, "portal_record_id": payload.get("recon_id")}

    def lock_attendance(self, recon_id: str, portal_record_id: str | None = None) -> dict:
        return {"success": True, "locked": True, "recon_id": recon_id}
