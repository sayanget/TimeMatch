"""ZKTeco / iclock original_records HTTP client."""

from __future__ import annotations

import time
from datetime import date, datetime  # noqa: TC003 — used in type hints and runtime
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from loguru import logger

from app.config import get_settings


class ZkecoClientError(Exception):
    pass


@dataclass
class ZkecoDepartment:
    """Flattened department node from getDeptData tree."""

    dept_id: int
    name: str
    code: str
    parent_id: int | None
    path: str
    is_parent: bool


class ZkecoClient:
    """Calls /iclock/report/original_records/ with session cookies."""

    def __init__(self) -> None:
        s = get_settings()
        self.base_url = s.zkeco_base_url.rstrip("/")
        self.session_id = s.zkeco_session_id
        self.csrf_token = s.zkeco_csrf_token
        self.extra_cookie = s.zkeco_extra_cookie
        self.timeout = s.zkeco_request_timeout

    def _cookie_header(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
        pin: str | None = None,
    ) -> str:
        parts = []
        if self.session_id:
            parts.append(f"sessionid={self.session_id}")
        if self.csrf_token:
            parts.append(f"csrftoken={self.csrf_token}")
        settings = get_settings()
        if settings.zkeco_dept_ids and "dept_ids=" not in (self.extra_cookie or ""):
            parts.append(f"dept_ids={settings.zkeco_dept_ids}")
        if start_date and "ComeTime=" not in (self.extra_cookie or ""):
            parts.append(f"ComeTime={start_date.isoformat()}")
        if end_date and "EndDate=" not in (self.extra_cookie or ""):
            parts.append(f"EndDate={end_date.isoformat()}")
        if (
            pin
            and start_date
            and end_date
            and "search_urlstrtab_iclock_reports=" not in (self.extra_cookie or "")
        ):
            path = (
                f"/iclock/report/original_records/"
                f"?startDate={start_date.isoformat()}&endDate={end_date.isoformat()}&q={quote(pin.strip())}"
            )
            parts.append(f"search_urlstrtab_iclock_reports={quote(path, safe='')}")
        if self.extra_cookie:
            parts.append(self.extra_cookie.strip().rstrip(";"))
        return "; ".join(parts)

    def _original_records_url_params(
        self,
        *,
        pin: str,
        start_date: date,
        end_date: date,
    ) -> dict[str, str]:
        """与浏览器预览一致：startDate、endDate、q、stamp 在 URL 上。"""
        return {
            "startDate": start_date.isoformat(),
            "endDate": end_date.isoformat(),
            "q": pin.strip(),
            "stamp": str(int(time.time())),
        }

    def _original_records_jqgrid_body(self, *, page: int, rows: int) -> dict[str, str]:
        """POST body：_search / nd / rows / page / sidx / sord（与 jqGrid 一致）。"""
        settings = get_settings()
        return {
            "_search": "false",
            "nd": str(int(time.time() * 1000)),
            "rows": str(rows),
            "page": str(page),
            "sidx": settings.zkeco_original_records_sidx,
            "sord": "asc",
        }

    def _report_query_params(
        self,
        *,
        pin: str | None,
        start_date: date,
        end_date: date,
    ) -> dict[str, str]:
        """部门树报表等仍用 deptIDs；original_records 预览走 _original_records_url_params。"""
        settings = get_settings()
        params: dict[str, str] = {
            "startDate": start_date.isoformat(),
            "endDate": end_date.isoformat(),
            "isContainChild": "1" if settings.zkeco_dept_contain_children else "0",
        }
        if settings.zkeco_dept_ids:
            params["deptIDs"] = settings.zkeco_dept_ids
        if pin:
            params["q"] = pin.strip()
        return params

    def _headers(
        self,
        *,
        referer: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        pin: str | None = None,
        form_post: bool = False,
    ) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": referer or f"{self.base_url}/iclock/imanager",
        }
        if form_post:
            headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        if self.csrf_token:
            headers["X-CSRFToken"] = self.csrf_token
        cookie = self._cookie_header(start_date=start_date, end_date=end_date, pin=pin)
        if cookie:
            headers["Cookie"] = cookie
        return headers

    def _request_json(
        self,
        method: str,
        url: str,
        *,
        params: dict | None = None,
        data: dict | None = None,
        referer: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        pin: str | None = None,
        form_post: bool = False,
    ) -> Any:
        if not self.session_id:
            raise ZkecoClientError("未配置 ZKECO_SESSION_ID，请在 .env 中填写考勤机 Cookie 的 sessionid")

        headers = self._headers(
            referer=referer,
            start_date=start_date,
            end_date=end_date,
            pin=pin,
            form_post=form_post or bool(data),
        )
        with httpx.Client(timeout=self.timeout, follow_redirects=True) as client:
            resp = client.request(method, url, params=params, data=data, headers=headers)
            if resp.status_code == 401 or "login" in resp.url.path.lower():
                raise ZkecoClientError(
                    "考勤机会话已失效，请重新登录 oehr-zkeco 并在 .env 更新 ZKECO_SESSION_ID（Cookie 中的 sessionid）"
                )
            resp.raise_for_status()
            text = resp.text.strip()
            if text.startswith("<") or text.startswith("<!"):
                raise ZkecoClientError("考勤机返回 HTML 而非 JSON，请检查 ZKECO_SESSION_ID / ZKECO_CSRF_TOKEN 是否正确")
            try:
                return resp.json()
            except Exception as exc:
                raise ZkecoClientError(f"invalid JSON response: {text[:200]}") from exc

    def fetch_original_records_meta(
        self,
        *,
        pin: str,
        start_date: date,
        end_date: date | None = None,
    ) -> dict[str, Any]:
        """GET with title=1 — column definitions only (your curl returns this)."""
        end = end_date or start_date
        params = self._original_records_url_params(pin=pin, start_date=start_date, end_date=end)
        params["title"] = "1"
        url = f"{self.base_url}/iclock/report/original_records/"
        payload = self._request_json(
            "GET",
            url,
            params=params,
            referer=f"{self.base_url}/iclock/imanager",
            start_date=start_date,
            end_date=end,
            pin=pin,
        )
        if not isinstance(payload, dict):
            raise ZkecoClientError("unexpected colModel payload")
        return payload

    def fetch_original_records(
        self,
        *,
        pin: str,
        start_date: date,
        end_date: date | None = None,
        page: int = 1,
        rows: int = 500,
    ) -> dict[str, Any]:
        """POST jqGrid — 与浏览器 original_records 预览 curl 一致。"""
        end = end_date or start_date
        url = f"{self.base_url}/iclock/report/original_records/"
        query = self._original_records_url_params(pin=pin, start_date=start_date, end_date=end)
        data = self._original_records_jqgrid_body(page=page, rows=rows)
        logger.info(
            "ZKTeco original_records pin={} {}..{} page={} (browser-style URL+q, jqGrid body)",
            pin,
            query["startDate"],
            query["endDate"],
            page,
        )
        payload = self._request_json(
            "POST",
            url,
            params=query,
            data=data,
            referer=f"{self.base_url}/iclock/imanager",
            start_date=start_date,
            end_date=end,
            pin=pin,
            form_post=True,
        )
        if not isinstance(payload, dict):
            raise ZkecoClientError("unexpected original_records payload")
        return payload

    def fetch_pivot_row_for_pin(
        self,
        *,
        pin: str,
        start_date: date,
        end_date: date | None = None,
        rows_per_page: int = 200,
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """按 PIN 拉取 pivot 行；deptIDs+q 在 URL 上时通常一页即可。"""
        end = end_date or start_date
        pin_u = pin.strip().upper()
        last_payload: dict[str, Any] = {}
        page = 1
        max_pages = max(1, get_settings().zkeco_max_pages)

        while page <= max_pages:
            payload = self.fetch_original_records(
                pin=pin,
                start_date=start_date,
                end_date=end,
                page=page,
                rows=rows_per_page,
            )
            last_payload = payload
            batch = extract_rows(payload)
            row = find_pivot_row(batch, pin)
            if row:
                return row, payload

            total_pages = int(payload.get("total") or 1)
            if page >= total_pages:
                break
            page += 1

        logger.warning("ZKTeco: PIN {} not found in {} page(s)", pin_u, page)
        return None, last_payload

    def _transactions_query_params(self, *, pin: str | None) -> dict[str, str]:
        """流水接口 URL 上只用部门/人员筛选，日期走 POST 的 TTime__gte/lt。"""
        settings = get_settings()
        params: dict[str, str] = {
            "isContainChild": "1" if settings.zkeco_dept_contain_children else "0",
        }
        if settings.zkeco_dept_ids:
            params["deptIDs"] = settings.zkeco_dept_ids
        if pin:
            params["q"] = pin.strip()
        return params

    def fetch_transactions(
        self,
        *,
        pin: str,
        start_date: date,
        end_date: date,
        page: int = 1,
        rows: int = 200,
    ) -> dict[str, Any]:
        """POST /iclock/data/transactions/ — raw punch stream (TTime per row)."""
        url = f"{self.base_url}/iclock/data/transactions/"
        query = self._transactions_query_params(pin=pin)
        data = {
            **query,
            "mod_name": "att",
            "TTime__gte": start_date.isoformat(),
            "TTime__lt": end_date.isoformat(),
            "UserID__DelTag__lt": "1",
            "page": str(page),
            "rows": str(rows),
            "sidx": "TTime",
            "sord": "asc",
        }
        headers = self._headers(
            referer=f"{self.base_url}/iclock/data/transactions/",
            start_date=start_date,
            end_date=end_date,
        )
        if not self.session_id:
            raise ZkecoClientError("未配置 ZKECO_SESSION_ID，请在 .env 中填写考勤机 Cookie 的 sessionid")
        with httpx.Client(timeout=self.timeout, follow_redirects=True) as client:
            resp = client.post(url, params=query, data=data, headers=headers)
            if resp.status_code == 401 or "login" in resp.url.path.lower():
                raise ZkecoClientError(
                    "考勤机会话已失效，请重新登录 oehr-zkeco 并在 .env 更新 ZKECO_SESSION_ID（Cookie 中的 sessionid）"
                )
            resp.raise_for_status()
            try:
                payload = resp.json()
            except Exception as exc:
                raise ZkecoClientError(f"invalid JSON: {resp.text[:200]}") from exc
        if not isinstance(payload, dict):
            raise ZkecoClientError("unexpected transactions payload")
        return payload

    def fetch_department_tree(
        self,
        *,
        func: str = "department",
        page: str = "tab_iclock_employee",
    ) -> list[dict[str, Any]]:
        """POST /iclock/att/getDeptData/ — org tree for employee filter (dept_ids)."""
        if not self.session_id:
            raise ZkecoClientError("未配置 ZKECO_SESSION_ID，请在 .env 中填写考勤机 Cookie 的 sessionid")

        url = f"{self.base_url}/iclock/att/getDeptData/"
        params = {"func": func, "page": page}
        headers = self._headers()
        headers["Accept"] = "text/plain, */*; q=0.01"
        headers["Content-Type"] = "application/x-www-form-urlencoded"

        with httpx.Client(timeout=self.timeout, follow_redirects=True) as client:
            resp = client.post(url, params=params, headers=headers, content=b"")
            if resp.status_code == 401 or "login" in resp.url.path.lower():
                raise ZkecoClientError(
                    "考勤机会话已失效，请重新登录 oehr-zkeco 并在 .env 更新 ZKECO_SESSION_ID（Cookie 中的 sessionid）"
                )
            resp.raise_for_status()
            try:
                data = resp.json()
            except Exception as exc:
                raise ZkecoClientError(f"invalid JSON: {resp.text[:200]}") from exc

        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            for key in ("data", "rows", "children"):
                if isinstance(data.get(key), list):
                    return data[key]
        raise ZkecoClientError(f"unexpected department payload type: {type(data)}")


def flatten_departments(
    nodes: list[dict[str, Any]],
    *,
    parent_path: str = "",
    parent_id: int | None = None,
) -> list[ZkecoDepartment]:
    """Walk nested children[] into a flat list with breadcrumb path."""
    out: list[ZkecoDepartment] = []
    for node in nodes:
        dept_id = int(node["id"])
        name = str(node.get("name", ""))
        code = str(node.get("value", ""))
        path = f"{parent_path}/{name}" if parent_path else name
        out.append(
            ZkecoDepartment(
                dept_id=dept_id,
                name=name,
                code=code,
                parent_id=parent_id,
                path=path,
                is_parent=bool(node.get("isParent")),
            )
        )
        children = node.get("children") or []
        if isinstance(children, list) and children:
            out.extend(
                flatten_departments(children, parent_path=path, parent_id=dept_id)
            )
    return out


def find_department(depts: list[ZkecoDepartment], dept_id: int) -> ZkecoDepartment | None:
    return next((d for d in depts if d.dept_id == dept_id), None)


def extract_rows(payload: Any) -> list[dict[str, Any]]:
    if payload is None:
        return []
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if not isinstance(payload, dict):
        return []

    for key in ("data", "rows", "aaData", "results", "Records", "record", "list"):
        val = payload.get(key)
        if isinstance(val, list):
            return [r for r in val if isinstance(r, dict)]
        if isinstance(val, dict):
            nested = val.get("rows") or val.get("data")
            if isinstance(nested, list):
                return [r for r in nested if isinstance(r, dict)]

    # DataTables: might be list of lists with column defs elsewhere — skip for now
    return []


def _row_get(row: dict[str, Any], *keys: str) -> Any:
    lower = {str(k).lower(): v for k, v in row.items()}
    for key in keys:
        if key.lower() in lower and lower[key.lower()] not in (None, ""):
            return lower[key.lower()]
    return None


def parse_punch_time(value: Any, tz: ZoneInfo) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        # Unix seconds or ms
        ts = float(value)
        if ts > 1e12:
            ts /= 1000
        return datetime.fromtimestamp(ts, tz=tz)
    text = str(value).strip()
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d %H:%M:%S",
        "%m/%d/%Y %H:%M:%S",
    ):
        try:
            naive = datetime.strptime(text[:19], fmt)
            return naive.replace(tzinfo=tz)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(tz)
    except ValueError:
        logger.warning("Unparsed punch time: {}", value)
        return None


def _parse_pivot_day_cell(value: str, base_date: date, tz: ZoneInfo) -> list[datetime]:
    """Parse cell like ' 01:45 16:21 20:23 20:40' into datetimes on base_date."""
    import re

    times: list[datetime] = []
    for token in re.split(r"\s+", str(value).strip()):
        if not token or token in ("-", "—"):
            continue
        for fmt in ("%H:%M:%S", "%H:%M"):
            try:
                t = datetime.strptime(token, fmt).time()
                times.append(datetime.combine(base_date, t, tzinfo=tz))
                break
            except ValueError:
                continue
    return times


def pivot_row_to_events(
    row: dict[str, Any],
    *,
    pin: str,
    year: int,
    tz: ZoneInfo,
) -> list[tuple[datetime, str | None]]:
    """Parse original_records pivot row (columns 5-24, 5-25, …) into punch datetimes."""
    import re
    from datetime import date as date_cls

    row_pin = str(_row_get(row, "PIN", "pin") or pin).strip()
    if row_pin.upper() != str(pin).strip().upper():
        return []
    name = _row_get(row, "EName", "ename", "Name", "name")
    events: list[tuple[datetime, str | None]] = []
    for key, val in row.items():
        if not isinstance(key, str) or not re.match(r"^\d{1,2}-\d{1,2}$", key):
            continue
        if val in (None, "", "None"):
            continue
        month_s, day_s = key.split("-", 1)
        base_date = date_cls(year, int(month_s), int(day_s))
        for dt in _parse_pivot_day_cell(str(val), base_date, tz):
            events.append((dt, str(name) if name else None))
    events.sort(key=lambda x: x[0])
    return events


def find_pivot_row(rows: list[dict[str, Any]], pin: str) -> dict[str, Any] | None:
    pin_u = pin.strip().upper()
    for row in rows:
        if str(row.get("PIN", "")).strip().upper() == pin_u:
            return row
    return rows[0] if len(rows) == 1 else None


def _pivot_column_date(day_key: str, start_date: date, end_date: date) -> date | None:
    """将列名 M-D 转为具体日期（与查询区间同年，必要时用 end_date 的年份）。"""
    import re
    from datetime import date as date_cls

    if not re.match(r"^\d{1,2}-\d{1,2}$", day_key):
        return None
    month_s, day_s = day_key.split("-", 1)
    month, day = int(month_s), int(day_s)
    for year in (start_date.year, end_date.year):
        try:
            cal = date_cls(year, month, day)
        except ValueError:
            continue
        if start_date <= cal <= end_date:
            return cal
    try:
        return date_cls(start_date.year, month, day)
    except ValueError:
        return None


def pivot_row_to_parsed_cells(
    row: dict[str, Any] | None,
    *,
    pin: str,
    start_date: date,
    end_date: date,
    tz: ZoneInfo,
    cutoff_hour: int = 6,
    cutoff_enabled: bool = True,
) -> list[dict[str, Any]]:
    """解析 original_records 预览行 → [{day_key, raw, punches:[{clock, work_date}]}]。"""
    if not row:
        return []
    from app.core.workday import assign_work_date

    out: list[dict[str, Any]] = []
    for key, val in row.items():
        if not isinstance(key, str):
            continue
        calendar = _pivot_column_date(key, start_date, end_date)
        if calendar is None:
            continue
        if val in (None, "", "None") or not str(val).strip():
            continue
        punches: list[dict[str, str]] = []
        for dt in _parse_pivot_day_cell(str(val), calendar, tz):
            punches.append(
                {
                    "clock": dt.isoformat(),
                    "work_date": str(
                        assign_work_date(
                            dt,
                            tz,
                            cutoff_hour=cutoff_hour,
                            enabled=cutoff_enabled,
                        )
                    ),
                }
            )
        out.append({"day_key": key, "raw": str(val).strip(), "punches": punches})
    out.sort(
        key=lambda c: _pivot_column_date(c["day_key"], start_date, end_date) or start_date
    )
    return out


def rows_to_punch_events(
    rows: list[dict[str, Any]],
    *,
    pin: str,
    tz: ZoneInfo,
) -> list[tuple[datetime, str | None]]:
    """Return sorted (punch_time, employee_name) from raw rows."""
    events: list[tuple[datetime, str | None]] = []
    for row in rows:
        row_pin = _row_get(row, "PIN", "pin", "BadgeNumber", "badgenumber", "EmpCode", "emp_code") or pin
        if str(row_pin).strip().upper() != str(pin).strip().upper():
            continue
        name = _row_get(row, "EName", "ename", "Name", "name", "EmpName", "emp_name")
        t = parse_punch_time(
            _row_get(row, "TTime", "ttime", "punch_time", "time", "checktime", "CheckTime", "clock_time"),
            tz,
        )
        if t:
            events.append((t, str(name) if name else None))
    events.sort(key=lambda x: x[0])
    return events
