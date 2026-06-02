"""对比结果导出为 Excel。"""

from __future__ import annotations

import io
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

STATUS_LABEL = {"ok": "一致", "warn": "有差异", "error": "异常", "partial": "部分"}

try:
    from app.services.batch_compare import issue_code_zh
except ImportError:
    def issue_code_zh(code: str | None) -> str:
        return str(code or "")


def _cell(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "是" if val else "否"
    if isinstance(val, list):
        return "；".join(str(x) for x in val)
    return str(val)


def compare_data_to_rows(data: dict[str, Any]) -> list[dict[str, str]]:
    """将 compare/preview 的 data 展平为导出行。"""
    rows: list[dict[str, str]] = []
    for day in data.get("days") or []:
        cc = day.get("clock_compare") or {}
        ci = cc.get("clock_in") or {}
        co = cc.get("clock_out") or {}
        hours = cc.get("hours") or {}
        portal = day.get("portal") or {}
        zkeco = day.get("zkeco") or {}
        disp = day.get("dispatch") or {}

        punches = zkeco.get("raw_punches") or []
        punch_times = " | ".join(
            _short_iso(p) for p in punches[:20]
        )
        if len(punches) > 20:
            punch_times += f" …共{len(punches)}次"

        rows.append(
            {
                "工号": _cell(data.get("worker_no")),
                "姓名": _cell(data.get("employee_name")),
                "worker_id": _cell(data.get("worker_id")),
                "工作日": _cell(day.get("work_date")),
                "有门户": _tri(
                    day.get("has_portal")
                    if "has_portal" in day
                    else bool(day.get("portal"))
                ),
                "核对状态": STATUS_LABEL.get(day.get("match_status", ""), day.get("match_status")),
                "派遣状态": _cell(disp.get("label")),
                "派遣班次": _cell(disp.get("work_shift_name")),
                "工作点": _cell(disp.get("wp_code_name")),
                "班组": _cell(disp.get("work_group_name")),
                "门户上班": _cell(ci.get("portal_time") or portal.get("on_work_time")),
                "门户下班": _cell(co.get("portal_time") or portal.get("off_work_time")),
                "门户工时h": _cell(hours.get("portal") or portal.get("plan_hours")),
                "门户班次": _cell(portal.get("work_shift_name")),
                "门户状态": _cell(portal.get("attend_status")),
                "门户异常": _cell(portal.get("abnormal_cause")),
                "考勤首卡": _cell(ci.get("zkeco_time") or _short_iso(zkeco.get("first_punch"))),
                "考勤末卡": _cell(co.get("zkeco_time") or _short_iso(zkeco.get("last_punch"))),
                "考勤打卡次数": _cell(zkeco.get("raw_punch_count")),
                "考勤跨度h": _cell(hours.get("zkeco") or zkeco.get("span_hours")),
                "全部打卡": punch_times,
                "上班差分钟": _cell(ci.get("diff_minutes")),
                "下班差分钟": _cell(co.get("diff_minutes")),
                "上班一致": _tri(ci.get("match")),
                "下班一致": _tri(co.get("match")),
                "差异说明": _cell(day.get("diffs")),
                "处理建议": _cell(day.get("action_hint")),
                "问题类型": _cell(issue_code_zh(day.get("issue_code"))),
            }
        )
    return rows


def _short_iso(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        if "T" in iso:
            part = iso.split("T", 1)[1]
            return part[:5] if len(part) >= 5 else part
        return iso[:16]
    except Exception:
        return str(iso)


def _tri(v: Any) -> str:
    if v is True:
        return "是"
    if v is False:
        return "否"
    return ""


def batch_worker_summary_rows(data: dict[str, Any]) -> list[dict[str, str]]:
    """批量对比：每人一行汇总。"""
    rows: list[dict[str, str]] = []
    status_label = {
        "ok": "正常",
        "issues": "有差异",
        "error": "异常",
        "failed": "查询失败",
        "empty": "无数据",
    }
    for w in data.get("workers") or []:
        err = w.get("error") or {}
        s = w.get("summary") or {}
        p = w.get("portal") or {}
        rows.append(
            {
                "工号": _cell(w.get("worker_no")),
                "姓名": _cell(w.get("employee_name")),
                "worker_id": _cell(w.get("worker_id")),
                "人员状态": status_label.get(w.get("status", ""), w.get("status")),
                "门户记录天数": _cell(p.get("record_count")),
                "缺门户天数": _cell(p.get("missing_days")),
                "仅门户天数": _cell(p.get("portal_only_days")),
                "待同步门户天": _cell(p.get("needs_sync_days")),
                "异常天数": _cell(w.get("issue_days")),
                "一致天数": _cell(s.get("matched_ok")),
                "有差异天数": _cell(s.get("with_diffs")),
                "仅考勤天": _cell(s.get("zkeco_only")),
                "仅门户天": _cell(s.get("portal_only")),
                "主要问题": _cell("、".join(str(x) for x in (w.get("top_issues") or []))),
                "失败原因": _cell(err.get("message")),
            }
        )
    for err in data.get("errors") or []:
        rows.append(
            {
                "工号": _cell(err.get("worker_no")),
                "姓名": "",
                "worker_id": "",
                "人员状态": "未处理",
                "门户记录天数": "",
                "缺门户天数": "",
                "仅门户天数": "",
                "待同步门户天": "",
                "异常天数": "",
                "一致天数": "",
                "有差异天数": "",
                "仅考勤天": "",
                "仅门户天": "",
                "主要问题": _cell(err.get("code")),
                "失败原因": _cell(err.get("message")),
            }
        )
    return rows


def batch_portal_records_to_rows(data: dict[str, Any]) -> list[dict[str, str]]:
    """批量对比：所有门户考勤记录（每人每日一条，无门户的不出现）。"""
    rows: list[dict[str, str]] = []
    for w in data.get("workers") or []:
        wno = w.get("worker_no")
        name = w.get("employee_name")
        wid = w.get("worker_id")
        for rec in (w.get("portal") or {}).get("records") or []:
            rows.append(
                {
                    "工号": _cell(wno),
                    "姓名": _cell(name or rec.get("employee_name")),
                    "worker_id": _cell(wid or rec.get("portal_person_id")),
                    "工作日": _cell(rec.get("work_date")),
                    "门户考勤ID": _cell(rec.get("portal_attendance_id")),
                    "上班打卡": _cell(rec.get("on_work_time")),
                    "下班打卡": _cell(rec.get("off_work_time")),
                    "计算上班": _cell(_short_iso(rec.get("cal_on_work_time"))),
                    "计算下班": _cell(_short_iso(rec.get("cal_off_work_time"))),
                    "计划工时h": _cell(rec.get("plan_hours")),
                    "班次": _cell(rec.get("work_shift_name")),
                    "考勤状态": _cell(rec.get("attend_status")),
                    "确认状态": _cell(rec.get("confirm_status")),
                    "异常原因": _cell(rec.get("abnormal_cause")),
                }
            )
    return rows


def batch_compare_data_to_rows(data: dict[str, Any]) -> list[dict[str, str]]:
    """批量对比：展平所有人工日明细。"""
    flat: list[dict[str, str]] = []
    for w in data.get("workers") or []:
        wno = w.get("worker_no")
        name = w.get("employee_name")
        for day in w.get("days") or []:
            pseudo = {
                "worker_no": wno,
                "employee_name": name,
                "worker_id": w.get("worker_id"),
                "start_date": data.get("start_date"),
                "end_date": data.get("end_date"),
                "days": [day],
            }
            flat.extend(compare_data_to_rows(pseudo))
    return flat


def build_batch_compare_xlsx(data: dict[str, Any]) -> tuple[bytes, str]:
    """批量对比 Excel：汇总 + 按日明细 + 失败工号。"""
    wb = Workbook()
    ws_info = wb.active
    ws_info.title = "批次概要"

    s = data.get("summary") or {}
    info_rows = [
        ("批次ID", data.get("batch_id")),
        ("展示区间", f"{data.get('start_date')} ~ {data.get('end_date')}"),
        ("拉数结束日", data.get("fetch_end_date")),
        ("请求工号数", len(data.get("worker_nos_requested") or [])),
        ("处理成功", len(data.get("workers") or [])),
        ("解析/跳过失败", s.get("worker_parse_errors")),
        ("人员正常", s.get("worker_ok")),
        ("人员有差异", s.get("worker_with_issues")),
        ("人员查询失败", s.get("worker_failed")),
        ("人日一致", s.get("day_ok")),
        ("人日警告", s.get("day_warn")),
        ("人日异常", s.get("day_error")),
        ("门户记录人日", s.get("portal_record_days")),
        ("缺门户人日", s.get("portal_missing_days")),
        ("仅门户人日", s.get("portal_only_days")),
    ]
    for r, (k, v) in enumerate(info_rows, start=1):
        ws_info.cell(row=r, column=1, value=k)
        ws_info.cell(row=r, column=2, value=_cell(v))
    ws_info.column_dimensions["A"].width = 18
    ws_info.column_dimensions["B"].width = 48

    ws_portal = wb.create_sheet("门户记录")
    portal_rows = batch_portal_records_to_rows(data)
    if portal_rows:
        headers = list(portal_rows[0].keys())
        header_fill = PatternFill("solid", fgColor="1F4E78")
        header_font = Font(color="FFFFFF", bold=True)
        for col, h in enumerate(headers, start=1):
            cell = ws_portal.cell(row=1, column=col, value=h)
            cell.fill = header_fill
            cell.font = header_font
        for ri, row in enumerate(portal_rows, start=2):
            for ci, h in enumerate(headers, start=1):
                ws_portal.cell(row=ri, column=ci, value=row.get(h, ""))
    else:
        ws_portal.append(["本批次无门户考勤记录"])

    ws_sum = wb.create_sheet("人员汇总")
    sum_rows = batch_worker_summary_rows(data)
    if sum_rows:
        headers = list(sum_rows[0].keys())
        header_fill = PatternFill("solid", fgColor="1F4E78")
        header_font = Font(color="FFFFFF", bold=True)
        for col, h in enumerate(headers, start=1):
            cell = ws_sum.cell(row=1, column=col, value=h)
            cell.fill = header_fill
            cell.font = header_font
        for ri, row in enumerate(sum_rows, start=2):
            for ci, h in enumerate(headers, start=1):
                ws_sum.cell(row=ri, column=ci, value=row.get(h, ""))

    ws = wb.create_sheet("按日对比")
    flat = batch_compare_data_to_rows(data)
    if not flat:
        ws.append(["无对比数据"])
    else:
        headers = list(flat[0].keys())
        header_fill = PatternFill("solid", fgColor="1F4E78")
        header_font = Font(color="FFFFFF", bold=True)
        for col, h in enumerate(headers, start=1):
            cell = ws.cell(row=1, column=col, value=h)
            cell.fill = header_fill
            cell.font = header_font
        for ri, row in enumerate(flat, start=2):
            for ci, h in enumerate(headers, start=1):
                ws.cell(row=ri, column=ci, value=row.get(h, ""))

    buf = io.BytesIO()
    wb.save(buf)
    n = len(data.get("worker_nos_requested") or [])
    filename = f"考勤批量对比_{n}人_{data.get('start_date')}_{data.get('end_date')}.xlsx"
    return buf.getvalue(), filename


def build_compare_xlsx(data: dict[str, Any]) -> tuple[bytes, str]:
    """生成 xlsx 字节与建议文件名。"""
    wb = Workbook()
    ws_info = wb.active
    ws_info.title = "概要"

    info_rows = [
        ("工号", data.get("worker_no")),
        ("姓名", data.get("employee_name")),
        ("worker_id", data.get("worker_id")),
        ("展示区间", f"{data.get('start_date')} ~ {data.get('end_date')}"),
        ("拉数结束日", data.get("fetch_end_date")),
        ("容差分钟", data.get("tolerance_minutes")),
        ("签到表最少打卡", data.get("min_punches_sign_sheet")),
        ("worker_id来源", data.get("worker_resolve_source")),
    ]
    s = data.get("summary") or {}
    info_rows.extend(
        [
            ("一致天数", s.get("matched_ok")),
            ("有差异天数", s.get("with_diffs")),
            ("仅门户", s.get("portal_only")),
            ("仅考勤", s.get("zkeco_only")),
            ("已派遣天", s.get("dispatch_confirmed")),
            ("未派遣天", s.get("dispatch_none")),
        ]
    )
    for r, (k, v) in enumerate(info_rows, start=1):
        ws_info.cell(row=r, column=1, value=k)
        ws_info.cell(row=r, column=2, value=_cell(v))
    ws_info.column_dimensions["A"].width = 18
    ws_info.column_dimensions["B"].width = 48

    ws = wb.create_sheet("按日对比")
    flat = compare_data_to_rows(data)
    if not flat:
        ws.append(["无对比数据"])
    else:
        headers = list(flat[0].keys())
        header_fill = PatternFill("solid", fgColor="1F4E78")
        header_font = Font(color="FFFFFF", bold=True)
        for col, h in enumerate(headers, start=1):
            cell = ws.cell(row=1, column=col, value=h)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for ri, row in enumerate(flat, start=2):
            for ci, h in enumerate(headers, start=1):
                c = ws.cell(row=ri, column=ci, value=row.get(h, ""))
                c.alignment = Alignment(vertical="top", wrap_text=True)
        for col in range(1, len(headers) + 1):
            ws.column_dimensions[get_column_letter(col)].width = min(22, max(10, len(headers[col - 1]) + 2))

    buf = io.BytesIO()
    wb.save(buf)
    worker_no = (data.get("worker_no") or "export").replace("/", "-")
    filename = f"考勤对比_{worker_no}_{data.get('start_date')}_{data.get('end_date')}.xlsx"
    return buf.getvalue(), filename
