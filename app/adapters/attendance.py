from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from loguru import logger

from app.config import get_settings
from app.core.timezone_utils import app_tz


@dataclass
class AttendancePunchRecord:
    attendance_person_id: str
    employee_name: str
    work_date: date
    first_punch: datetime | None
    last_punch: datetime | None
    raw_punches: list[datetime] = field(default_factory=list)
    has_meal_punch: bool = False
    # 当日仅 3 次打卡时，用次日首卡推断为下班卡（展示在全部打卡中）
    borrowed_out_punch: datetime | None = None


def apply_next_day_out_punch_borrow(by_date: dict[date, AttendancePunchRecord]) -> None:
    """
    日历日仅 3 次打卡时，将下一日历日第一次打卡作为当日下班卡，
    追加到 raw_punches 并更新 last_punch（用于核对页「考勤机全部打卡」与末卡）。
    """
    for d in sorted(by_date.keys()):
        rec = by_date[d]
        if len(rec.raw_punches) != 3 or rec.borrowed_out_punch is not None:
            continue
        next_rec = by_date.get(d + timedelta(days=1))
        if not next_rec or not next_rec.raw_punches:
            continue
        out_dt = next_rec.raw_punches[0]
        last_actual = rec.raw_punches[-1]
        if out_dt <= last_actual:
            continue
        if any(p == out_dt for p in rec.raw_punches):
            continue
        new_punches = [*rec.raw_punches, out_dt]
        by_date[d] = replace(
            rec,
            last_punch=out_dt,
            raw_punches=new_punches,
            borrowed_out_punch=out_dt,
        )


class MockAttendanceAdapter:
    def fetch_punches(self, work_date: date, pins: list[str] | None = None) -> list[AttendancePunchRecord]:
        tz = app_tz()
        in_time = datetime.combine(work_date, time(8, 2, 11), tzinfo=tz)
        out_time = datetime.combine(work_date, time(17, 1), tzinfo=tz)
        meal = datetime.combine(work_date, time(12, 5), tzinfo=tz)

        demo = [
            ("ATT-001", "张三", [in_time], False),
            ("ATT-002", "李四", [in_time, meal, out_time], True),
            ("ATT-003", "王五", [in_time, out_time], False),
        ]
        if pins:
            allowed = {p.upper() for p in pins}
            demo = [(pid, name, punches, meal_ok) for pid, name, punches, meal_ok in demo if pid.upper() in allowed]

        result: list[AttendancePunchRecord] = []
        for pid, name, punches, meal_ok in demo:
            result.append(
                AttendancePunchRecord(
                    attendance_person_id=pid,
                    employee_name=name,
                    work_date=work_date,
                    first_punch=punches[0],
                    last_punch=punches[-1] if len(punches) > 1 else None,
                    raw_punches=punches,
                    has_meal_punch=meal_ok,
                )
            )
        return result


class ZkecoAttendanceAdapter:
    """Fetches original punch records from oehr-zkeco iclock API."""

    def __init__(self) -> None:
        from app.adapters.zkeco_client import ZkecoClient

        self._client = ZkecoClient()
        self._settings = get_settings()
        self._tz = app_tz()

    def fetch_punches(self, work_date: date, pins: list[str] | None = None) -> list[AttendancePunchRecord]:
        pin_list = [p.strip() for p in (pins or []) if p and p.strip()]
        if not pin_list and self._settings.zkeco_default_pins:
            pin_list = [p.strip() for p in self._settings.zkeco_default_pins.split(",") if p.strip()]

        if not pin_list:
            logger.warning("ZKTeco: no PINs to fetch — set identity map ATTENDANCE ids or ZKECO_DEFAULT_PINS")
            return []

        records: list[AttendancePunchRecord] = []
        for pin in pin_list:
            record = self._fetch_pin_day(pin, work_date)
            if record:
                records.append(record)
        return records

    def fetch_pin_range(
        self,
        pin: str,
        start_date: date,
        end_date: date,
        *,
        fetch_end_date: date | None = None,
    ) -> tuple[list[dict], list[AttendancePunchRecord]]:
        """For preview/debug: return raw rows + aggregated records grouped by local work_date."""
        fetch_end = fetch_end_date or end_date
        rows, events = self._load_events(pin, start_date, fetch_end)
        by_date = self._group_events_by_local_date(pin, events)
        aggregated = [by_date[d] for d in sorted(by_date.keys())]
        return rows, aggregated

    def _fetch_pin_day(self, pin: str, work_date: date) -> AttendancePunchRecord | None:
        from datetime import timedelta

        end = work_date
        if self._settings.zkeco_work_day_cutoff_enabled:
            # 需拉取次日格子（如 5-25 的 02:06 归入 5-24 工作日）
            end = work_date + timedelta(days=1)
        rows, events = self._load_events(pin, work_date, end)
        if not rows:
            logger.info("ZKTeco: pin={} date={} — no punch rows", pin, work_date)
        grouped = self._group_events_by_local_date(pin, events)
        return grouped.get(work_date)

    def _load_events(
        self, pin: str, start_date: date, end_date: date
    ) -> tuple[list[dict], list[tuple[datetime, str | None]]]:
        from datetime import timedelta

        from app.adapters.zkeco_client import extract_rows, pivot_row_to_events, rows_to_punch_events

        end_exclusive = end_date + timedelta(days=1)
        source = self._settings.zkeco_data_source.lower()
        if source == "original_records":
            row, _payload = self._client.fetch_pivot_row_for_pin(
                pin=pin, start_date=start_date, end_date=end_date
            )
            if not row:
                logger.warning("ZKTeco: PIN {} not in original_records (check ZKECO_DEPT_IDS / q)", pin)
                return [], []
            events = pivot_row_to_events(row, pin=pin, year=start_date.year, tz=self._tz)
            return [row], events

        # default: transactions stream — filter PIN client-side (server q= is unreliable on POST)
        all_rows: list[dict] = []
        events = []
        max_pages = max(1, self._settings.zkeco_max_pages)
        for page in range(1, max_pages + 1):
            payload = self._client.fetch_transactions(
                pin=pin, start_date=start_date, end_date=end_exclusive, page=page, rows=200
            )
            batch = extract_rows(payload)
            if not batch:
                break
            for row in batch:
                if str(row.get("PIN", "")).strip().upper() == pin.strip().upper():
                    all_rows.append(row)
            events.extend(rows_to_punch_events(batch, pin=pin, tz=self._tz))
            total = int(payload.get("total") or 0)
            if page >= total:
                break
        return all_rows, events

    def _group_events_by_local_date(
        self, pin: str, events: list[tuple[datetime, str | None]]
    ) -> dict[date, AttendancePunchRecord]:
        from app.core.workday import assign_work_date

        by_date: dict[date, list[tuple[datetime, str | None]]] = {}
        for dt, name in events:
            d = assign_work_date(
                dt,
                self._tz,
                cutoff_hour=self._settings.zkeco_work_day_cutoff_hour,
                enabled=self._settings.zkeco_work_day_cutoff_enabled,
            )
            by_date.setdefault(d, []).append((dt, name))

        meal_start = time(11, 0)
        meal_end = time(14, 0)
        out: dict[date, AttendancePunchRecord] = {}
        for d, day_events in by_date.items():
            day_events.sort(key=lambda x: x[0])
            punches = [e[0] for e in day_events]
            name = next((n for _, n in day_events if n), pin)
            has_meal = any(meal_start <= p.astimezone(self._tz).time() <= meal_end for p in punches)
            out[d] = AttendancePunchRecord(
                attendance_person_id=pin,
                employee_name=name,
                work_date=d,
                first_punch=punches[0],
                last_punch=punches[-1] if len(punches) > 1 else None,
                raw_punches=punches,
                has_meal_punch=has_meal,
            )
        return out


def _record_from_punches(
    pin: str,
    display_date: date,
    punches: list[datetime],
    *,
    employee_name: str,
    tz: ZoneInfo,
) -> AttendancePunchRecord:
    punches = sorted(punches)
    meal_start = time(11, 0)
    meal_end = time(14, 0)
    has_meal = any(meal_start <= p.astimezone(tz).time() <= meal_end for p in punches)
    return AttendancePunchRecord(
        attendance_person_id=pin,
        employee_name=employee_name,
        work_date=display_date,
        first_punch=punches[0],
        last_punch=punches[-1] if len(punches) > 1 else None,
        raw_punches=punches,
        has_meal_punch=has_meal,
    )


def build_zkeco_by_display_date(
    pin: str,
    work_date_records: list[AttendancePunchRecord],
    raw_rows: list[dict],
    *,
    query_start: date,
    query_display_end: date,
    query_fetch_end: date,
    tz: ZoneInfo | None = None,
) -> dict[date, AttendancePunchRecord]:
    """
    核对页按考勤机表格「日历列」(5-23) 展示打卡，避免凌晨卡被 cutoff 归到前一日后
    在仅查当日时被过滤掉（如 WE008912 查 5-23）。
    """
    from app.adapters.zkeco_client import (
        _pivot_column_date,
        find_pivot_row,
        pivot_row_to_parsed_cells,
    )
    from app.core.query_range import QueryRange, dates_for_display

    tz = tz or app_tz()
    settings = get_settings()
    query = QueryRange(
        start=query_start,
        display_end=query_display_end,
        fetch_end=query_fetch_end,
    )

    by_work = {r.work_date: r for r in work_date_records}
    default_name = next((r.employee_name for r in work_date_records if r.employee_name), pin)

    out: dict[date, AttendancePunchRecord] = {}
    row = find_pivot_row(raw_rows, pin) if raw_rows else None
    if row:
        name = str(row.get("EName") or row.get("ename") or default_name)
        cells = pivot_row_to_parsed_cells(
            row,
            pin=pin,
            start_date=query_start,
            end_date=query_fetch_end,
            tz=tz,
            cutoff_hour=settings.zkeco_work_day_cutoff_hour,
            cutoff_enabled=settings.zkeco_work_day_cutoff_enabled,
        )
        for cell in cells:
            cal = _pivot_column_date(cell["day_key"], query_start, query_fetch_end)
            # 含 fetch_end 日历日，供「当日 3 次卡 → 借次日首卡作下班」使用
            if cal is None or not (query_start <= cal <= query_fetch_end):
                continue
            punch_dts: list[datetime] = []
            for p in cell.get("punches") or []:
                if not isinstance(p, dict) or not p.get("clock"):
                    continue
                try:
                    punch_dts.append(datetime.fromisoformat(str(p["clock"])))
                except ValueError:
                    continue
            if punch_dts:
                out[cal] = _record_from_punches(
                    pin, cal, punch_dts, employee_name=name, tz=tz
                )

    for d in dates_for_display(query):
        if d in out:
            continue
        if d in by_work:
            out[d] = by_work[d]

    # 延伸拉数日（不展示为独立卡片，仅用于前一日借次日下班卡）
    d = query_display_end + timedelta(days=1)
    while d <= query_fetch_end:
        if d not in out and d in by_work:
            out[d] = by_work[d]
        d += timedelta(days=1)

    return out


def get_attendance_adapter():
    settings = get_settings()
    if settings.attendance_provider.lower() == "zkeco":
        return ZkecoAttendanceAdapter()
    return MockAttendanceAdapter()


# Backward-compatible alias
AttendanceAdapter = MockAttendanceAdapter
