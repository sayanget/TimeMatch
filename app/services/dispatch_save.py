"""OTWS 临时工派遣 saveOrUpdate 请求体构造与模板合并。"""

from __future__ import annotations

from datetime import date
from typing import Any

from app.config import get_settings

# pageList 工人行 / worker_disp_detail_map 单日明细 → saveOrUpdate 可复用字段
_WORKER_SAVE_KEYS = (
    "worker_no",
    "worker_name",
    "warehouse_code",
    "warehouse_name",
    "service_provider_id",
    "service_provider_name",
    "service_provider_code",
    "supplier_employee_number",
    "hr_supplier_id",
    "wp_code",
    "work_group",
    "work_shift_id",
    "attend_scheme_id",
    "work_type_code",
    "pricing_proposal_id",
    "use_status",
)

_DAY_SAVE_KEYS = (
    "id",
    "work_shift_id",
    "work_shift_name",
    "attend_scheme_id",
    "attend_scheme_name",
    "work_type_code",
    "work_type_name",
    "pricing_proposal_id",
    "pricing_proposal_name",
    "wp_code",
    "wp_code_name",
    "work_group",
    "work_group_name",
    "hr_supplier_id",
    "hr_supplier_name",
    "warehouse_code",
    "warehouse_name",
    "effective_date",
    "invalid_date",
    "use_status",
)

# 表单展示用名称字段（不全部必填，便于对照 OTWS 门户）
_DISPATCH_NAME_KEYS = (
    "work_shift_name",
    "wp_code_name",
    "work_type_name",
    "work_group_name",
    "attend_scheme_name",
    "pricing_proposal_name",
    "hr_supplier_name",
)


def _clean(value: Any) -> Any | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() == "null":
        return None
    return text


def extract_worker_save_defaults(row: dict[str, Any]) -> dict[str, Any]:
    """从 tmp_worker_disp/pageList 单行提取 saveOrUpdate 默认值。"""
    out: dict[str, Any] = {}
    wid = _clean(row.get("worker_id"))
    if wid:
        out["worker_id"] = wid
    for key in _WORKER_SAVE_KEYS:
        val = _clean(row.get(key))
        if val is not None:
            out[key] = val

    detail_map = row.get("worker_disp_detail_map") or {}
    if isinstance(detail_map, dict):
        for detail in detail_map.values():
            if not isinstance(detail, dict):
                continue
            for key in _DAY_SAVE_KEYS:
                if key == "id":
                    continue
                val = _clean(detail.get(key))
                if val is not None and key not in out:
                    out[key] = val
            if out.get("work_shift_id"):
                break
    return out


def extract_day_save_fields(detail: dict[str, Any] | None) -> dict[str, Any]:
    if not detail:
        return {}
    out: dict[str, Any] = {}
    for key in _DAY_SAVE_KEYS:
        val = _clean(detail.get(key))
        if val is not None:
            out[key] = val
    return out


def _reference_day_fields(
    worker_dispatch: dict[str, Any] | None, work_date: str
) -> dict[str, Any]:
    """优先当日明细，否则取最近一条已确认派遣日的 save_fields。"""
    if not worker_dispatch:
        return {}
    by_date = worker_dispatch.get("by_date") or {}
    day_info = by_date.get(work_date) if isinstance(by_date, dict) else None
    if isinstance(day_info, dict):
        fields = dict(day_info.get("save_fields") or {})
        if fields.get("work_shift_id"):
            return fields
    confirmed: list[tuple[str, dict[str, Any]]] = []
    if isinstance(by_date, dict):
        for d, info in by_date.items():
            if isinstance(info, dict) and info.get("dispatched"):
                confirmed.append((str(d), info))
    for _, info in sorted(confirmed, reverse=True):
        fields = dict(info.get("save_fields") or {})
        if fields.get("work_shift_id"):
            return fields
    if isinstance(day_info, dict):
        return dict(day_info.get("save_fields") or {})
    return {}


def build_day_dispatch_save_template_fallback(
    *,
    work_date: str,
    worker_no: str | None,
    worker_id: str | None,
    portal: dict[str, Any] | None = None,
    employee_name: str | None = None,
    dispatch_day: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """无 pageList 工人行时仍返回模板占位，供 UI 展示补派遣入口。"""
    settings = get_settings()
    wno = _clean(worker_no) or _clean((portal or {}).get("worker_no"))
    wid = _clean(worker_id) or _clean((portal or {}).get("portal_person_id"))
    merged: dict[str, Any] = {}
    if wno:
        merged["worker_no"] = wno
    if wid:
        merged["worker_id"] = wid
    name = (
        _clean(employee_name)
        or _clean((portal or {}).get("employee_name"))
    )
    if name:
        merged["worker_name"] = name
    wh = settings.otws_default_warehouse_code or "8"
    merged.setdefault("warehouse_code", wh)
    merged.setdefault("effective_date", work_date)
    merged.setdefault("invalid_date", work_date)
    merged.setdefault("use_status", "ENABLE")
    if isinstance(dispatch_day, dict):
        merged.update(dict(dispatch_day.get("save_fields") or {}))

    missing = required_dispatch_save_fields(merged)
    dispatched = bool(isinstance(dispatch_day, dict) and dispatch_day.get("dispatched"))
    return {
        "work_date": work_date,
        "punch_role": None,
        "save_type": "update" if dispatched and merged.get("id") else "add",
        "template": merged,
        "missing_fields": missing,
        "ready": len(missing) == 0 and bool(wno and wid),
        "dispatch_status": (dispatch_day or {}).get("status") if isinstance(dispatch_day, dict) else "none",
        "template_source": "fallback",
    }


def build_day_dispatch_save_template(
    *,
    worker_dispatch: dict[str, Any] | None,
    work_date: str,
    portal: dict[str, Any] | None = None,
    employee_name: str | None = None,
    punch_role: str | None = None,
    worker_no: str | None = None,
    worker_id: str | None = None,
    dispatch_day: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    为单日补派遣预填模板（首卡/末卡按钮共用，punch_role 仅作 UI 提示）。
    """
    if not worker_dispatch:
        return build_day_dispatch_save_template_fallback(
            work_date=work_date,
            worker_no=worker_no,
            worker_id=worker_id,
            portal=portal,
            employee_name=employee_name,
            dispatch_day=dispatch_day,
        )

    defaults = dict(worker_dispatch.get("save_defaults") or {})
    day_fields = _reference_day_fields(worker_dispatch, work_date)
    merged: dict[str, Any] = {**defaults, **day_fields}

    wno = _clean(worker_dispatch.get("worker_no") or merged.get("worker_no"))
    wid = _clean(worker_dispatch.get("worker_id") or merged.get("worker_id"))
    if not wno or not wid:
        return build_day_dispatch_save_template_fallback(
            work_date=work_date,
            worker_no=wno or worker_no,
            worker_id=wid or worker_id,
            portal=portal,
            employee_name=employee_name,
            dispatch_day=dispatch_day,
        )

    name = (
        _clean(employee_name)
        or _clean(worker_dispatch.get("worker_name"))
        or _clean(merged.get("worker_name"))
        or _clean((portal or {}).get("employee_name"))
    )
    merged["worker_no"] = wno
    merged["worker_id"] = wid
    if name:
        merged["worker_name"] = name

    for k in (
        "service_provider_name",
        "service_provider_code",
        "service_provider_id",
        "warehouse_name",
        "supplier_employee_number",
    ):
        v = _clean(worker_dispatch.get(k))
        if v is not None:
            merged.setdefault(k, v)

    if portal:
        if not merged.get("warehouse_code"):
            raw = (portal.get("extra") or {}).get("raw") if isinstance(portal.get("extra"), dict) else {}
            if isinstance(raw, dict):
                for k in ("warehouse_code", "hr_supplier_id"):
                    val = _clean(raw.get(k))
                    if val and k not in merged:
                        merged[k] = val
        shift_name = _clean(portal.get("work_shift_name"))
        if shift_name and not merged.get("work_shift_name"):
            merged["work_shift_name"] = shift_name

    settings = get_settings()
    if not merged.get("warehouse_code"):
        merged["warehouse_code"] = settings.otws_default_warehouse_code or "8"

    by_date = worker_dispatch.get("by_date") or {}
    day_disp = by_date.get(work_date) if isinstance(by_date, dict) else None

    merged.setdefault("effective_date", work_date)
    merged.setdefault("invalid_date", work_date)
    merged.setdefault("use_status", "ENABLE")

    if isinstance(day_disp, dict):
        for name_key in _DISPATCH_NAME_KEYS:
            val = _clean(day_disp.get(name_key))
            if val is not None:
                merged.setdefault(name_key, val)
        spn = _clean(day_disp.get("service_provider_name"))
        if spn:
            merged.setdefault("service_provider_name", spn)
        whn = _clean(day_disp.get("warehouse_name"))
        if whn:
            merged.setdefault("warehouse_name", whn)

    dispatched = bool(isinstance(day_disp, dict) and day_disp.get("dispatched"))
    save_type = "update" if dispatched and merged.get("id") else "add"

    missing = required_dispatch_save_fields(merged)
    return {
        "work_date": work_date,
        "punch_role": punch_role,
        "save_type": save_type,
        "template": merged,
        "missing_fields": missing,
        "ready": len(missing) == 0,
        "dispatch_status": (day_disp or {}).get("status") if isinstance(day_disp, dict) else "none",
        "template_source": "pageList",
    }


def required_dispatch_save_fields(data: dict[str, Any]) -> list[str]:
    required = (
        "worker_id",
        "worker_no",
        "warehouse_code",
        "service_provider_id",
        "work_shift_id",
        "wp_code",
        "work_group",
        "attend_scheme_id",
        "work_type_code",
        "pricing_proposal_id",
        "hr_supplier_id",
    )
    missing: list[str] = []
    for key in required:
        if not _clean(data.get(key)):
            missing.append(key)
    return missing


def merge_dispatch_save_request(
    *,
    work_date: date,
    worker_no: str,
    worker_id: str | None,
    save_type: str,
    template: dict[str, Any],
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """合并模板与覆盖项，供 build_tmp_worker_disp_save_body 使用。"""
    merged = {**dict(template or {}), **dict(overrides or {})}
    wno = (worker_no or merged.get("worker_no") or "").strip().upper()
    wid = (worker_id or merged.get("worker_id") or "").strip()
    if wno:
        merged["worker_no"] = wno
    if wid:
        merged["worker_id"] = wid
    merged["work_date"] = work_date.isoformat()
    merged["save_type"] = save_type if save_type in ("add", "update") else "add"
    return merged


def dispatch_form_cascade() -> dict[str, Any]:
    """补派遣表单级联关系（与 OTWS 后台一致，供前端按需拉取）。"""
    return {
        "chains": [
            {
                "field": "warehouse_code",
                "options_key": "warehouses",
                "requires": [],
                "reloads": ["wp_codes"],
            },
            {
                "field": "wp_code",
                "options_key": "wp_codes",
                "requires": ["warehouse_code"],
                "reloads": [
                    "work_groups",
                    "work_shifts",
                    "work_types",
                    "hr_suppliers",
                    "attend_schemes",
                ],
            },
            {
                "field": "work_group",
                "options_key": "work_groups",
                "requires": ["wp_code"],
                "reloads": [],
            },
            {
                "field": "work_shift_id",
                "options_key": "work_shifts",
                "requires": ["wp_code"],
                "reloads": [],
                "note": "班次按工作点 org_id 过滤（listShift）",
            },
            {
                "field": "work_type_code",
                "options_key": "work_types",
                "requires": ["warehouse_code", "wp_code"],
                "reloads": ["pricing_proposals"],
                "note": "工种取自当前工作点计价方案去重",
            },
            {
                "field": "hr_supplier_id",
                "options_key": "hr_suppliers",
                "requires": ["warehouse_code", "wp_code"],
                "reloads": ["pricing_proposals"],
                "note": "HR 供应商取自当前工作点计价方案去重",
            },
            {
                "field": "pricing_proposal_id",
                "options_key": "pricing_proposals",
                "requires": ["warehouse_code", "wp_code", "work_type_code", "hr_supplier_id"],
                "reloads": [],
            },
            {
                "field": "service_provider_id",
                "options_key": "service_providers",
                "requires": [],
                "reloads": [],
                "optional": True,
                "note": "模板已有则只读；缺失时单独拉取",
            },
            {
                "field": "attend_scheme_id",
                "options_key": "attend_schemes",
                "requires": ["wp_code"],
                "reloads": [],
            },
        ],
    }


def dispatch_form_sections() -> list[dict[str, Any]]:
    """补派遣弹窗表单结构（与 OTWS saveOrUpdate 字段对应）。"""
    return [
        {
            "title": "员工与日期",
            "fields": [
                {"key": "date", "label": "派遣日期", "required": True, "readonly": True},
                {
                    "key": "save_type",
                    "label": "操作类型",
                    "input": "select",
                    "options": [
                        {"value": "add", "label": "新增 (add)"},
                        {"value": "update", "label": "更新 (update)"},
                    ],
                },
                {"key": "worker_no", "label": "工号", "required": True, "readonly": True},
                {"key": "worker_name", "label": "姓名", "required": True},
                {"key": "worker_id", "label": "worker_id", "required": True, "hidden": True},
                {"key": "supplier_employee_number", "label": "供应商员工编号"},
            ],
        },
        {
            "title": "仓库",
            "fields": [
                {
                    "key": "warehouse_code",
                    "label": "仓库",
                    "required": True,
                    "input": "select",
                    "options_key": "warehouses",
                    "cascade": True,
                },
                {"key": "warehouse_name", "label": "仓库名称", "hidden": True},
            ],
        },
        {
            "title": "劳务公司",
            "fields": [
                {
                    "key": "service_provider_id",
                    "label": "劳务公司",
                    "required": True,
                    "input": "select",
                    "options_key": "service_providers",
                    "depends_on": [],
                    "load_when_empty": True,
                },
                {"key": "service_provider_name", "label": "劳务公司名称", "hidden": True},
                {"key": "service_provider_code", "label": "劳务公司编码", "hidden": True},
            ],
        },
        {
            "title": "岗位与组织",
            "fields": [
                {
                    "key": "wp_code",
                    "label": "工作点",
                    "required": True,
                    "input": "select",
                    "options_key": "wp_codes",
                    "depends_on": ["warehouse_code"],
                    "cascade": True,
                },
                {"key": "wp_code_name", "label": "工作点名称", "hidden": True},
                {
                    "key": "work_group",
                    "label": "工作组",
                    "required": True,
                    "input": "select",
                    "options_key": "work_groups",
                    "depends_on": ["wp_code"],
                },
                {"key": "work_group_name", "label": "工作组名称", "hidden": True},
            ],
        },
        {
            "title": "班次与考勤",
            "fields": [
                {
                    "key": "work_shift_id",
                    "label": "班次",
                    "required": True,
                    "input": "select",
                    "options_key": "work_shifts",
                    "depends_on": ["wp_code"],
                },
                {"key": "work_shift_name", "label": "班次名称", "hidden": True},
                {
                    "key": "attend_scheme_id",
                    "label": "考勤方案",
                    "required": True,
                    "input": "select",
                    "options_key": "attend_schemes",
                    "depends_on": ["wp_code"],
                },
                {"key": "attend_scheme_name", "label": "考勤方案名称", "hidden": True},
            ],
        },
        {
            "title": "计价与 HR",
            "fields": [
                {
                    "key": "work_type_code",
                    "label": "工种",
                    "required": True,
                    "input": "select",
                    "options_key": "work_types",
                    "depends_on": ["warehouse_code", "wp_code"],
                    "cascade": True,
                },
                {"key": "work_type_name", "label": "工种名称", "hidden": True},
                {
                    "key": "hr_supplier_id",
                    "label": "HR 供应商",
                    "required": True,
                    "input": "select",
                    "options_key": "hr_suppliers",
                    "depends_on": ["warehouse_code", "wp_code"],
                    "cascade": True,
                },
                {"key": "hr_supplier_name", "label": "HR 供应商名称", "hidden": True},
                {
                    "key": "pricing_proposal_id",
                    "label": "计价方案",
                    "required": True,
                    "input": "select",
                    "options_key": "pricing_proposals",
                    "depends_on": ["warehouse_code", "wp_code", "work_type_code", "hr_supplier_id"],
                },
                {"key": "pricing_proposal_name", "label": "计价方案名称", "hidden": True},
            ],
        },
        {
            "title": "有效期",
            "fields": [
                {"key": "effective_date", "label": "生效日期"},
                {"key": "invalid_date", "label": "失效日期"},
                {
                    "key": "use_status",
                    "label": "状态",
                    "input": "select",
                    "options": [
                        {"value": "ENABLE", "label": "启用 (ENABLE)"},
                        {"value": "DISABLE", "label": "停用 (DISABLE)"},
                    ],
                },
            ],
        },
    ]


def dispatch_save_field_docs() -> dict[str, str]:
    """saveOrUpdate 请求体字段说明（与浏览器 curl 一致）。"""
    return {
        "worker_no": "临时工工号，如 WE021036",
        "worker_name": "姓名",
        "worker_id_set": "门户 worker_id 数组，通常 1 个",
        "warehouse_code": "仓库编码，如 8",
        "warehouse_name": "仓库名称",
        "service_provider_id": "劳务公司 ID",
        "service_provider_name": "劳务公司名称",
        "service_provider_code": "劳务公司编码，如 S000083",
        "supplier_employee_number": "供应商员工编号",
        "date": "派遣日期 YYYY-MM-DD（与 effective/invalid 同日）",
        "wp_code": "工作点 ID",
        "work_group": "工作组 ID",
        "work_shift_id": "班次 ID",
        "attend_scheme_id": "考勤方案 ID",
        "work_type_code": "工种 ID",
        "pricing_proposal_id": "计价方案 ID",
        "hr_supplier_id": "HR 供应商 ID",
        "effective_date": "生效日",
        "invalid_date": "失效日",
        "use_status": "ENABLE / DISABLE",
        "type": "add 新增派遣日 / update 更新已有明细",
        "full_worker_name": "展示用：姓名(工号)",
        "full_service_provider_name": "展示用：公司名(编码)",
    }
