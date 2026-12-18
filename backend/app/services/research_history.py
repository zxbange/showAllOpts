"""Local publication history. All writes share the publishing SQLite transaction."""

import json
from datetime import timedelta

from app.services.holdings_calendar import trading_day


def archive(db, target, group, day, rule, items):
    db.execute(
        'CREATE TABLE IF NOT EXISTS research_history('
        'target TEXT, section TEXT, day TEXT, rule TEXT, data TEXT, '
        'PRIMARY KEY(target,section,day,rule))'
    )
    db.execute(
        'INSERT OR REPLACE INTO research_history VALUES(?,?,?,?,?)',
        (target, group, str(day), rule, json.dumps(items, ensure_ascii=False, allow_nan=False)),
    )


def selection_rows(items, field):
    return [
        {
            'code': row['code'],
            'exchange': row.get('exchange'),
            'name': row['name'],
            'rank': row.get('rank', i),
            'yield_pct': float(row[field]) if row.get(field) is not None else None,
            'pe': float(row['pe_ttm']) if row.get('pe_ttm') is not None else None,
        }
        for i, row in enumerate(items, 1)
    ]


def versions(db, target, group, rule, day=None):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='research_history'"
    ).fetchone():
        return [], []
    params = (target, group, rule)
    dates = [
        row[0]
        for row in db.execute(
            'SELECT day FROM research_history WHERE target=? AND section=? AND rule=? '
            'ORDER BY day DESC',
            params,
        )
    ]
    if not dates:
        return [], []
    rows = db.execute(
        'SELECT day,data FROM research_history WHERE target=? AND section=? AND rule=? '
        'AND day<=? ORDER BY day DESC LIMIT 2',
        (*params, day or dates[0]),
    ).fetchall()
    if not rows or (day and rows[0][0] != day):
        return dates, []
    return dates, [(key, json.loads(data)) for key, data in rows]


def stock_selection(db, target, group, rule, code):
    """Find one stock in the last two same-rule snapshots without returning the full list."""
    result = compare_selection(db, target, group, rule)
    number, _, market = code.partition('.')

    def matches(row):
        symbol, _, suffix = row['code'].partition('.')
        exchange = suffix or {'SH': 'XSHG', 'SZ': 'XSHE', 'BJ': 'XBSE'}.get(row.get('exchange'))
        return symbol == number and (not market or market == exchange)

    current = next((r for r in result['items'] if matches(r)), None)
    exited = next((r for r in result['exited'] if matches(r)), None)
    previous = current.get('previous') if current else exited
    return {
        'group': group,
        'day': result['day'],
        'previous_day': result['previous_day'],
        'state': current['state']
        if current
        else 'exited'
        if exited
        else 'absent'
        if result['day']
        else 'unknown',
        'rank': current['rank'] if current else None,
        'previous_rank': previous['rank'] if previous else None,
        'yield_pct': current['yield_pct'] if current else None,
        'pe': current['pe'] if current else None,
    }


def compare_selection(db, target, group, rule, day=None):
    dates, pairs = versions(db, target, group, rule, day)
    before = {r['code']: r for r in pairs[1][1]} if len(pairs) > 1 else {}
    items = []
    for row in pairs[0][1] if pairs else []:
        old = before.pop(row['code'], None)
        state = 'retained' if old else 'entered' if len(pairs) > 1 else 'baseline'
        items.append(dict(row, state=state, previous=old))
    return {
        'dates': dates,
        'day': pairs[0][0] if pairs else None,
        'previous_day': pairs[1][0] if len(pairs) > 1 else None,
        'items': items,
        'exited': list(before.values()),
    }


def coverage(days):
    """Only flag missing observations between known endpoints on verified open days."""
    if not days:
        return {'start': None, 'end': None, 'missing': [], 'unknown_days': 0}
    seen = set(days)
    first, last = min(seen), max(seen)
    gaps = []
    unknown = 0
    cursor = first
    while cursor <= last:
        flag = trading_day(cursor)
        if flag is None:
            unknown += 1
        elif flag and cursor not in seen:
            gaps.append(cursor)
        cursor += timedelta(days=1)
    return {'start': first, 'end': last, 'missing': gaps, 'unknown_days': unknown}


def rotation(points, *, compact: bool = False):
    """Rank a fixed universe over recorded dates. Keep tied scores in code order."""
    by_day = {}
    for day, code, name, score in points:
        group = by_day.setdefault(day, [])
        if score is not None:
            group.append((code, name, score))
    dates = sorted(by_day, reverse=True)[: 6 if compact else 21]
    ranks = []
    for day in dates:
        rows = sorted(by_day[day], key=lambda row: (-row[2], row[0]))
        ranks.append({row[0]: (i, row[1]) for i, row in enumerate(rows, 1)})
    items = []
    for code, (rank, name) in (ranks[0] if ranks else {}).items():
        if compact and rank > 10:
            break
        changes = {}
        for lag in (1, 5) if compact else (1, 5, 10, 20):
            old = ranks[lag].get(code) if len(ranks) > lag else None
            changes[lag] = old[0] - rank if old else None
        if compact:
            items.append(dict(code=code, name=name, rank=rank, changes=changes))
            continue
        streak = 0
        for reading in ranks:
            if code not in reading or reading[code][0] > 10:
                break
            streak += 1
        items.append(dict(code=code, name=name, rank=rank, changes=changes, streak=streak))
    return {'dates': dates, 'items': items}
