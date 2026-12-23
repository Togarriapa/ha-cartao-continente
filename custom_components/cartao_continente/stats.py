"""Daily spend -> cumulative long-term statistic points. No Home Assistant imports (testable)."""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

LISBON = ZoneInfo("Europe/Lisbon")


def statistic_id(domain: str, entry_id: str) -> str:
    """External statistic ids must be lowercase (config entry ids are upper-case ULIDs)."""
    return f"{domain}:spend_{entry_id.lower()}"


def merge_daily(daily: dict[str, float], receipts: list[dict[str, Any]], since_day: date) -> bool:
    """Set each receipt day's total in `daily` ("YYYY-MM-DD" -> EUR). The first day of the lookback
    window may have lost receipts to it, so it only fills a gap, never lowers a known day.
    True when `daily` changed."""
    totals: dict[date, float] = {}
    for r in receipts:
        if r.get("time"):
            day = r["time"].astimezone(LISBON).date()
            totals[day] = totals.get(day, 0.0) + r["total"]
    changed = False
    for day, total in totals.items():
        key = day.isoformat()
        if day <= since_day and key in daily:
            continue
        if daily.get(key) != round(total, 2):
            daily[key] = round(total, 2)
            changed = True
    return changed


def build_points(daily: dict[str, float]) -> list[dict[str, Any]]:
    """Cumulative `sum` per day at Lisbon midnight (UTC, on the hour as the recorder needs).
    Rebuilt whole each time, so importing it again is harmless."""
    points: list[dict[str, Any]] = []
    running = 0.0
    for key in sorted(daily):
        running = round(running + daily[key], 2)
        start = datetime.combine(date.fromisoformat(key), time(0), LISBON).astimezone(timezone.utc)
        points.append({"start": start, "sum": running})
    return points
