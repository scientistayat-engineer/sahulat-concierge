from datetime import datetime

from backend.app.core.config import PKT


def now() -> datetime:
    """Current Karachi time as a naive datetime (all slots are stored in local time)."""
    return datetime.now(PKT).replace(tzinfo=None)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def slot_dt(date: str, time: str) -> datetime:
    return datetime.strptime(f"{date} {time}", "%Y-%m-%d %H:%M")
