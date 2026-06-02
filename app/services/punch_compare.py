"""门户排班与考勤机打卡按日对比。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.adapters.attendance import AttendancePunchRecord, get_attendance_adapter
from app.adapters.portal import PortalShiftRecord, get_portal_adapter, portal_shift_to_dict
from app.adapters.zkeco_client import pivot_row_to_parsed_cells
from app.config import get_settings
from app.core.query_range import dates_for_display, expand_query_range
from app.core.timezone_utils import app_tz


@dataclass
class DayCompareRow:
    work_date: date
    portal: dict[str, Any] | None = None
    zkeco: dict[str, Any] | None = None
    dispatch: dict[str, Any] | None = None
    diffs: list[str] = field(default_factory=list)
    match_status: str = "ok"  # ok | warn | error | partial
    clock_compare: dict[str, Any] | None = None
    # 核对焦点：门户数据源于考勤同步，重点是有无覆盖与派遣是否匹配
    issue_code: str = "ok"
    action_hint: str | None = None
    action_steps: list[str] = field(default_factory=list)
    view_mode: str = "coverage"  # coverage | ok_detail
    punch_slots: list[dict[str, Any]] | None = None
    expected_punch_count: int = 0
    missing_punch_count: int = 0
    dispatch_save: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "work_date": self.work_date.isoformat(),
            "portal": self.portal,
            "zkeco": self.zkeco,
            "dispatch": self.dispatch,
            "dispatch_save": self.dispatch_save,
            "diffs": self.diffs,
            "match_status": self.match_status,
            "clock_compare": self.clock_compare,
            "issue_code": self.issue_code,
            "action_hint": self.action_hint,
            "action_steps": self.action_steps,
            "view_mode": self.view_mode,
            "punch_slots": self.punch_slots,
            "expected_punch_count": self.expected_punch_count,
            "missing_punch_count": self.missing_punch_count,
        }


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _minutes_diff(a: datetime | None, b: datetime | None) -> int | None:
    if not a or not b:
        return None
    return int(abs((a - b).total_seconds()) // 60)


def _hours_between(start: datetime | None, end: datetime | None) -> Decimal | None:
    if not start or not end:
        return None
    secs = (end - start).total_seconds()
    if secs < 0:
        return None
    return Decimal(str(round(secs / 3600, 2)))


def _zkeco_day_summary(record: AttendancePunchRecord | None) -> dict[str, Any] | None:
    if not record:
        return None
    span = _hours_between(record.first_punch, record.last_punch)
    return {
        "work_date": str(record.work_date),
        "employee_name": record.employee_name,
        "first_punch": record.first_punch.isoformat() if record.first_punch else None,
        "last_punch": record.last_punch.isoformat() if record.last_punch else None,
        "raw_punch_count": len(record.raw_punches),
        "span_hours": str(span) if span is not None else None,
        "has_meal_punch": record.has_meal_punch,
        "raw_punches": [p.isoformat() for p in record.raw_punches],
        "borrowed_out_punch": (
            record.borrowed_out_punch.isoformat() if record.borrowed_out_punch else None
        ),
    }


def _portal_day_summary(shift: PortalShiftRecord | None) -> dict[str, Any] | None:
    if not shift:
        return None
    return portal_shift_to_dict(shift)


def _portal_clock_dt(
    portal: dict[str, Any] | None,
    work_date: date,
    *,
    kind: str,
) -> datetime | None:
    """
    从 OTWS attendance/page 解析首末打卡（补签格仅读门户，不读考勤机）。
    优先级：recheck_in → cal_on/off_work_time(shift_start/end) → on/off_work_time。
    """
    if not portal:
        return None
    tz = app_tz()
    from app.adapters.otws_client import _combine_date_time, _parse_portal_datetime

    extra = portal.get("extra") if isinstance(portal.get("extra"), dict) else {}
    raw = extra.get("raw") if isinstance(extra.get("raw"), dict) else {}

    if kind == "in":
        candidates: list[Any] = [
            portal.get("on_work_time_recheck_in"),
            raw.get("on_work_time_recheck_in"),
            portal.get("cal_on_work_time"),
            portal.get("shift_start"),
            portal.get("on_work_time"),
            raw.get("on_work_time"),
        ]
    else:
        candidates = [
            portal.get("off_work_time_recheck_in"),
            raw.get("off_work_time_recheck_in"),
            portal.get("cal_off_work_time"),
            portal.get("shift_end"),
            portal.get("off_work_time"),
            raw.get("off_work_time"),
        ]

    for val in candidates:
        if val in (None, ""):
            continue
        text = str(val).strip()
        if "T" in text or text.startswith("20"):
            dt = _parse_portal_datetime(text, tz)
            if dt:
                return dt
        dt = _combine_date_time(work_date, text, tz)
        if not dt:
            continue
        if kind == "out" and dt.date() == work_date:
            in_dt = _portal_clock_dt(portal, work_date, kind="in")
            if in_dt and dt <= in_dt:
                from datetime import timedelta

                dt = dt + timedelta(days=1)
        return dt
    return None


def _suggested_recheck_date(
    work_date: date,
    dt: datetime | None,
    re_check_in_type: str,
    portal: dict[str, Any] | None,
) -> str:
    """补签日期：首卡用考勤工作日；末卡考虑夜班跨天（默认次日）。"""
    if re_check_in_type == "ON_WORK":
        return work_date.isoformat()
    if dt:
        tz = app_tz()
        local = dt.astimezone(tz) if dt.tzinfo else dt.replace(tzinfo=tz)
        return local.date().isoformat()
    if not portal:
        return work_date.isoformat()

    from datetime import timedelta

    tz = app_tz()
    on_dt = _portal_clock_dt(portal, work_date, kind="in")
    off_dt = _portal_clock_dt(portal, work_date, kind="out")
    if off_dt:
        off_local = off_dt.astimezone(tz) if off_dt.tzinfo else off_dt.replace(tzinfo=tz)
        if off_local.date() > work_date:
            return off_local.date().isoformat()
    if on_dt and off_dt and off_dt <= on_dt:
        return (work_date + timedelta(days=1)).isoformat()

    off_text = str(portal.get("off_work_time") or portal.get("work_shift_off_work_time") or "").strip()
    on_text = str(portal.get("on_work_time") or portal.get("work_shift_on_work_time") or "").strip()
    if off_text and on_text and off_text < on_text:
        return (work_date + timedelta(days=1)).isoformat()
    if off_text and ":" in off_text:
        try:
            if int(off_text.split(":")[0]) < 12:
                return (work_date + timedelta(days=1)).isoformat()
        except ValueError:
            pass
    return work_date.isoformat()


def _build_first_last_punch_slots(
    work_date: date,
    *,
    portal: dict[str, Any] | None,
    portal_base_url: str,
    worker_id: str | None,
    worker_no: str | None,
) -> list[dict[str, Any]]:
    """首打卡 + 末打卡 两格，时间仅来自门户 attendance/page。"""
    from app.adapters.otws_client import build_portal_recheck_url

    first_dt = _portal_clock_dt(portal, work_date, kind="in")
    last_dt = _portal_clock_dt(portal, work_date, kind="out")

    att_id = None
    if portal:
        att_id = str(portal.get("portal_attendance_id") or "").strip() or None

    portal_url = build_portal_recheck_url(
        base_url=portal_base_url,
        work_date=work_date,
        portal_attendance_id=att_id,
        worker_id=worker_id,
        worker_no=worker_no,
    )

    def _slot(
        slot: int,
        role: str,
        label: str,
        dt: datetime | None,
        *,
        re_check_in_type: str,
    ) -> dict[str, Any]:
        filled = dt is not None
        return {
            "slot": slot,
            "role": role,
            "label": label,
            "filled": filled,
            "punch_iso": dt.isoformat() if dt else None,
            "source": "portal" if filled else None,
            "portal_url": portal_url,
            "portal_attendance_id": att_id,
            "re_check_in_type": re_check_in_type,
            "attend_work_date": work_date.isoformat(),
            "suggested_check_in_date": _suggested_recheck_date(
                work_date, dt, re_check_in_type, portal
            ),
        }

    return [
        _slot(1, "first", "首打卡", first_dt, re_check_in_type="ON_WORK"),
        _slot(2, "last", "末打卡", last_dt, re_check_in_type="OFF_WORK"),
    ]


def _resolve_slot_worker_id(
    *,
    worker_dispatch: dict[str, Any] | None,
    resolved_worker_id: str | None,
    portal: PortalShiftRecord | None,
) -> str | None:
    """补签链接 worker_id：派遣 pageList（查询工号+区间）优先，再门户/考勤解析。"""
    if worker_dispatch:
        wid = str(worker_dispatch.get("worker_id") or "").strip()
        if wid:
            return wid
    if resolved_worker_id and str(resolved_worker_id).strip():
        return str(resolved_worker_id).strip()
    if portal and portal.portal_person_id:
        return str(portal.portal_person_id).strip()
    return None


def _resolve_slot_worker_no(
    worker_no: str | None,
    worker_dispatch: dict[str, Any] | None,
) -> str | None:
    if worker_dispatch:
        dno = str(worker_dispatch.get("worker_no") or "").strip().upper()
        if dno:
            return dno
    wno = (worker_no or "").strip().upper()
    return wno or None


def _attach_day_punch_slots(
    day_row: DayCompareRow,
    work_date: date,
    zkeco: AttendancePunchRecord | None,
    *,
    min_punches: int,
    portal_base_url: str,
    worker_id: str | None,
    worker_no: str | None,
    portal: PortalShiftRecord | None = None,
    worker_dispatch: dict[str, Any] | None = None,
) -> None:
    """首末两格补签：时间仅来自门户；考勤机条数仅用于签到表提示。"""
    punches = list(zkeco.raw_punches) if zkeco else []
    count = len(punches)
    portal_dict = day_row.portal or (
        _portal_day_summary(portal) if portal is not None else None
    )
    slot_worker_id = _resolve_slot_worker_id(
        worker_dispatch=worker_dispatch,
        resolved_worker_id=worker_id,
        portal=portal,
    )
    slot_worker_no = _resolve_slot_worker_no(worker_no, worker_dispatch)
    if portal_dict:
        pid = str(portal_dict.get("portal_person_id") or "").strip()
        if pid:
            slot_worker_id = pid
        pno = str(portal_dict.get("worker_no") or "").strip().upper()
        if pno:
            slot_worker_no = pno
    slots = _build_first_last_punch_slots(
        work_date,
        portal=portal_dict,
        portal_base_url=portal_base_url,
        worker_id=slot_worker_id,
        worker_no=slot_worker_no,
    )
    first_ok = bool(slots[0].get("filled"))
    last_ok = bool(slots[1].get("filled"))
    day_row.punch_slots = slots
    day_row.expected_punch_count = 2
    day_row.missing_punch_count = sum(1 for s in slots if not s.get("filled"))

    if first_ok and last_ok and count >= min_punches:
        return

    zsummary = day_row.zkeco
    if zsummary is None:
        name = (portal_dict or {}).get("employee_name") or ""
        zsummary = {
            "work_date": str(work_date),
            "employee_name": name,
            "raw_punch_count": count,
            "raw_punches": [p.isoformat() for p in punches],
            "has_meal_punch": False,
        }
        day_row.zkeco = zsummary
    zsummary["portal_first_punch"] = slots[0].get("punch_iso")
    zsummary["portal_last_punch"] = slots[1].get("punch_iso")
    zsummary["punch_slots"] = slots
    zsummary["expected_punch_count"] = 2
    zsummary["sign_sheet_min_punches"] = min_punches
    zsummary["missing_punch_count"] = day_row.missing_punch_count


def _zkeco_punch_count_diffs(
    zkeco: AttendancePunchRecord | None, *, min_punches: int
) -> list[str]:
    """打卡次数不足时提示核对签到表。"""
    if not zkeco:
        return []
    count = len(zkeco.raw_punches)
    if count < min_punches:
        return [
            f"考勤打卡仅 {count} 次（不足 {min_punches} 次），缺考勤核对签到表"
        ]
    return []


def _fmt_hm(dt: datetime | None) -> str | None:
    return dt.strftime("%H:%M") if dt else None


def _clock_point(
    label: str,
    portal_dt: datetime | None,
    zkeco_dt: datetime | None,
    *,
    tolerance_min: int,
) -> dict[str, Any]:
    diff = _minutes_diff(portal_dt, zkeco_dt)
    both = portal_dt is not None and zkeco_dt is not None
    return {
        "label": label,
        "portal_time": _fmt_hm(portal_dt),
        "portal_iso": portal_dt.isoformat() if portal_dt else None,
        "zkeco_time": _fmt_hm(zkeco_dt),
        "zkeco_iso": zkeco_dt.isoformat() if zkeco_dt else None,
        "diff_minutes": diff,
        "match": (diff is not None and diff <= tolerance_min) if both else None,
        "missing_portal": portal_dt is None and zkeco_dt is not None,
        "missing_zkeco": zkeco_dt is None and portal_dt is not None,
    }


def _build_timeline(
  portal: dict[str, Any] | None,
  zkeco: dict[str, Any] | None,
) -> dict[str, Any]:
    events: list[dict[str, Any]] = []

    def add(source: str, iso: str | None, kind: str, label: str) -> None:
        dt = _parse_dt(iso)
        if not dt:
            return
        events.append(
            {
                "source": source,
                "kind": kind,
                "label": label,
                "iso": dt.isoformat(),
                "hm": _fmt_hm(dt),
                "ts": dt.timestamp(),
            }
        )

    if portal:
        add("portal", portal.get("shift_start"), "in", "门户上班")
        add("portal", portal.get("shift_end"), "out", "门户下班")
    if zkeco:
        for i, iso in enumerate(zkeco.get("raw_punches") or [], start=1):
            add("zkeco", iso, "punch", f"考勤 #{i}")

    if not events:
        return {"events": [], "range_label": ""}

    events.sort(key=lambda e: e["ts"])
    t_min = events[0]["ts"] - 1800
    t_max = events[-1]["ts"] + 1800
    span = max(t_max - t_min, 3600)
    for e in events:
        e["pos_pct"] = round((e["ts"] - t_min) / span * 100, 2)

    tz = _parse_dt(events[0]["iso"]).tzinfo
    start_dt = datetime.fromtimestamp(t_min, tz=tz)
    end_dt = datetime.fromtimestamp(t_max, tz=tz)
    return {
        "events": events,
        "range_label": f"{_fmt_hm(start_dt)} — {_fmt_hm(end_dt)}",
    }


def _build_clock_compare(
    portal: dict[str, Any] | None,
    zkeco: dict[str, Any] | None,
    *,
    tolerance_min: int,
) -> dict[str, Any]:
    portal_in = _parse_dt(portal.get("shift_start") if portal else None)
    portal_out = _parse_dt(portal.get("shift_end") if portal else None)
    z_in = _parse_dt(zkeco.get("first_punch") if zkeco else None)
    z_out = _parse_dt(zkeco.get("last_punch") if zkeco else None)

    ph = portal.get("plan_hours") if portal else None
    zh = zkeco.get("span_hours") if zkeco else None
    hours_diff = None
    if ph is not None and zh is not None:
        try:
            hours_diff = round(abs(float(ph) - float(zh)), 2)
        except (TypeError, ValueError):
            hours_diff = None

    return {
        "clock_in": _clock_point("上班打卡", portal_in, z_in, tolerance_min=tolerance_min),
        "clock_out": _clock_point("下班打卡", portal_out, z_out, tolerance_min=tolerance_min),
        "hours": {
            "portal": ph,
            "zkeco": zh,
            "diff": hours_diff,
        },
        "timeline": _build_timeline(portal, zkeco),
    }


def _guidance_missing_portal(
    dispatch: dict[str, Any] | None,
) -> tuple[str, list[str], str]:
    """有考勤、无门户：引导同步考勤 → 仍无则查派遣。"""
    disp_status = (dispatch or {}).get("status")
    shift = (dispatch or {}).get("work_shift_name") or ""

    if disp_status == "none":
        hint = "有考勤无门户：当日未派遣，建议先补派遣再同步考勤"
        steps = [
            "在 OTWS 为该日补派遣或确认派遣班次",
            "完成后到本页「门户同步」按日期同步考勤",
            "同步后回到对比页重新查询",
        ]
    elif disp_status == "flag_only":
        hint = "有考勤无门户：派遣未确认明细，请先确认派遣再同步考勤"
        steps = [
            "在 OTWS 确认当日派遣（当前仅有空标记）",
            "到「门户同步」同步考勤后重新对比",
        ]
    elif (dispatch or {}).get("dispatched"):
        hint = "有考勤无门户：请先「同步考勤」；同步后仍无门户记录再查派遣班次"
        steps = [
            "点击上方「去同步考勤」或切到「门户同步」标签，选择相同日期执行同步",
            "同步后重新对比；若门户仍无数据，核对派遣班次是否与实际上班一致",
        ]
        if shift:
            steps[1] += f"（当前派遣班次：{shift}）"
        steps.append("班次不一致或未派遣时，在 OTWS 调整派遣或补派遣后再次同步")
    else:
        hint = "有考勤无门户：请先同步考勤；仍无记录则检查派遣"
        steps = [
            "到「门户同步」按本查询日期同步考勤",
            "同步后重新对比；仍无门户 → 检查是否派遣、班次是否与考勤一致",
        ]
    return hint, steps, "missing_portal"


def _compare_one_day(
    work_date: date,
    portal: PortalShiftRecord | None,
    zkeco: AttendancePunchRecord | None,
    *,
    tolerance_min: int,
    hours_threshold: Decimal,
    min_punches_sign_sheet: int,
    dispatch: dict[str, Any] | None = None,
) -> DayCompareRow:
    del tolerance_min, hours_threshold  # 门户打卡取自考勤，不再比对时刻差

    row = DayCompareRow(
        work_date=work_date,
        portal=_portal_day_summary(portal),
        zkeco=_zkeco_day_summary(zkeco),
        dispatch=dispatch,
        view_mode="coverage",
    )
    diffs: list[str] = []
    has_portal = portal is not None
    has_zkeco = zkeco is not None

    if not has_portal and not has_zkeco:
        row.issue_code = "empty"
        diffs.append("当日无考勤、无门户记录")
        row.diffs = diffs
        row.match_status = "error"
        row.clock_compare = _build_clock_compare(row.portal, row.zkeco, tolerance_min=15)
        return row

    if has_portal and not has_zkeco:
        row.issue_code = "missing_zkeco"
        diffs.append("门户有确认记录，考勤机无打卡（请核对是否漏刷卡）")
        row.diffs = diffs
        row.match_status = "error"
        row.clock_compare = _build_clock_compare(row.portal, row.zkeco, tolerance_min=15)
        return row

    if has_zkeco and not has_portal:
        hint, steps, code = _guidance_missing_portal(dispatch)
        row.issue_code = code
        row.action_hint = hint
        row.action_steps = steps
        diffs.append(hint)
        diffs.extend(_zkeco_punch_count_diffs(zkeco, min_punches=min_punches_sign_sheet))
        if dispatch and dispatch.get("dispatched") and not dispatch.get("work_shift_name"):
            diffs.append("已派遣但班次名称为空，请在 OTWS 核对派遣明细")
        row.diffs = diffs
        row.match_status = "error"
        row.clock_compare = _build_clock_compare(row.portal, row.zkeco, tolerance_min=15)
        return row

    # 双方都有：门户时间来自考勤同步，视为覆盖一致；仅保留辅助项
    row.issue_code = "ok"
    row.view_mode = "ok_detail"
    row.action_hint = "门户与考勤均已覆盖（门户打卡由考勤同步生成，无需比对时刻）"

    diffs.extend(_zkeco_punch_count_diffs(zkeco, min_punches=min_punches_sign_sheet))

    if portal and portal.attend_status == "ABNORMAL" and portal.abnormal_cause:
        row.issue_code = "portal_abnormal"
        diffs.append(f"门户状态异常：{portal.abnormal_cause}")

    if dispatch and has_portal and has_zkeco:
        from app.services.dispatch_check import dispatch_diffs_for_day

        for d in dispatch_diffs_for_day(dispatch, has_portal=True, has_zkeco=True):
            if "门户与考勤机均无" not in d:
                diffs.append(d)

    row.diffs = diffs
    row.match_status = _match_status_from_diffs(diffs, default="ok")
    row.clock_compare = _build_clock_compare(row.portal, row.zkeco, tolerance_min=15)
    return row


def _match_status_from_diffs(diffs: list[str], *, default: str = "ok") -> str:
    if not diffs:
        return default
    if any(
        kw in d
        for d in diffs
        for kw in (
            "有考勤无门户",
            "未派遣",
            "未确认派遣",
            "未确认明细",
            "缺考勤核对签到表",
        )
    ):
        return "error"
    if any("异常" in d for d in diffs):
        return "warn"
    return "warn"


def compare_portal_and_zkeco(
    *,
    pin: str,
    start_date: date,
    end_date: date,
    worker_id: str | None = None,
    worker_no: str | None = None,
    db: Any | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    tz = app_tz()
    worker_no = worker_no or pin
    query = expand_query_range(start_date, end_date)

    resolved_worker_id = worker_id
    worker_resolve_source: str | None = None
    if worker_no and settings.portal_provider.lower() == "otws":
        from app.services.worker_resolve import remember_worker_id, resolve_portal_worker_id

        if not resolved_worker_id:
            rr = resolve_portal_worker_id(
                worker_no,
                start_date=query.start,
                end_date=query.display_end,
                db=db,
            )
            resolved_worker_id = rr.worker_id
            worker_resolve_source = rr.source
        elif db is not None:
            remember_worker_id(worker_no, resolved_worker_id, db=db)

    portal_worker_ids = [resolved_worker_id] if resolved_worker_id else None
    # 已在上方 resolve 过则勿在门户适配器内再次全量翻页反查
    portal_attempt_resolve = worker_resolve_source is None

    portal_adapter = get_portal_adapter()
    zkeco_adapter = get_attendance_adapter()

    _raw_rows, zkeco_all = zkeco_adapter.fetch_pin_range(
        pin,
        query.start,
        query.display_end,
        fetch_end_date=query.fetch_end,
    )
    from app.adapters.attendance import build_zkeco_by_display_date

    zkeco_by_date = build_zkeco_by_display_date(
        pin,
        zkeco_all,
        _raw_rows,
        query_start=query.start,
        query_display_end=query.display_end,
        query_fetch_end=query.fetch_end,
        tz=tz,
    )
    from app.adapters.attendance import apply_next_day_out_punch_borrow

    apply_next_day_out_punch_borrow(zkeco_by_date)
    zkeco_records = [
        zkeco_by_date[d] for d in sorted(zkeco_by_date) if query.start <= d <= query.display_end
    ]

    portal_shifts = portal_adapter.fetch_shifts_range(
        query.start,
        query.fetch_end,
        worker_id_list=portal_worker_ids,
        worker_no=worker_no,
        attempt_worker_resolve=portal_attempt_resolve,
    )
    portal_shifts = [
        s for s in portal_shifts if query.start <= s.work_date <= query.display_end
    ]

    pivot_row = _raw_rows[0] if _raw_rows else None
    parsed_cells = pivot_row_to_parsed_cells(
        pivot_row,
        pin=pin,
        start_date=query.start,
        end_date=query.fetch_end,
        tz=tz,
        cutoff_hour=settings.zkeco_work_day_cutoff_hour,
        cutoff_enabled=settings.zkeco_work_day_cutoff_enabled,
    )

    portal_by_date = {s.work_date: s for s in portal_shifts}

    if portal_shifts and worker_no:
        from app.services.worker_resolve import remember_worker_id

        pid = portal_shifts[0].portal_person_id
        if pid:
            resolved_worker_id = resolved_worker_id or pid
            remember_worker_id(
                worker_no,
                pid,
                db=db,
                employee_name=portal_shifts[0].employee_name,
            )

    worker_dispatch: dict[str, Any] | None = None
    dispatch_available = False
    dispatch_error: str | None = None
    dispatch_resolve_source: str | None = worker_resolve_source
    if settings.portal_provider.lower() == "otws" and settings.otws_bearer_token:
        from app.adapters.otws_client import OtwsClient, OtwsClientError
        from app.services.dispatch_check import (
            dispatch_day_for_date,
            fetch_worker_dispatch,
            fetch_worker_dispatch_for_query,
        )

        try:
            client = OtwsClient()
            if worker_no:
                worker_dispatch = fetch_worker_dispatch_for_query(
                    client,
                    worker_no=worker_no,
                    start_date=query.start,
                    end_date=query.display_end,
                    worker_id=resolved_worker_id,
                )
                dispatch_available = True
                if worker_dispatch:
                    disp_wid = str(worker_dispatch.get("worker_id") or "").strip()
                    if disp_wid:
                        resolved_worker_id = disp_wid
                        if db is not None:
                            from app.services.worker_resolve import remember_worker_id

                            remember_worker_id(
                                worker_no,
                                disp_wid,
                                db=db,
                                employee_name=worker_dispatch.get("worker_name"),
                            )
                elif resolved_worker_id:
                    worker_dispatch = fetch_worker_dispatch(
                        client,
                        worker_id=resolved_worker_id,
                        start_date=query.start,
                        end_date=query.display_end,
                        worker_no=worker_no,
                    )
                    if not worker_dispatch:
                        dispatch_error = (
                            f"工号 {worker_no} 在派遣列表 {query.start}~{query.display_end} "
                            f"未命中（已解析 worker_id={resolved_worker_id}）"
                        )
                else:
                    dispatch_error = (
                        f"工号 {worker_no} 在派遣列表 {query.start}~{query.display_end} "
                        f"未命中，且无法从考勤反查 worker_id"
                    )
            else:
                dispatch_error = "缺少工号，无法查询派遣"
        except OtwsClientError as exc:
            dispatch_error = str(exc)

    all_dates = dates_for_display(query)
    tolerance = settings.compare_time_tolerance_minutes
    hours_thr = Decimal(str(settings.compare_hours_threshold))
    min_punches = max(1, settings.compare_min_punches_sign_sheet)

    days: list[DayCompareRow] = []
    from app.services.dispatch_check import dispatch_day_for_date

    portal_base = settings.otws_base_url
    otws_dispatch_enabled = (
        settings.portal_provider.lower() == "otws" and bool(settings.otws_bearer_token)
    )
    for d in all_dates:
        disp_day = (
            dispatch_day_for_date(worker_dispatch, d)
            if otws_dispatch_enabled
            else None
        )
        zrec = zkeco_by_date.get(d)
        day_row = _compare_one_day(
            d,
            portal_by_date.get(d),
            zrec,
            tolerance_min=tolerance,
            hours_threshold=hours_thr,
            min_punches_sign_sheet=min_punches,
            dispatch=disp_day,
        )
        _attach_day_punch_slots(
            day_row,
            d,
            zrec,
            min_punches=min_punches,
            portal_base_url=portal_base,
            worker_id=resolved_worker_id,
            worker_no=worker_no,
            portal=portal_by_date.get(d),
            worker_dispatch=worker_dispatch,
        )
        if otws_dispatch_enabled:
            from app.services.dispatch_save import build_day_dispatch_save_template

            day_emp = (
                (portal_by_date.get(d).employee_name if portal_by_date.get(d) else None)
                or (zrec.employee_name if zrec else None)
                or ""
            )
            day_row.dispatch_save = build_day_dispatch_save_template(
                worker_dispatch=worker_dispatch,
                work_date=d.isoformat(),
                portal=day_row.portal,
                employee_name=day_emp,
                punch_role=None,
                worker_no=worker_no,
                worker_id=resolved_worker_id,
                dispatch_day=disp_day,
            )
        days.append(day_row)

    summary = {
        "total_days": len(days),
        "matched_ok": sum(1 for x in days if x.match_status == "ok"),
        "with_diffs": sum(1 for x in days if x.diffs),
        "portal_only": sum(1 for x in days if x.portal and not x.zkeco),
        "zkeco_only": sum(1 for x in days if x.zkeco and not x.portal),
        "dispatch_confirmed": sum(
            1 for x in days if x.dispatch and x.dispatch.get("dispatched")
        ),
        "dispatch_none": sum(
            1 for x in days if x.dispatch and x.dispatch.get("status") == "none"
        ),
        "dispatch_flag_only": sum(
            1 for x in days if x.dispatch and x.dispatch.get("status") == "flag_only"
        ),
        "needs_portal_sync": sum(1 for x in days if x.issue_code == "missing_portal"),
        "needs_dispatch": sum(
            1
            for x in days
            if x.issue_code == "missing_portal"
            and x.dispatch
            and x.dispatch.get("status") in ("none", "flag_only")
        ),
        "coverage_ok": sum(
            1 for x in days if x.portal and x.zkeco and x.issue_code in ("ok", "portal_abnormal")
        ),
    }

    employee_name = (
        (portal_shifts[0].employee_name if portal_shifts else None)
        or (zkeco_records[0].employee_name if zkeco_records else None)
        or ""
    )

    portal_recheck: dict[str, Any] = {
        "attendance_index_url": f"{portal_base.rstrip('/')}/attendance/index",
        "available": False,
        "reasons": [],
        "preferred_path": "/attendance/index",
        "recheck_action": "列表行「补签」弹窗（非详情页）",
        "re_check_in_api": "/api/v2/attendance/re_check_in",
        "arm_re_check_in_api": "/api/v1/ingestion/portal/re-check-in",
        "arm_parse_curl_api": "/api/v1/ingestion/portal/re-check-in/parse-curl",
        "parameter_list_api": "/api/v2/parameter/list",
    }
    disp_wid = str(worker_dispatch.get("worker_id") or "").strip() if worker_dispatch else ""
    disp_wno = str(worker_dispatch.get("worker_no") or "").strip().upper() if worker_dispatch else ""
    link_wid = disp_wid or resolved_worker_id
    link_wno = disp_wno or (worker_no or "").strip().upper()
    first_att_id = (
        str(portal_shifts[0].portal_attendance_id or "").strip()
        if portal_shifts and portal_shifts[0].portal_attendance_id
        else None
    )
    if link_wid and link_wno:
        from app.adapters.otws_client import build_portal_recheck_url

        portal_recheck["url_example"] = build_portal_recheck_url(
            base_url=portal_base,
            work_date=query.start,
            portal_attendance_id=first_att_id,
            worker_id=link_wid,
            worker_no=link_wno,
        )
        portal_recheck["dispatch_worker_id"] = disp_wid or None
    if settings.portal_provider.lower() == "otws" and settings.otws_bearer_token:
        from app.adapters.otws_client import OtwsClient, OtwsClientError

        try:
            from app.adapters.otws_client import parse_parameter_list_reasons

            param = OtwsClient().fetch_parameter_list("RE_CHECK_IN_REASON")
            portal_recheck["reasons"] = parse_parameter_list_reasons(param)
            portal_recheck["available"] = bool(portal_recheck["reasons"])
        except OtwsClientError as exc:
            portal_recheck["error"] = str(exc)

    from app.services.dispatch_save import (
        dispatch_form_cascade,
        dispatch_form_sections,
        dispatch_save_field_docs,
    )

    portal_dispatch_save: dict[str, Any] = {
        "dispatch_index_url": f"{portal_base.rstrip('/')}/employee/temporaryWorkerDispatch/index",
        "otws_api": "/api/v2/tmp_worker_disp/saveOrUpdate",
        "arm_api": "/api/v1/ingestion/portal/dispatch/save-or-update",
        "arm_parse_curl_api": "/api/v1/ingestion/portal/dispatch/save-or-update/parse-curl",
        "arm_rules_api": "/api/v1/ingestion/portal/dispatch/save-rules",
        "arm_form_options_api": "/api/v1/ingestion/portal/dispatch/form-options",
        "field_docs": dispatch_save_field_docs(),
        "form_sections": dispatch_form_sections(),
        "form_cascade": dispatch_form_cascade(),
        "available": otws_dispatch_enabled,
    }

    return {
        "pin": pin,
        "worker_no": worker_no,
        "worker_id": resolved_worker_id,
        "employee_name": employee_name,
        "dispatch": worker_dispatch,
        "dispatch_available": dispatch_available,
        "dispatch_error": dispatch_error,
        "dispatch_resolve_source": dispatch_resolve_source,
        "worker_resolve_source": worker_resolve_source,
        "start_date": str(query.start),
        "end_date": str(query.display_end),
        "fetch_end_date": str(query.fetch_end),
        "query_extend_days": query.extend_days,
        "summary": summary,
        "days": [d.to_dict() for d in days],
        "zkeco_parsed_cells": parsed_cells,
        "tolerance_minutes": tolerance,
        "min_punches_sign_sheet": min_punches,
        "portal_recheck": portal_recheck,
        "portal_dispatch_save": portal_dispatch_save,
    }
