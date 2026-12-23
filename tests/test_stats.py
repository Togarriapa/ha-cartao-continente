from datetime import date, datetime, timezone

from stats import LISBON, build_points, merge_daily, statistic_id


def rec(day, hour, total):
    return {"time": datetime(2026, 12, day, hour, 0, tzinfo=LISBON), "total": total}


def test_statistic_id_is_lowercase():
    assert statistic_id("cartao_continente", "01JABC") == "cartao_continente:spend_01jabc"


def test_merge_daily_incremental_and_idempotent():
    daily: dict[str, float] = {}
    receipts = [rec(22, 10, 10.10), rec(22, 19, 20.20), rec(23, 9, 5.0), {"total": 1.0, "time": None}]
    assert merge_daily(daily, receipts, date(2026, 12, 1))
    assert daily == {"2026-12-22": 30.3, "2026-12-23": 5.0}
    assert not merge_daily(daily, receipts, date(2026, 12, 1))  # same data: nothing changes
    assert merge_daily(daily, receipts + [rec(23, 12, 1.0)], date(2026, 12, 1)) and daily["2026-12-23"] == 6.0


def test_merge_daily_edge_day_never_lowered():
    daily = {"2026-12-01": 50.0}
    assert not merge_daily(daily, [rec(1, 10, 20.0)], date(2026, 12, 1))  # window's first day: partial
    assert daily["2026-12-01"] == 50.0
    assert merge_daily({}, [rec(1, 10, 20.0)], date(2026, 12, 1))  # but it fills a gap


def test_build_points_cumulative_hourly_utc():
    pts = build_points({"2026-12-23": 5.0, "2026-12-22": 30.3, "2026-07-01": 1.1})
    assert [p["sum"] for p in pts] == [1.1, 31.4, 36.4]  # sorted by day, running total
    assert pts[1]["start"] == datetime(2026, 12, 22, 0, 0, tzinfo=timezone.utc)  # Lisbon winter = UTC
    assert pts[0]["start"] == datetime(2026, 6, 30, 23, 0, tzinfo=timezone.utc)  # summer: UTC+1
    assert all(p["start"].minute == 0 and p["start"].second == 0 for p in pts)
    assert build_points({}) == [] and build_points({"2026-12-22": 30.3}) == build_points({"2026-12-22": 30.3})
