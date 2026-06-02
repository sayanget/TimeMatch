"""Work-day boundaries for cross-midnight / night shifts."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo


def assign_work_date(
    dt: datetime,
    tz: ZoneInfo,
    *,
    cutoff_hour: int = 6,
    enabled: bool = True,
) -> date:
    """
    Map a physical punch to the labor work_date.

    When enabled, local times in [00:00, cutoff_hour) belong to the previous calendar day.
    Example (cutoff=6): 2026-05-24 01:45 -> work_date 2026-05-23;
    2026-05-25 02:06 -> work_date 2026-05-24.
    """
    local = dt.astimezone(tz)
    calendar = local.date()
    if not enabled or cutoff_hour <= 0:
        return calendar
    if local.time() < time(cutoff_hour, 0):
        return calendar - timedelta(days=1)
    return calendar
