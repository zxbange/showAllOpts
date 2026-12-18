"""Opt-in alerts from verified local observations. Never request a market source."""

import json
import logging
import math
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.cache import CacheUnavailable
from app.models.crowding import MarketCrowding
from app.models.sentiment import MarketSentiment
from app.repositories.microcap import MicrocapRepository
from app.services.holdings_calendar import first_uncovered_day
from app.services.market_provenance import history_provenance
from app.services.momentum import china_today

NAMES = {
    'market-sentiment': ('市场热度', '%'),
    'market-crowding': ('抱团拥挤度', '%'),
    'microcap-temperature': ('微盘温度', '分'),
    'margin-guarantee': ('两融担保比例', '%'),
    'red-bond-spread': ('红利股债利差', '个百分点'),
    'growth-dividend': ('创红比', ''),
    'star-dividend': ('科创红利比', ''),
    'calendar': ('交易日历', '天'),
}
LOG = logging.getLogger(__name__)


def observation(state, key, today):
    if key == 'calendar':
        gap = first_uncovered_day(today, horizon_days=46)
        return (today, (gap - today).days) if gap else None
    points = recent_observations(state, key, today, 1)
    return points[0] if points else None


def recent_observations(state, key, today, limit, request=None):
    """Newest first, within a single series and calculation method."""
    if key in ('market-sentiment', 'market-crowding', 'microcap-temperature'):
        if not state.cache.settings.cache_enabled:
            return []
        with state.cache.session(key) as session:
            if key == 'microcap-temperature':
                rows = MicrocapRepository(session).history(today)
                return [(r.trade_date, float(r.score * 100)) for r in reversed(rows[-limit:])]
            heat = key == 'market-sentiment'
            model = MarketSentiment if heat else MarketCrowding
            stmt = select(model).where(model.trade_date <= today)
            if not heat:
                stmt = stmt.where(model.top_pct == Decimal('0.05'))
            provenance = (
                history_provenance(request, 'heat' if heat else 'crowding')
                if request is not None
                else None
            )
            points = []
            method = None
            for row in session.scalars(stmt.order_by(model.trade_date.desc()).limit(limit)):
                if provenance:
                    current = provenance(row)
                    if method is not None and current != method:
                        break
                    method = current
                points.append((row.trade_date, float(row.ratio * 100)))
            return points
    if key == 'red-bond-spread':
        with state.red_bond_spread.db() as db:
            rows = db.execute(
                'SELECT trade_date, dividend_yield,bond_yield FROM observations '
                'WHERE trade_date<=? ORDER BY trade_date DESC LIMIT ?',
                (str(today), limit),
            )
            return [(day, float(Decimal(dividend) - Decimal(bond))) for day, dividend, bond in rows]
    if key == 'margin-guarantee':
        with state.margin_guarantee.db() as db:
            return db.execute(
                'SELECT trade_date, ratio FROM points WHERE trade_date<=? '
                'ORDER BY trade_date DESC LIMIT ?',
                (str(today), limit),
            ).fetchall()
    return ratio_points(state.growth_dividend, key, limit, consistent=request is not None)


def ratio_points(service, key, limit, *, consistent):
    from app.services.growth_dividend import close_cutoff, now
    from app.services.growth_dividend_import import SOURCES
    from app.services.growth_dividend_source import INDEXES

    index = next(
        i for i in INDEXES if i.key == ('chinext' if key == 'growth-dividend' else 'star50')
    )
    with service.db() as db:
        rows = db.execute(
            'SELECT a.trade_date,a.close,b.close,a.source,b.source FROM points a '
            'JOIN points b ON a.trade_date=b.trade_date AND b.code=? '
            'WHERE a.code=? AND a.trade_date BETWEEN ? AND ? ORDER BY a.trade_date DESC',
            ('000922', index.code, str(index.first_date), str(close_cutoff(now()))),
        )
        points = []
        method = None
        for day, price, base, source, other in rows:
            if source in SOURCES and other in SOURCES and base:
                if consistent and method and method != (source, other):
                    break
                method = (source, other)
                points.append((day, round(price / base, 8)))
                if len(points) == limit:
                    break
    return points


def research_readings(request, keys, limit):
    """Only the requested metrics. Missing, unreadable and valid zero are distinct."""
    today = china_today()
    result = {}
    for key in keys:
        try:
            points = recent_observations(request.app.state, key, today, limit, request)
            series = [
                dict(day=str(day), value=value)
                for day, value in reversed(points)
                if math.isfinite(value)
            ]
            if series:
                result[key] = {**series[-1], 'history': series}
        except (
            CacheUnavailable,
            SQLAlchemyError,
            sqlite3.Error,
            ValueError,
            OSError,
            ArithmeticError,
        ):
            result[key] = {'unavailable': True}
            LOG.warning('Research series unavailable metric=%s', key)
    return result


def readings(state, keys):
    today = china_today()
    result = {}
    for key in keys:
        try:
            point = observation(state, key, today)
            if point and math.isfinite(point[1]):
                result[key] = dict(day=str(point[0]), value=point[1])
        except (CacheUnavailable, SQLAlchemyError, sqlite3.Error, ValueError, OSError):
            LOG.warning('Research reading unavailable metric=%s', key)
    return result


def initialize(db):
    db.execute(
        'CREATE TABLE IF NOT EXISTS research_rules('
        'metric TEXT PRIMARY KEY, config TEXT NOT NULL, revision TEXT NOT NULL, '
        'last_state TEXT, sent REAL, day TEXT)'
    )


def rules(db):
    initialize(db)
    return {
        r['metric']: dict(
            json.loads(r['config']), revision=r['revision'], state=r['last_state'], day=r['day']
        )
        for r in db.execute('SELECT * FROM research_rules')
    }


def save_rule(db, metric, config):
    config = config.copy()
    initialize(db)
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT revision FROM research_rules WHERE metric=?', (metric,)).fetchone()
        if (row[0] if row else None) != config.pop('revision'):
            return False
        db.execute(
            'INSERT OR REPLACE INTO research_rules(metric,config,revision) VALUES(?,?,?)',
            (metric, json.dumps(config), uuid.uuid4().hex),
        )
    return True


def alert_state(metric, value, rule):
    if metric == 'calendar':
        return str(next(n for n in (0, 7, 15, 30, 45) if value <= n))
    if rule.get('low') is not None and value < rule['low']:
        return 'low'
    if rule.get('high') is not None and value > rule['high']:
        return 'high'
    return 'normal'


def evaluate(db, metric, rule, point, now):
    from app.services.collection_notifications import _OUTBOXES

    value, day = point['value'], point['day']
    current = alert_state(metric, value, rule)
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute(
            'SELECT * FROM research_rules WHERE metric=? AND revision=?', (metric, rule['revision'])
        ).fetchone()
        if not row or (row['day'] and row['day'] > day):
            return
        previous = row['last_state']
        notify = current != previous and (current != 'normal' or (previous and rule['recovery']))
        if (
            notify
            and metric != 'calendar'
            and row['sent']
            and now < row['sent'] + rule['cooldown'] * 3600
        ):
            return
        if notify:
            title, unit = NAMES[metric]
            label = {'low': '低于下限', 'high': '高于上限', 'normal': '恢复区间'}.get(current)
            if metric == 'calendar':
                text = f'交易日历预警 · {day} · 距未覆盖日期还有{value}天，请核验交易所公告。'
            else:
                text = f'指标提醒 · {title} · {label} · {value:.4f}{unit} · 数据日期 {day}'
            run = rule['revision'] + '-' + uuid.uuid4().hex
            for channel, table in _OUTBOXES.items():
                if rule[channel]:
                    db.execute(
                        f'INSERT INTO {table}(task,run,message,status) VALUES(?,?,?,?)',
                        ('alert:' + metric, run, text, 'pending'),
                    )
        if notify or current != previous or day != row['day']:
            db.execute(
                'UPDATE research_rules SET last_state=?, sent=?, day=? WHERE metric=?',
                (current, now if notify else row['sent'], day, metric),
            )


def tick(state):
    from app.services.collection_notifications import _database

    with closing(_database(state.accounts.settings)) as db:
        active = {k: v for k, v in rules(db).items() if v['telegram'] or v['feishu']}
        for key, point in readings(state, active).items():
            if key != 'calendar' and date.fromisoformat(point['day']) < china_today() - timedelta(
                days=10
            ):
                continue
            evaluate(db, key, active[key], point, time.time())


def run(state, stop):
    while not stop.wait(60):
        try:
            tick(state)
        except Exception as exc:
            LOG.warning('Research alert check unavailable type=%s', type(exc).__name__)
