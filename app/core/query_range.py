"""查询日期区间：展示用结束日 vs 实际拉数结束日（跨日班次）。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from app.config import get_settings


@dataclass(frozen=True)
class QueryRange:
    start: date
    display_end: date
    fetch_end: date

    @property
    def extend_days(self) -> int:
        return (self.fetch_end - self.display_end).days


def expand_query_range(start_date: date, end_date: date | None = None) -> QueryRange:
    """
    用户选择的 [start, display_end]；拉取考勤/门户数据时用 fetch_end = display_end + N 天，
    以便包含「当日晚班 → 次日凌晨」的下班打卡。
    """
    settings = get_settings()
    display_end = end_date or start_date
    extra = max(0, settings.query_end_date_extend_days)
    fetch_end = display_end + timedelta(days=extra)
    return QueryRange(start=start_date, display_end=display_end, fetch_end=fetch_end)


def dates_for_display(range_: QueryRange) -> list[date]:
    """展示/对比卡片用的自然日列表（不含延伸日）。"""
    out: list[date] = []
    d = range_.start
    while d <= range_.display_end:
        out.append(d)
        d += timedelta(days=1)
    return out
