from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from app.modules.dashboard import service as dashboard_module
from app.modules.dashboard.service import DashboardService, _buckets, period_bounds
from tests.unit.conftest import mock_repos


@pytest.mark.parametrize(
    ("current_month", "months", "expected_months"),
    [
        (datetime(2026, 1, 1, tzinfo=UTC), 3, ["2025-11", "2025-12", "2026-01"]),
        (datetime(2024, 3, 1, tzinfo=UTC), 2, ["2024-02", "2024-03"]),
    ],
)
async def test_monthly_trend_keeps_calendar_order_and_fills_missing_months(
    session: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
    current_month: datetime,
    months: int,
    expected_months: list[str],
) -> None:
    monkeypatch.setattr(dashboard_module, "start_of_month_utc", lambda: current_month)
    service = DashboardService(session)
    mock_repos(service, "repo")
    service.repo.monthly_totals.return_value = {expected_months[-1]: 125.0}

    series = await service.monthly_trend("won_value", months)

    assert series == [
        (month, 125.0 if month == expected_months[-1] else 0.0) for month in expected_months
    ]
    expected_since = datetime.fromisoformat(f"{expected_months[0]}-01T00:00:00+00:00")
    service.repo.monthly_totals.assert_awaited_once_with("won_value", expected_since)


@pytest.mark.parametrize(
    ("start", "end", "unit", "first", "last", "count"),
    [
        ("2027-01-01", "2027-01-01", "day", "2027-01-01", "2027-01-01", 1),
        ("2026-12-01", "2026-12-31", "day", "2026-12-01", "2026-12-31", 31),
        # Weeks from the first day; the last one is cut short.
        ("2026-10-01", "2026-11-15", "week", "2026-10-01", "2026-11-12", 7),
        # Calendar months, both ends partial, across a year end.
        ("2026-08-15", "2027-01-10", "month", "2026-08-15", "2027-01-01", 6),
    ],
)
def test_buckets_follow_the_period_length(
    start: str, end: str, unit: str, first: str, last: str, count: int
) -> None:
    got_unit, buckets = _buckets(date.fromisoformat(start), date.fromisoformat(end))

    assert (got_unit, len(buckets)) == (unit, count)
    assert (str(buckets[0][0]), str(buckets[-1][0])) == (first, last)
    assert buckets[-1][1] == date.fromisoformat(end) + timedelta(days=1)


def test_period_defaults_to_the_last_30_days_and_never_passes_today(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(dashboard_module, "today_utc", lambda: date(2027, 1, 30))

    assert period_bounds(None, None) == (date(2027, 1, 1), date(2027, 1, 30))
    assert period_bounds(date(2027, 1, 5), date(2027, 2, 5)) == (
        date(2027, 1, 5),
        date(2027, 1, 30),
    )
    assert period_bounds(date(2027, 3, 1), None) == (date(2027, 1, 30), date(2027, 1, 30))


async def test_trends_sum_each_bucket_from_the_earlier_window(session: AsyncMock) -> None:
    service = DashboardService(session)
    mock_repos(service, "repo")
    service.repo.daily_totals.return_value = {date(2026, 12, 25): 2.0, date(2026, 12, 26): 3.0}
    window = (datetime(2026, 12, 25, tzinfo=UTC), datetime(2026, 12, 27, tzinfo=UTC))

    rows = await service.trends([(date(2027, 1, 1), date(2027, 1, 3))], window, timedelta(days=7))

    assert [(str(r.start), str(r.end), r.won_value, r.deals_won) for r in rows] == [
        ("2026-12-25", "2026-12-26", 5.0, 5)
    ]
    service.repo.daily_totals.assert_any_await("won_value", *window)
