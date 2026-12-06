"""Same-day dividend/sovereign yield spread and empirical ranks."""

from datetime import date
from decimal import Decimal


def _years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # Leap day.
        return day.replace(year=day.year - years, day=28)


def percentile(values: list[Decimal], current: Decimal) -> float | None:
    """Percentage below current plus half the tied sample; no future data."""
    if not values:
        return None
    less = sum(value < current for value in values)
    equal = sum(value == current for value in values)
    return 100 * (less + equal / 2) / len(values)


def summarize(rows: list[dict]) -> dict | None:
    if not rows:
        return None
    ordered = sorted(rows, key=lambda row: row['trade_date'])
    latest = ordered[-1]
    day = date.fromisoformat(latest['trade_date'])

    def spread(row):
        return Decimal(str(row['dividend_yield'])) - Decimal(str(row['bond_yield']))

    current = spread(latest)
    result = {
        **latest,
        'spread': float(current),
        'change': float(current - spread(ordered[-2])) if len(ordered) > 1 else None,
        'sample_start': ordered[0]['trade_date'],
        'sample_count': len(ordered),
        'sample_percentile': percentile([spread(row) for row in ordered], current),
    }
    for years in (5, 10):
        cutoff = _years_before(day, years)
        # Do not present the rank as a full window without substantial coverage.
        window = [row for row in ordered if date.fromisoformat(row['trade_date']) >= cutoff]
        covered = date.fromisoformat(ordered[0]['trade_date']) <= cutoff
        enough_points = len(window) >= 220 * years
        result[f'percentile_{years}y'] = (
            percentile([spread(row) for row in window], current)
            if covered and enough_points
            else None
        )
        result[f'count_{years}y'] = len(window)
    return result
