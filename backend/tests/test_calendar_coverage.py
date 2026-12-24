from datetime import date

import pytest

from app.services import holdings_calendar
from app.services.holdings_calendar import first_uncovered_day


def test_coverage_warning_precedes_unknown_year(monkeypatch):
    monkeypatch.setattr(holdings_calendar, 'CALENDARS', {2026: holdings_calendar.CALENDARS[2026]})
    assert first_uncovered_day(date(2026, 12, 1), horizon_days=45) == date(2027, 1, 1)


def test_no_warning_for_fully_covered_horizon():
    assert first_uncovered_day(date(2026, 6, 1), horizon_days=45) is None


def test_empty_coverage_horizon_rejected():
    with pytest.raises(ValueError, match='positive'):
        first_uncovered_day(date(2026, 6, 1), horizon_days=0)


@pytest.mark.parametrize(
    ('day', 'expected'),
    [
        ('2026-12-31', True),
        ('2027-01-01', False),
        ('2027-01-03', False),
        ('2027-01-04', True),
        ('2027-01-31', False),
        ('2027-02-04', True),
        ('2027-02-05', False),
        ('2027-02-12', False),
        ('2027-02-13', False),
        ('2027-02-14', False),
        ('2027-02-15', True),
        ('2027-04-02', True),
        ('2027-04-05', False),
        ('2027-04-06', True),
        ('2027-04-30', True),
        ('2027-05-03', False),
        ('2027-05-05', False),
        ('2027-05-06', True),
        ('2027-05-08', False),
        ('2027-06-08', True),
        ('2027-06-09', False),
        ('2027-06-10', True),
        ('2027-09-14', True),
        ('2027-09-15', False),
        ('2027-09-16', True),
        ('2027-09-26', False),
        ('2027-09-30', True),
        ('2027-10-01', False),
        ('2027-10-07', False),
        ('2027-10-08', True),
        ('2027-10-09', False),
        ('2027-12-31', True),
        ('2028-01-01', None),
        ('2028-01-04', None),
    ],
)
def test_official_2027_calendar_boundaries(day, expected):
    assert holdings_calendar.trading_day(date.fromisoformat(day)) is expected


def test_2027_full_year_and_coverage_rollover():
    from datetime import timedelta

    first = date(2027, 1, 1)
    assert (
        sum(
            holdings_calendar.trading_day(first + timedelta(days=offset)) is True
            for offset in range(365)
        )
        == 243
    )
    assert first_uncovered_day(date(2026, 12, 1), horizon_days=45) is None
    assert first_uncovered_day(date(2027, 12, 1), horizon_days=45) == date(2028, 1, 1)
