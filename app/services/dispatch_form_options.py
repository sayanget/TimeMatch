"""OTWS 补派遣表单下拉选项（级联按需拉取，不全量列出）。"""

from __future__ import annotations

import re
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.adapters.otws_client import OtwsClient, OtwsClientError
from app.config import get_settings
from app.services.otws_options_cache import cache_get, cache_set

_CODE_SUFFIX_RE = re.compile(r"\(([^)]+)\)\s*$")

OPTION_KEYS = (
    "warehouses",
    "wp_codes",
    "work_groups",
    "work_shifts",
    "service_providers",
    "attend_schemes",
    "work_types",
    "pricing_proposals",
    "hr_suppliers",
)


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() == "null":
        return None
    return text


def _label_option(
    value: Any,
    label: str,
    *,
    sync: dict[str, str] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {"value": str(value), "label": label}
    if sync:
        out["sync"] = sync
    return out


def _org_options(rows: list[dict[str, Any]], *, sync_name_key: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        oid = _clean(row.get("id") or row.get("org_id"))
        name = _clean(row.get("org_name"))
        if not oid or oid in seen:
            continue
        seen.add(oid)
        sync: dict[str, str] = {}
        if name:
            sync[sync_name_key] = name
        label = f"{name} ({oid})" if name else oid
        out.append(_label_option(oid, label, sync=sync or None))
    return out


def _id_name_options(
    rows: list[dict[str, Any]],
    *,
    id_key: str = "id",
    name_key: str = "name",
    sync_name_key: str | None = None,
    code_key: str | None = None,
    sync_code_key: str | None = None,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        oid = _clean(row.get(id_key))
        name = _clean(row.get(name_key))
        code = _clean(row.get(code_key)) if code_key else None
        if not oid or oid in seen:
            continue
        seen.add(oid)
        sync: dict[str, str] = {}
        if sync_name_key and name:
            sync[sync_name_key] = name
        if sync_code_key and code:
            sync[sync_code_key] = code
        if name and code:
            label = f"{name} ({code})"
        elif name:
            label = f"{name} ({oid})"
        else:
            label = oid
        out.append(_label_option(oid, label, sync=sync or None))
    return out


def _map_key_options(
    rows: list[dict[str, Any]],
    *,
    sync_name_key: str,
    id_key: str = "map_key",
    name_key: str = "val",
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        oid = _clean(row.get(id_key))
        name = _clean(row.get(name_key))
        if not oid or oid in seen:
            continue
        seen.add(oid)
        sync = {sync_name_key: name} if name else None
        label = f"{name} ({oid})" if name else oid
        out.append(_label_option(oid, label, sync=sync))
    return out


def _service_provider_label_options(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        oid = _clean(row.get("map_key"))
        val = _clean(row.get("val"))
        if not oid or oid in seen:
            continue
        seen.add(oid)
        code = None
        if val:
            m = _CODE_SUFFIX_RE.search(val)
            if m:
                code = m.group(1).strip()
        name = val
        if val and code:
            name = val[: val.rfind(f"({code}")].strip("（）() ")
        sync: dict[str, str] = {}
        if name:
            sync["service_provider_name"] = name
        if code:
            sync["service_provider_code"] = code
        label = val or oid
        out.append(_label_option(oid, label, sync=sync or None))
    return out


def _unwrap_list(payload: dict[str, Any]) -> list[dict[str, Any]]:
    data = payload.get("data")
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    if isinstance(data, dict):
        lst = data.get("list")
        if isinstance(lst, list):
            return [r for r in lst if isinstance(r, dict)]
    return []


def _derive_work_types_from_pricing(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        oid = _clean(row.get("work_type_code"))
        if not oid or oid in seen:
            continue
        seen.add(oid)
        name = _clean(row.get("work_type_name") or row.get("work_type"))
        sync = {"work_type_name": name} if name else None
        label = f"{name} ({oid})" if name else oid
        out.append(_label_option(oid, label, sync=sync))
    return out


def _derive_hr_suppliers_from_pricing(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        oid = _clean(row.get("hr_supplier_id"))
        if not oid or oid in seen:
            continue
        seen.add(oid)
        name = _clean(row.get("hr_supplier_name"))
        sync = {"hr_supplier_name": name} if name else None
        label = f"{name} ({oid})" if name else oid
        out.append(_label_option(oid, label, sync=sync))
    return out


def infer_dispatch_option_fields(
    *,
    warehouse_code: str = "",
    wp_code: str = "",
    work_type_code: str = "",
    hr_supplier_id: str = "",
    service_provider_id: str = "",
    need_service_provider: bool = False,
) -> list[str]:
    """根据当前表单上下文推断应拉取的下拉项（不全量）。"""
    wh = _clean(warehouse_code)
    wp = _clean(wp_code)
    wt = _clean(work_type_code)
    hr = _clean(hr_supplier_id)

    fields: list[str] = ["warehouses"]
    if wh:
        fields.append("wp_codes")
    if wh and wp:
        fields.extend(
            [
                "work_groups",
                "work_shifts",
                "work_types",
                "hr_suppliers",
                "attend_schemes",
            ]
        )
    if wh and wp and wt and hr:
        fields.append("pricing_proposals")
    if need_service_provider and not _clean(service_provider_id):
        fields.append("service_providers")
    return fields


def fetch_dispatch_form_options(
    client: OtwsClient,
    *,
    warehouse_code: str = "",
    wp_code: str = "",
    work_type_code: str = "",
    hr_supplier_id: str = "",
    service_provider_id: str = "",
    fields: list[str] | None = None,
    need_service_provider: bool = False,
    db: Session | None = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """
    级联拉取补派遣下拉选项。

    - 未传 fields 时按 warehouse / wp / 工种 / HR 上下文自动推断，避免一次拉全量。
    - 工种、HR 供应商由当前工作点下的计价方案去重得出（与 OTWS 后台关联一致）。
    - 班次用 listShift(org_id=wp_code) 过滤，不用全仓库 164 条。
    """
    settings = get_settings()
    wh = _clean(warehouse_code) or _clean(settings.otws_default_warehouse_code) or ""
    wp = _clean(wp_code) or ""
    wt = _clean(work_type_code) or ""
    hr = _clean(hr_supplier_id) or ""
    sp = _clean(service_provider_id) or ""

    requested = list(
        fields
        if fields
        else infer_dispatch_option_fields(
            warehouse_code=wh,
            wp_code=wp,
            work_type_code=wt,
            hr_supplier_id=hr,
            service_provider_id=sp,
            need_service_provider=need_service_provider,
        )
    )
    requested_set = {f for f in requested if f in OPTION_KEYS}

    options: dict[str, list[dict[str, Any]]] = {k: [] for k in OPTION_KEYS}
    errors: dict[str, str] = {}
    cache_hits: list[str] = []
    cache_misses: list[str] = []
    pricing_ctx_rows: list[dict[str, Any]] | None = None

    def _cache_key(name: str) -> str:
        if name == "wp_codes":
            return f"dispatch:{name}:wh={wh or '-'}"
        if name == "work_groups":
            return f"dispatch:{name}:wp={wp or '-'}"
        if name == "work_shifts":
            return f"dispatch:{name}:wp={wp or '-'}:wh={wh or '-'}"
        if name == "pricing_ctx":
            return f"dispatch:pricing_ctx:wh={wh or '-'}:wp={wp or '-'}"
        if name == "work_types":
            return f"dispatch:{name}:wh={wh or '-'}:wp={wp or '-'}"
        if name == "hr_suppliers":
            return f"dispatch:{name}:wh={wh or '-'}:wp={wp or '-'}"
        if name == "pricing_proposals":
            return (
                f"dispatch:{name}:wh={wh or '-'}:wp={wp or '-'}:"
                f"wt={wt or '-'}:hr={hr or '-'}"
            )
        return f"dispatch:{name}"

    def _cached(name: str, fetcher: Callable[[], list[dict[str, Any]]]) -> list[dict[str, Any]]:
        key = _cache_key(name)
        if db and not refresh:
            hit = cache_get(db, key)
            if hit is not None:
                cache_hits.append(name)
                return hit
        try:
            data = fetcher()
        except OtwsClientError as exc:
            errors[name] = str(exc)
            return []
        if db and data:
            cache_set(db, key, data)
        if data:
            cache_misses.append(name)
        return data

    def _pricing_rows() -> list[dict[str, Any]]:
        nonlocal pricing_ctx_rows
        if pricing_ctx_rows is not None:
            return pricing_ctx_rows
        if not (wh and wp):
            pricing_ctx_rows = []
            return pricing_ctx_rows

        def _fetch() -> list[dict[str, Any]]:
            return client.fetch_pricing_proposal_list(warehouse_code=wh, wp_code=wp)

        pricing_ctx_rows = _cached("pricing_ctx", _fetch)
        return pricing_ctx_rows

    if "warehouses" in requested_set:
        def _fetch_warehouses() -> list[dict[str, Any]]:
            rows = _unwrap_list(client.fetch_user_warehouse_codes())
            return _org_options(rows, sync_name_key="warehouse_name")

        options["warehouses"] = _cached("warehouses", _fetch_warehouses)
        if not wh and options["warehouses"]:
            wh = options["warehouses"][0]["value"]

    if "wp_codes" in requested_set and wh:
        def _fetch_wp_codes() -> list[dict[str, Any]]:
            rows = _unwrap_list(
                client.fetch_user_wp_codes(parent_org_id=wh, warehouse_code=wh)
            )
            return _org_options(rows, sync_name_key="wp_code_name")

        options["wp_codes"] = _cached("wp_codes", _fetch_wp_codes)
        if not wp and options["wp_codes"]:
            wp = options["wp_codes"][0]["value"]

    # 工作点确定后（含自动选中首个），一并拉取下级关联项
    wp_chain = (
        "work_groups",
        "work_shifts",
        "attend_schemes",
        "work_types",
        "hr_suppliers",
    )
    if wp and wh:
        for name in wp_chain:
            if name in requested_set or "wp_codes" in requested_set:
                requested_set.add(name)
        if wt and hr:
            requested_set.add("pricing_proposals")

    if "work_groups" in requested_set and wp:
        def _fetch_work_groups() -> list[dict[str, Any]]:
            rows = _unwrap_list(
                client.fetch_user_work_groups(parent_org_id=wp, wp_code=wp)
            )
            return _org_options(rows, sync_name_key="work_group_name")

        options["work_groups"] = _cached("work_groups", _fetch_work_groups)

    if "work_shifts" in requested_set and wp:
        def _fetch_work_shifts() -> list[dict[str, Any]]:
            rows = client.fetch_work_shift_list_shift(org_id=wp, wp_code=wp, warehouse_code=wh)
            if not rows:
                rows = client.fetch_work_shift_list_new(warehouse_code=wh)
            return _id_name_options(rows, sync_name_key="work_shift_name")

        options["work_shifts"] = _cached("work_shifts", _fetch_work_shifts)

    if "attend_schemes" in requested_set and wp:
        def _fetch_attend_schemes() -> list[dict[str, Any]]:
            rows = client.fetch_attend_scheme_list()
            return _id_name_options(rows, sync_name_key="attend_scheme_name")

        options["attend_schemes"] = _cached("attend_schemes", _fetch_attend_schemes)

    if "work_types" in requested_set and wh and wp:
        options["work_types"] = _cached("work_types", lambda: _derive_work_types_from_pricing(_pricing_rows()))

    if "hr_suppliers" in requested_set and wh and wp:
        options["hr_suppliers"] = _cached(
            "hr_suppliers", lambda: _derive_hr_suppliers_from_pricing(_pricing_rows())
        )

    if "pricing_proposals" in requested_set and wh and wp and wt and hr:
        def _fetch_pricing() -> list[dict[str, Any]]:
            rows = client.fetch_pricing_proposal_list(
                warehouse_code=wh,
                wp_code=wp,
                work_type_code=wt,
                hr_supplier_id=hr,
            )
            return _id_name_options(rows, sync_name_key="pricing_proposal_name")

        options["pricing_proposals"] = _cached("pricing_proposals", _fetch_pricing)

    if "service_providers" in requested_set:
        def _fetch_service_providers() -> list[dict[str, Any]]:
            rows = _unwrap_list(client.fetch_service_provider_labels())
            if rows:
                return _service_provider_label_options(rows)
            page_rows = client.fetch_service_provider_page(page_size=200)
            return _id_name_options(
                page_rows,
                sync_name_key="service_provider_name",
                code_key="code",
                sync_code_key="service_provider_code",
            )

        options["service_providers"] = _cached("service_providers", _fetch_service_providers)

    fetched = {k: options[k] for k in OPTION_KEYS if options.get(k)}
    return {
        "options": fetched,
        "requested_fields": sorted(requested_set),
        "context": {
            "warehouse_code": wh or None,
            "wp_code": wp or None,
            "work_type_code": wt or None,
            "hr_supplier_id": hr or None,
            "service_provider_id": sp or None,
        },
        "errors": errors,
        "cache_hits": cache_hits,
        "cache_misses": cache_misses,
        "from_cache": bool(cache_hits) and not cache_misses,
    }
