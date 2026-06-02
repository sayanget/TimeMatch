from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.config import get_settings


def app_tz() -> ZoneInfo:
    return ZoneInfo(get_settings().app_timezone)


def local_date(dt: datetime | None = None) -> date:
    base = dt or datetime.now(tz=app_tz())
    if base.tzinfo is None:
        base = base.replace(tzinfo=app_tz())
    return base.astimezone(app_tz()).date()


def to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=app_tz())
    return dt.astimezone(ZoneInfo("UTC"))
