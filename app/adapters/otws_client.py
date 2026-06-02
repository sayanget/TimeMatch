"""OTWS 门户考勤 API（/api/v2/attendance/page）。"""

from __future__ import annotations

import threading
import time as time_module
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

import httpx
from loguru import logger

from app.config import get_settings

# 批量对比等多线程场景下，OTWS 对同一 Token 的并发 POST 易返回 403
_OTWS_HTTP_LOCK = threading.Lock()
_last_otws_request_monotonic: float = 0.0


class OtwsClientError(Exception):
    pass


def _parse_portal_datetime(value: str | None, tz: ZoneInfo) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        if "T" in text:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        else:
            dt = datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S")
        if dt.tzinfo is None:
            return dt.replace(tzinfo=tz)
        return dt.astimezone(tz)
    except ValueError:
        return None


def _combine_date_time(work_date: date, time_text: str | None, tz: ZoneInfo) -> datetime | None:
    if not time_text:
        return None
    text = str(time_text).strip()
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            t = datetime.strptime(text, fmt).time()
            return datetime.combine(work_date, t, tzinfo=tz)
        except ValueError:
            continue
    return None


def parse_attendance_row(item: dict[str, Any], tz: ZoneInfo) -> dict[str, Any]:
    """将门户 list 单项解析为统一结构（供 PortalShiftRecord / 预览使用）。"""
    work_date = date.fromisoformat(str(item["attend_date"]))
    shift_start = _parse_portal_datetime(item.get("cal_on_work_time"), tz)
    shift_end = _parse_portal_datetime(item.get("cal_off_work_time"), tz)
    if not shift_start:
        shift_start = _combine_date_time(work_date, item.get("on_work_time"), tz)
    if not shift_end:
        off = _combine_date_time(work_date, item.get("off_work_time"), tz)
        if off and shift_start and off <= shift_start:
            from datetime import timedelta

            off = off + timedelta(days=1)
        shift_end = off

    workh = item.get("workh")
    if workh is None:
        workh = item.get("attendance_durationh")
    plan_hours = Decimal(str(workh if workh is not None else "0"))

    return {
        "portal_attendance_id": str(item.get("id", "")),
        "portal_person_id": str(item.get("worker_id", "")),
        "worker_no": item.get("worker_no"),
        "employee_name": item.get("worker_name") or "",
        "vendor_id": str(item.get("hr_supplier_id") or item.get("hr_supplier_code") or "UNKNOWN"),
        "vendor_name": item.get("hr_supplier_name"),
        "work_date": work_date.isoformat(),
        "shift_start": shift_start.isoformat() if shift_start else None,
        "shift_end": shift_end.isoformat() if shift_end else None,
        "plan_hours": str(plan_hours),
        "on_work_time": item.get("on_work_time"),
        "off_work_time": item.get("off_work_time"),
        "on_work_time_recheck_in": item.get("on_work_time_recheck_in"),
        "off_work_time_recheck_in": item.get("off_work_time_recheck_in"),
        "cal_on_work_time": item.get("cal_on_work_time"),
        "cal_off_work_time": item.get("cal_off_work_time"),
        "re_check_in_count": item.get("re_check_in_count"),
        "work_shift_name": item.get("work_shift_name"),
        "work_shift_on_work_time": item.get("work_shift_on_work_time"),
        "work_shift_off_work_time": item.get("work_shift_off_work_time"),
        "attend_status": item.get("attend_status"),
        "confirm_status": item.get("confirm_status"),
        "abnormal_cause": item.get("abnormal_cause"),
        "attendance_durationh": item.get("attendance_durationh"),
        "address": item.get("address"),
        "schedule_type_name": item.get("schedule_type_name"),
        "raw": item,
    }


class OtwsClient:
    def __init__(self) -> None:
        s = get_settings()
        self.base_url = s.otws_base_url.rstrip("/")
        self.bearer_token = s.otws_bearer_token
        self.session_cookie = s.otws_session_cookie
        self.time_zone_header = s.otws_time_zone
        self.timeout = s.otws_request_timeout

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN",
            "Content-Type": "application/json",
            "Origin": self.base_url,
            "Referer": f"{self.base_url}/attendance/index",
            "Time-Zone": self.time_zone_header,
            "X-Requested-With": "XMLHttpRequest",
        }
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        if self.session_cookie:
            headers["Cookie"] = self.session_cookie.strip().rstrip(";")
        return headers

    def _auth_error_message(self, status_code: int, resp: httpx.Response) -> str:
        parts: list[str] = [f"OTWS 鉴权/访问被拒绝 (HTTP {status_code})"]
        if status_code == 401:
            parts.append("Bearer Token 可能已过期")
        else:
            parts.append("可能为 Token 无效、缺少 Cookie、Cookie 含重复 SESSION、无接口权限，或并发过快被网关拦截")
        parts.append("请从浏览器登录 OTWS → F12 网络 → 复制 attendance/page 请求的 Authorization 到 OTWS_BEARER_TOKEN")
        if not self.session_cookie:
            parts.append("若门户依赖 Session，请同时设置 OTWS_SESSION_COOKIE（与 curl -b 一致）")
        try:
            body = resp.json()
            if isinstance(body, dict):
                msg = body.get("message") or body.get("msg")
                if msg:
                    parts.append(f"服务端: {msg}")
        except Exception:
            snippet = (resp.text or "").strip()[:200]
            if snippet:
                parts.append(f"响应: {snippet}")
        return " — ".join(parts)

    def _post_json(
        self,
        url: str,
        *,
        body: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """串行 POST JSON；批量场景下避免 OTWS 403。"""
        global _last_otws_request_monotonic
        settings = get_settings()
        interval = max(0.0, settings.otws_min_request_interval_seconds)
        hdrs = headers or self._headers()

        with _OTWS_HTTP_LOCK:
            if interval > 0:
                wait = interval - (time_module.monotonic() - _last_otws_request_monotonic)
                if wait > 0:
                    time_module.sleep(wait)
            with httpx.Client(timeout=self.timeout, follow_redirects=True) as client:
                resp = client.post(url, json=body, headers=hdrs)
            _last_otws_request_monotonic = time_module.monotonic()

        if resp.status_code in (401, 403):
            raise OtwsClientError(self._auth_error_message(resp.status_code, resp))
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            snippet = (resp.text or "").strip()[:300]
            raise OtwsClientError(
                f"OTWS HTTP {resp.status_code} for {url}: {snippet or exc}"
            ) from exc
        try:
            payload = resp.json()
        except Exception as exc:
            raise OtwsClientError(f"invalid JSON from {url}: {(resp.text or '')[:200]}") from exc
        if not isinstance(payload, dict):
            raise OtwsClientError(f"unexpected payload type from {url}")
        return payload

    def _build_body(
        self,
        *,
        start_date: date,
        end_date: date,
        worker_id_list: list[str] | None,
        page_index: int,
        page_size: int,
    ) -> dict[str, Any]:
        settings = get_settings()
        statuses = [
            s.strip()
            for s in settings.otws_attend_status.split(",")
            if s.strip()
        ] or ["NORMAL", "ABNORMAL", "NO_ATTENDANCE"]
        body: dict[str, Any] = {
            "attend_status": statuses,
            "confirm_status": settings.otws_attend_confirm_status,
            "attend_date_start": start_date.isoformat(),
            "attend_date_end": end_date.isoformat(),
            "abnormal_cause_status": "",
            "worker_id_list": worker_id_list or [],
            "timeRange": [],
            "work_groups": [],
            "work_type_code_set": [],
            "work_shift_list": [],
            "max_work": "",
            "min_work": "",
            "area_code": "",
            "sch_tab": "",
            "hr_supplier_id": "",
            "warehouse_code": "",
            "wp_code": "",
            "page_size": page_size,
            "page_index": page_index,
        }
        return body

    def fetch_attendance_page(
        self,
        *,
        start_date: date,
        end_date: date,
        worker_id_list: list[str] | None = None,
        page_index: int = 1,
        page_size: int | None = None,
    ) -> dict[str, Any]:
        if not self.bearer_token:
            raise OtwsClientError("OTWS_BEARER_TOKEN is not configured")

        settings = get_settings()
        page_size = page_size or settings.otws_page_size
        url = f"{self.base_url}/api/v2/attendance/page"
        body = self._build_body(
            start_date=start_date,
            end_date=end_date,
            worker_id_list=worker_id_list,
            page_index=page_index,
            page_size=page_size,
        )
        logger.info(
            "OTWS attendance/page {}..{} workers={} page={}",
            start_date,
            end_date,
            len(worker_id_list or []),
            page_index,
        )
        payload = self._post_json(url, body=body)
        code = payload.get("code")
        if code not in (0, "0", None):
            raise OtwsClientError(
                f"OTWS API error ({code}): {payload.get('message') or 'unknown'}"
            )
        return payload

    def resolve_worker_id_by_no(
        self,
        worker_no: str,
        *,
        start_date: date,
        end_date: date,
        max_pages: int | None = None,
    ) -> str | None:
        """按工号在考勤分页结果中反查 worker_id（门户 API 仅支持 worker_id_list 精确筛选）。"""
        target = worker_no.strip().upper()
        if not target:
            return None

        settings = get_settings()
        page_cap = max(1, max_pages if max_pages is not None else settings.otws_resolve_max_pages)
        page_size = settings.otws_page_size
        page_index = 1
        total: int | None = None

        while page_index <= page_cap:
            payload = self.fetch_attendance_page(
                start_date=start_date,
                end_date=end_date,
                worker_id_list=[],
                page_index=page_index,
                page_size=page_size,
            )
            data = payload.get("data") or {}
            batch = data.get("list") or []
            for row in batch:
                if not isinstance(row, dict):
                    continue
                if str(row.get("worker_no", "")).strip().upper() == target:
                    wid = str(row.get("worker_id", "")).strip()
                    logger.info("OTWS resolved worker_no {} -> worker_id {}", worker_no, wid)
                    return wid or None
            if total is None:
                try:
                    total = int(data.get("total") or 0)
                except (TypeError, ValueError):
                    total = 0
            if page_index * page_size >= total or len(batch) < page_size:
                break
            page_index += 1

        logger.warning("OTWS: worker_no {} not found in date range {}..{}", worker_no, start_date, end_date)
        return None

    def resolve_worker_id_by_no_from_dispatch(
        self,
        worker_no: str,
        *,
        start_date: date,
        end_date: date,
        max_pages: int | None = None,
    ) -> str | None:
        """在派遣 pageList 中按工号反查 worker_id（优先 supplier_employee_number 服务端筛选）。"""
        target = worker_no.strip().upper()
        if not target:
            return None

        settings = get_settings()
        # 带工号筛选时通常 1 页即可；全量扫描才用 otws_resolve_max_pages
        default_pages = 1 if settings.otws_dispatch_resolve_use_worker_no_filter else settings.otws_resolve_max_pages
        page_cap = max(1, max_pages if max_pages is not None else default_pages)
        page_size = settings.otws_page_size
        total: int | None = None
        page_num = 1
        while page_num <= page_cap:
            payload = self.fetch_tmp_worker_disp_page(
                start_date=start_date,
                end_date=end_date,
                worker_id_set=[],
                page_num=page_num,
                page_size=page_size,
                supplier_employee_number=target if settings.otws_dispatch_resolve_use_worker_no_filter else "",
            )
            data = payload.get("data") or {}
            batch = data.get("list") or []
            for row in batch:
                if not isinstance(row, dict):
                    continue
                row_no = str(row.get("worker_no", "")).strip().upper()
                supplier_no = str(row.get("supplier_employee_number", "")).strip().upper()
                if row_no == target or supplier_no == target:
                    wid = str(row.get("worker_id", "")).strip()
                    logger.info(
                        "OTWS dispatch resolved worker_no {} -> worker_id {}",
                        worker_no,
                        wid,
                    )
                    return wid or None
            if total is None:
                try:
                    total = int(data.get("total") or 0)
                except (TypeError, ValueError):
                    total = 0
            if page_num * page_size >= total or len(batch) < page_size:
                break
            page_num += 1

        logger.warning(
            "OTWS dispatch: worker_no {} not found in {}..{}",
            worker_no,
            start_date,
            end_date,
        )
        return None

    def resolve_worker_id(
        self,
        worker_no: str,
        *,
        start_date: date,
        end_date: date,
        lookback_days: int | None = None,
    ) -> str | None:
        """
        按工号解析 portal worker_id：
        1. 派遣 pageList + 工号筛选（快）
        2. 考勤 attendance/page 翻页（慢）
        3. 回溯区间内重复 1→2
        """
        wid = self.resolve_worker_id_by_no_from_dispatch(
            worker_no, start_date=start_date, end_date=end_date
        )
        if wid:
            return wid

        wid = self.resolve_worker_id_by_no(
            worker_no, start_date=start_date, end_date=end_date
        )
        if wid:
            return wid

        settings = get_settings()
        extra = lookback_days if lookback_days is not None else settings.otws_resolve_lookback_days
        lookback_pages = max(1, settings.otws_resolve_lookback_max_pages)
        if extra > 0:
            wide_start = start_date - timedelta(days=extra)
            wid = self.resolve_worker_id_by_no_from_dispatch(
                worker_no,
                start_date=wide_start,
                end_date=end_date,
                max_pages=lookback_pages,
            )
            if wid:
                logger.info(
                    "OTWS dispatch lookback {}d resolved {} -> {}",
                    extra,
                    worker_no,
                    wid,
                )
                return wid
            wid = self.resolve_worker_id_by_no(
                worker_no,
                start_date=wide_start,
                end_date=end_date,
                max_pages=lookback_pages,
            )
            if wid:
                logger.info(
                    "OTWS attendance lookback {}d resolved {} -> {}",
                    extra,
                    worker_no,
                    wid,
                )
                return wid

        return None

    def fetch_attendance_list(
        self,
        *,
        start_date: date,
        end_date: date,
        worker_id_list: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """分页拉取全部考勤行。"""
        settings = get_settings()
        page_size = settings.otws_page_size
        page_index = 1
        all_rows: list[dict[str, Any]] = []
        total: int | None = None

        while True:
            payload = self.fetch_attendance_page(
                start_date=start_date,
                end_date=end_date,
                worker_id_list=worker_id_list,
                page_index=page_index,
                page_size=page_size,
            )
            data = payload.get("data") or {}
            batch = data.get("list") or []
            if not isinstance(batch, list):
                break
            all_rows.extend([r for r in batch if isinstance(r, dict)])
            if total is None:
                try:
                    total = int(data.get("total") or 0)
                except (TypeError, ValueError):
                    total = len(all_rows)
            if len(all_rows) >= total or len(batch) < page_size:
                break
            page_index += 1
            if page_index > max(1, settings.otws_max_pages):
                logger.warning("OTWS: stopped at max_pages={}", settings.otws_max_pages)
                break
        return all_rows

    def sync_attendance(
        self,
        *,
        start_date: date,
        end_date: date,
        warehouse_code: str,
        wp_code: str = "",
        work_group: str = "",
        worker_id_list: list[str] | None = None,
        worker_name_list: list[str] | None = None,
    ) -> dict[str, Any]:
        """
        触发门户「更新考勤」：按时间段从源系统拉取并重算考勤。
        对应 POST /api/v2/attendance/sync_attendance
        """
        if not self.bearer_token:
            raise OtwsClientError("OTWS_BEARER_TOKEN is not configured")
        if end_date < start_date:
            raise OtwsClientError("end_date must be on or after start_date")

        body: dict[str, Any] = {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "warehouse_code": warehouse_code,
            "wp_code": wp_code or "",
            "work_group": work_group or "",
            "worker_id_list": worker_id_list or [],
            "worker_name_list": worker_name_list or [],
        }
        url = f"{self.base_url}/api/v2/attendance/sync_attendance"
        logger.info(
            "OTWS sync_attendance {}..{} warehouse={} workers={}",
            start_date,
            end_date,
            warehouse_code,
            len(body["worker_id_list"]),
        )
        payload = self._post_json(url, body=body)
        code = payload.get("code")
        if code not in (0, "0", None):
            raise OtwsClientError(
                f"OTWS sync_attendance error ({code}): {payload.get('message') or 'unknown'}"
            )
        return payload

    def _headers_for_path(self, referer_path: str) -> dict[str, str]:
        headers = self._headers()
        headers["Referer"] = f"{self.base_url}{referer_path}"
        return headers

    def fetch_tmp_worker_disp_page(
        self,
        *,
        start_date: date,
        end_date: date,
        worker_id_set: list[str] | None = None,
        page_num: int = 1,
        page_size: int | None = None,
        warehouse_code: str = "",
        wp_code: str = "",
        work_group: str = "",
        supplier_employee_number: str = "",
    ) -> dict[str, Any]:
        """POST /api/v2/tmp_worker_disp/pageList — 临时工派遣分页。"""
        if not self.bearer_token:
            raise OtwsClientError("OTWS_BEARER_TOKEN is not configured")

        settings = get_settings()
        page_size = page_size or settings.otws_page_size
        worker_no_filter = str(supplier_employee_number or "").strip().upper()
        body: dict[str, Any] = {
            "data": {
                "disp_start_date": start_date.isoformat(),
                "disp_end_date": end_date.isoformat(),
                "worker_id_set": worker_id_set or [],
                "supplier_employee_number": worker_no_filter,
                "job_status": [],
                "service_provider_id": "",
                "hr_supplier_id": "",
                "disp_status_set": [],
                "work_shift_id_set": [],
                "attend_scheme_id_set": [],
                "warehouse_code": warehouse_code or "",
                "wp_code": wp_code or "",
                "work_group": work_group or "",
                "work_type_code_set": [],
                "pricing_proposal_id_set": [],
            },
            "page_num": page_num,
            "page_size": page_size,
        }
        url = f"{self.base_url}/api/v2/tmp_worker_disp/pageList"
        logger.info(
            "OTWS tmp_worker_disp/pageList {}..{} workers={} worker_no={} page={}",
            start_date,
            end_date,
            len(worker_id_set or []),
            worker_no_filter or "-",
            page_num,
        )
        payload = self._post_json(
            url,
            body=body,
            headers=self._headers_for_path("/employee/temporaryWorkerDispatch/index"),
        )
        code = payload.get("code")
        if code not in (0, "0", None):
            raise OtwsClientError(
                f"OTWS tmp_worker_disp error ({code}): {payload.get('message') or 'unknown'}"
            )
        return payload

    def fetch_tmp_worker_disp_list(
        self,
        *,
        start_date: date,
        end_date: date,
        worker_id_set: list[str] | None = None,
        **filters: Any,
    ) -> list[dict[str, Any]]:
        """分页拉取派遣列表（通常仅 1 条工人）。"""
        settings = get_settings()
        page_size = settings.otws_page_size
        page_num = 1
        all_rows: list[dict[str, Any]] = []
        total: int | None = None

        while True:
            payload = self.fetch_tmp_worker_disp_page(
                start_date=start_date,
                end_date=end_date,
                worker_id_set=worker_id_set,
                page_num=page_num,
                page_size=page_size,
                warehouse_code=str(filters.get("warehouse_code") or ""),
                wp_code=str(filters.get("wp_code") or ""),
                work_group=str(filters.get("work_group") or ""),
                supplier_employee_number=str(filters.get("supplier_employee_number") or ""),
            )
            data = payload.get("data") or {}
            batch = data.get("list") or []
            if not isinstance(batch, list):
                break
            all_rows.extend([r for r in batch if isinstance(r, dict)])
            if total is None:
                try:
                    total = int(data.get("total") or 0)
                except (TypeError, ValueError):
                    total = len(all_rows)
            if len(all_rows) >= total or len(batch) < page_size:
                break
            page_num += 1
            if page_num > max(1, settings.otws_max_pages):
                logger.warning(
                    "OTWS tmp_worker_disp: stopped at max_pages={}",
                    settings.otws_max_pages,
                )
                break
        return all_rows

    def fetch_parameter_list(self, parameter_type: str) -> dict[str, Any]:
        """
        POST /api/v2/parameter/list — 门户下拉参数（如补考勤原因 RE_CHECK_IN_REASON）。
        """
        if not self.bearer_token:
            raise OtwsClientError("OTWS_BEARER_TOKEN is not configured")

        url = f"{self.base_url}/api/v2/parameter/list"
        body = {"parameter_type": parameter_type}
        logger.info("OTWS parameter/list type={}", parameter_type)
        payload = self._post_json(url, body=body)
        code = payload.get("code")
        if code not in (0, "0", None):
            raise OtwsClientError(
                f"OTWS API error ({code}): {payload.get('message') or 'unknown'}"
            )
        return payload

    def submit_re_check_in(
        self,
        body: dict[str, Any],
        *,
        referer: str | None = None,
    ) -> dict[str, Any]:
        """
        POST /api/v2/attendance/re_check_in — 门户列表页「补签」弹窗提交（与浏览器一致）。

        请求体字段见 build_re_check_in_body()。
        """
        if not self.bearer_token:
            raise OtwsClientError("OTWS_BEARER_TOKEN is not configured")

        url = f"{self.base_url}/api/v2/attendance/re_check_in"
        headers = self._headers()
        if referer:
            headers["Referer"] = referer
        logger.info(
            "OTWS re_check_in attendance_ids={} type={} date={} time={}",
            body.get("attendance_ids"),
            body.get("check_in_type"),
            body.get("check_in_date"),
            body.get("check_in_time"),
        )
        payload = self._post_json(url, body=body, headers=headers)
        code = payload.get("code")
        if code not in (0, "0", None):
            raise OtwsClientError(
                f"OTWS re_check_in error ({code}): {payload.get('message') or 'unknown'}"
            )
        return payload


def _normalize_check_in_time(time_text: str) -> tuple[str, str]:
    """
    规范化补签时间。
    返回 (check_in_time HH:MM, checked_date_time 时间部分 HH:MM:SS)。
    """
    text = str(time_text or "").strip()
    if not text:
        raise ValueError("check_in_time is required")
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            t = datetime.strptime(text, fmt).time()
            return t.strftime("%H:%M"), t.strftime("%H:%M:%S")
        except ValueError:
            continue
    raise ValueError(f"invalid check_in_time: {time_text!r} (expected HH:MM or HH:MM:SS)")


def build_re_check_in_body(
    *,
    attendance_ids: list[str],
    check_in_date: date,
    check_in_time: str,
    check_in_type: str,
    reason: str,
    remark: str = "",
) -> dict[str, Any]:
    """
    构造 POST /api/v2/attendance/re_check_in 请求体（与浏览器补签弹窗一致）。

    浏览器 curl 示例::

        {"attendance_ids":["2059349268828782595"],
         "checked_date_time":"2026-05-25 16:30:00",
         "reason":"忘记打卡",
         "check_in_type":"ON_WORK",
         "check_in_time":"16:30",
         "check_in_date":"2026-05-25",
         "remark":""}

    字段说明:
    - attendance_ids: 考勤行 id 列表（attendance/page 返回的 id）
    - check_in_type: ON_WORK 上班补签 / OFF_WORK 下班补签
    - check_in_date + check_in_time: 补签日期与时间
    - checked_date_time: 完整补签时刻 ``YYYY-MM-DD HH:MM:SS``
    - reason: 补签原因（parameter/list RE_CHECK_IN_REASON）
    - remark: 备注（可空）
    """
    ctype = str(check_in_type or "").strip().upper()
    if ctype not in ("ON_WORK", "OFF_WORK"):
        raise ValueError("check_in_type must be ON_WORK or OFF_WORK")
    ids = [str(i).strip() for i in attendance_ids if str(i).strip()]
    if not ids:
        raise ValueError("attendance_ids is required")
    reason_text = str(reason or "").strip()
    if not reason_text:
        raise ValueError("reason is required")

    time_hm, time_hms = _normalize_check_in_time(check_in_time)
    day = check_in_date.isoformat()
    return {
        "attendance_ids": ids,
        "checked_date_time": f"{day} {time_hms}",
        "reason": reason_text,
        "check_in_type": ctype,
        "check_in_time": time_hm,
        "check_in_date": day,
        "remark": str(remark or ""),
    }


def build_re_check_in_referer(
    *,
    base_url: str,
    check_in_date: date,
    attendance_id: str,
    worker_id: str | None = None,
    worker_no: str | None = None,
) -> str:
    """构造与浏览器一致的 Referer（列表页 + attendance_id 查询参数）。"""
    return build_portal_recheck_url(
        base_url=base_url,
        work_date=check_in_date,
        portal_attendance_id=attendance_id,
        worker_id=worker_id,
        worker_no=worker_no,
    )


def parse_re_check_in_curl(curl_text: str) -> dict[str, Any]:
    """
    从浏览器复制的 re_check_in curl 解析鉴权信息与请求体。

    返回 body（可直接 submit）、字段说明及 Bearer/Cookie（可选写入 .env）。
    """
    import json
    import re

    from app.services.otws_auth import parse_curl_detailed

    detail = parse_curl_detailed(curl_text)
    url = str(detail.get("request_url") or "")
    if "re_check_in" not in url:
        raise ValueError("curl URL 不是 /api/v2/attendance/re_check_in")

    raw = curl_text.replace("\\\n", " ").replace("\\\r\n", " ")
    data_match = re.search(
        r"--data-raw\s+(?:'((?:\\'|[^'])*)'|\"((?:\\\"|[^\"])*)\")",
        raw,
        re.DOTALL,
    )
    if not data_match:
        raise ValueError("未找到 --data-raw JSON 请求体")
    json_text = (data_match.group(1) or data_match.group(2) or "").replace("\\'", "'")
    try:
        body = json.loads(json_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"无法解析 --data-raw JSON: {exc}") from exc
    if not isinstance(body, dict):
        raise ValueError("re_check_in body 必须是 JSON 对象")

    fields = {
        "attendance_ids": "考勤行 id 列表（attendance/page 的 id）",
        "checked_date_time": "补签完整时刻 YYYY-MM-DD HH:MM:SS",
        "reason": "补签原因（RE_CHECK_IN_REASON 下拉项）",
        "check_in_type": "ON_WORK=上班补签，OFF_WORK=下班补签",
        "check_in_time": "补签时间 HH:MM",
        "check_in_date": "补签日期 YYYY-MM-DD",
        "remark": "备注（可空）",
    }
    return {
        "request_url": url,
        "body": body,
        "field_docs": fields,
        "bearer_token": detail.get("bearer_token"),
        "session_cookie": detail.get("session_cookie"),
    }


def parse_parameter_list_reasons(payload: dict[str, Any]) -> list[str]:
    """
    解析 POST /api/v2/parameter/list 的补签原因列表。

    请求体示例: {"parameter_type": "RE_CHECK_IN_REASON"}
    成功响应: code 为 0，data 为字符串数组，如 ["忘记打卡", "首次报道", ...]
    """
    code = payload.get("code")
    if code not in (0, "0", None):
        return []
    data = payload.get("data")
    if not isinstance(data, list):
        return []
    return [str(item).strip() for item in data if item is not None and str(item).strip()]


def build_portal_attendance_detail_url(
    *,
    base_url: str,
    portal_attendance_id: str,
) -> str:
    """OTWS 单日考勤详情（补签入口）。id 为 attendance/page 返回的 id 字段。"""
    aid = str(portal_attendance_id or "").strip()
    if not aid:
        raise ValueError("portal_attendance_id is required")
    return f"{base_url.rstrip('/')}/attendance/detail/{aid}"


def build_portal_attendance_url(
    *,
    base_url: str,
    work_date: date,
    worker_id: str | None = None,
    worker_no: str | None = None,
) -> str:
    """
    OTWS 考勤列表页（无单日记录 id 时的兜底）。
    注意：门户 SPA 冷启动不会从 URL 应用 worker_id_list，勿依赖此链接精确筛选。
    """
    day = work_date.isoformat()
    params: list[tuple[str, str]] = [
        ("attend_date_start", day),
        ("attend_date_end", day),
    ]
    wid = str(worker_id or "").strip()
    wno = str(worker_no or "").strip().upper()
    if wid:
        params.append(("worker_id", wid))
        params.append(("worker_id_list", wid))
    if wno:
        params.append(("worker_no", wno))
    return f"{base_url.rstrip('/')}/attendance/index?{urlencode(params)}"


def build_portal_recheck_url(
    *,
    base_url: str,
    work_date: date,
    portal_attendance_id: str | None = None,
    worker_id: str | None = None,
    worker_no: str | None = None,
) -> str:
    """
    补签入口：门户在「考勤记录」列表页 /attendance/index 的行操作中打开弹窗。
    详情页 /attendance/detail/{id} 不含补签；portal_attendance_id 仅作辅助查询参数。
    """
    url = build_portal_attendance_url(
        base_url=base_url,
        work_date=work_date,
        worker_id=worker_id,
        worker_no=worker_no,
    )
    aid = str(portal_attendance_id or "").strip()
    if not aid:
        return url
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}attendance_id={quote(aid, safe='')}"
