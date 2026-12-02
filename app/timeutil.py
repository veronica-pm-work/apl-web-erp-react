"""Время: в БД хранится UTC (без tzinfo), показывается и вводится по Europe/Tallinn."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Tallinn")


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_local(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc).astimezone(TZ)


def fmt(dt: datetime | None) -> str:
    """Для показа людям: 31.12.2026 14:05."""
    return to_local(dt).strftime("%d.%m.%Y %H:%M") if dt else "—"


def input_value(dt: datetime | None = None) -> str:
    """Значение для <input type="datetime-local"> (по умолчанию — сейчас)."""
    return to_local(dt or now_utc()).strftime("%Y-%m-%dT%H:%M")


def parse_input(value: str | None) -> datetime | None:
    """Строка из datetime-local (местное время) -> naive UTC. None, если формат неверный."""
    if not value:
        return None
    for pattern in ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            local = datetime.strptime(value.strip(), pattern).replace(tzinfo=TZ)
            return local.astimezone(timezone.utc).replace(tzinfo=None)
        except ValueError:
            continue
    return None
