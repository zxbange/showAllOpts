"""Versioned exchange calendar; unknown coverage fails closed, never weekday fallback."""

from datetime import date, timedelta
from typing import TypedDict


# Verified against annual exchange closure notices, not the civil work calendar.
# Add a year only after its official full-year notice has been published and reviewed.
class ExchangeCalendar(TypedDict):
    source: str
    holidays: list[tuple[str, str]]


CALENDARS: dict[int, ExchangeCalendar] = {
    2026: {
        'source': 'https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20251222_10802510.shtml',
        'holidays': [
            ('01-01', '01-03'),
            ('02-15', '02-23'),
            ('04-04', '04-06'),
            ('05-01', '05-05'),
            ('06-19', '06-21'),
            ('09-25', '09-27'),
            ('10-01', '10-07'),
        ],
    },
    2027: {
        # SZSE notice 深证会〔2026〕492号, issued 2026-12-23.
        'source': 'https://www.stcn.com/xinpi/jg-detail.html?id=10140063',
        'holidays': [
            ('01-01', '01-03'),
            ('02-05', '02-13'),
            ('04-03', '04-05'),
            ('05-01', '05-05'),
            ('06-09', '06-09'),
            ('09-15', '09-15'),
            ('10-01', '10-07'),
        ],
    },
}


def trading_day(day: date) -> bool | None:
    calendar = CALENDARS.get(day.year)
    if calendar is None:
        return None
    return day.weekday() < 5 and not any(
        date.fromisoformat(f'{day.year}-{start}') <= day <= date.fromisoformat(f'{day.year}-{end}')
        for start, end in calendar['holidays']
    )


def first_uncovered_day(start: date, *, horizon_days: int = 45) -> date | None:
    """Identify an unknown calendar day before it blocks scheduled runs."""
    if horizon_days < 1:
        raise ValueError('Calendar coverage horizon must be positive')
    for offset in range(horizon_days):
        day = start + timedelta(days=offset)
        if trading_day(day) is None:
            return day
    return None
