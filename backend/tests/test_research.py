import sqlite3
from contextlib import closing
from datetime import date, datetime
from types import SimpleNamespace

import test_cache
from fastapi.testclient import TestClient

from app.main import create_app
from app.models.sentiment import MarketSentiment
from app.services.collection_notifications import _database
from app.services.research_alerts import alert_state, evaluate, rules, save_rule
from app.services.research_history import (
    archive,
    compare_selection,
    coverage,
    rotation,
    stock_selection,
)

cached = test_cache.cached


def test_snapshot_views(cached, engine, session):
    session.add(
        MarketSentiment(
            trade_date=date(2026, 1, 5),
            ratio=0.5,
            above_count=5,
            eligible_count=10,
            universe_count=11,
            updated_at=datetime(2026, 1, 5, 16),
        )
    )
    session.commit()
    settings, cache = cached
    cache.refresh('industry-momentum', background=False)
    cache.refresh('market-sentiment', background=False)
    with TestClient(create_app(settings, engine)) as client:
        base = '/api/v1/research/'
        for path in (
            'summary',
            'history?metric=market-sentiment',
            'stocks/600001.XSHG',
            'calendar',
            'audit',
            'alerts',
            'selection?group=3',
            'selection?group=value',
        ):
            response = client.get(base + path)
            assert response.status_code == 200, response.text
        report = client.get(base + 'summary').json()
        series = client.get(base + 'history?metric=market-sentiment').json()
        assert series == [{'day': '2026-01-05', 'value': 50.0}]
        assert series[-1]['value'] == report['market-sentiment']['value']
        assert report['market-crowding'] == {'unavailable': True}
        assert client.get(base + 'history?metric=market-crowding').status_code == 503
        assert client.get(base + 'stocks/unknown').status_code == 422
        assert client.get(base + 'history?metric=calendar').status_code == 422
        assert client.get(base + 'history?metric=personal-holdings').status_code == 422
        assert len(client.get(base + 'stocks/600001').json()) == 5
        data = client.get(base + 'rotation?module=industry-momentum').json()
        assert data['items'][0]['changes']['1'] == 0
        brief = client.get(base + 'rotation?module=industry-momentum&compact=true').json()
        assert brief['items'][0]['changes'] == {'1': 0, '5': None}
        assert client.get(base + 'audit?full=true').json()['industry-momentum']['count'] == 2
        path = base + 'alerts/market-sentiment'
        assert client.put(path, json={'telegram': True}).status_code == 422
        data = client.put(path, json={'low': 25}).json()
        assert client.put(path, json={'low': 35}).status_code == 409
        assert client.put(path, json={'revision': data['revision']}).status_code == 200


def test_etf_share_link_requires_the_full_catalog_code():
    from app.schemas.etf_heat import HeatHistory

    def group(code):
        return HeatHistory(
            code=code, name='test', end_date=date(2026, 1, 5), fund=None, points=[]
        ).model_dump()['share_group']

    assert group('510300.XSHG') == 'hs300'
    assert group('510300.XSHE') is None
    assert group('510300') is None


def test_stock_profile_uses_code_exchange_and_snapshot_baseline():
    with closing(sqlite3.connect(':memory:')) as db:
        row = dict(code='600001', exchange='SH', rank=4, yield_pct=5, pe=None)
        archive(db, 'db', '3', '01', 'v1', [row])

        def state(code):
            return stock_selection(db, 'db', '3', 'v1', code)

        assert state('600001.XSHG')['state'] == 'baseline'
        assert state('600001.XSHE')['state'] == 'absent'
        assert stock_selection(db, 'other', '3', 'v1', '600001')['state'] == 'unknown'
        archive(db, 'db', '3', '02', 'v1', [dict(row, rank=2)])
        assert state('600001')['state'] == 'retained'
        assert state('600001')['previous_rank'] == 4
        archive(db, 'db', '3', '03', 'v1', [])
        assert state('600001')['state'] == 'exited'
        assert state('600001')['rank'] is None
        assert state('600001')['previous_rank'] == 2


def test_history_stops_at_source_change_but_latest_alert_keeps_its_value(monkeypatch):
    from contextlib import nullcontext

    from app.services import research_alerts

    values = [SimpleNamespace(trade_date=date(2026, 1, day), ratio=day / 10) for day in (6, 5, 4)]
    session = SimpleNamespace(scalars=lambda stmt: values)
    cache = SimpleNamespace(
        settings=SimpleNamespace(cache_enabled=True), session=lambda key: nullcontext(session)
    )
    state = SimpleNamespace(cache=cache)
    monkeypatch.setattr(
        research_alerts,
        'history_provenance',
        lambda request, kind: (
            lambda row: {'source': 'joinquant' if row.trade_date.day == 6 else 'sina'}
        ),
    )
    key = 'market-sentiment'
    request = SimpleNamespace(app=SimpleNamespace(state=state))
    assert research_alerts.research_readings(request, [key], 12)[key]['history'] == [
        {'day': '2026-01-06', 'value': 60.0}
    ]
    assert research_alerts.readings(state, [key])[key] == {'day': '2026-01-06', 'value': 60.0}


def test_series_boundaries_and_real_zero(monkeypatch):
    from app.services import research_alerts

    def observations(state, key, today, limit, request):
        if key == 'margin-guarantee':
            raise sqlite3.OperationalError()
        if key == 'red-bond-spread':
            return [('2026-01-02', 0), ('2026-01-01', 1)]
        return []

    monkeypatch.setattr(research_alerts, 'recent_observations', observations)
    result = research_alerts.research_readings(
        SimpleNamespace(app=SimpleNamespace(state=None)),
        ['red-bond-spread', 'margin-guarantee', 'growth-dividend'],
        12,
    )
    assert result['red-bond-spread']['value'] == 0
    assert result['red-bond-spread']['history'][0]['value'] == 1
    assert result['margin-guarantee'] == {'unavailable': True}
    assert 'growth-dividend' not in result


def test_history_isolation_and_corrections():
    with closing(sqlite3.connect(':memory:')) as db:
        for day, codes in [('01', 'ABC'), ('02', 'D'), ('02', 'BE')]:
            archive(db, 'db', 'value', day, 'v1', [dict(code=code) for code in codes])
        assert not compare_selection(db, 'other', 'value', 'v1')['dates']
        assert not compare_selection(db, 'db', 'value', 'v2')['dates']
        assert compare_selection(db, 'db', 'value', 'v1', '01')['items'][0]['state'] == 'baseline'
        result = compare_selection(db, 'db', 'value', 'v1')
        assert [r['state'] for r in result['items']] == ['retained', 'entered']
        assert [r['code'] for r in result['exited']] == ['A', 'C']
        db.rollback()
        assert not compare_selection(db, 'db', 'value', 'v1')['dates']


def test_compact_rotation_compares_full_previous_universe():
    points = [(d, str(i), 'name', i if d == 21 else -i) for d in range(1, 22) for i in range(25)]
    full = rotation(points)
    brief = rotation(points, compact=True)
    assert brief['dates'] == full['dates'][:6]
    assert len(brief['items']) == 10
    assert brief['items'][0]['changes'] == {1: 24, 5: 24}
    for short, original in zip(brief['items'], full['items'][:10], strict=True):
        assert short == {
            **{k: original[k] for k in ('code', 'rank', 'name')},
            'changes': {k: original['changes'][k] for k in (1, 5)},
        }


def test_rotation_and_gaps():
    result = rotation([(1, 'A', 'A', None), (2, 'B', 'B', 1), (2, 'A', 'A', 1)])
    assert result['items'][0]['code'] == 'A'
    assert result['items'][0]['changes'][1] is None
    assert coverage([date(2026, 1, 5), date(2026, 1, 7)])['missing'] == [date(2026, 1, 6)]
    assert coverage([date(2027, 1, 1)])['unknown_days'] == 1


def test_alert_channels_cooldown_and_recovery(tmp_path):
    metric = 'market-sentiment'
    assert [alert_state('calendar', n, {}) for n in [45, 29, 14, 7, 0]] == [
        '45',
        '30',
        '15',
        '7',
        '0',
    ]
    with closing(_database(SimpleNamespace(log_path=tmp_path))) as db:
        config = dict(
            low=20, high=80, cooldown=1, recovery=True, telegram=True, feishu=False, revision=None
        )
        assert save_rule(db, metric, config)
        assert not save_rule(db, metric, config)
        rule = rules(db)[metric]
        for now, value, expected in [(1, 90, 1), (2, 90, 1), (3, 60, 1), (3602, 60, 2)]:
            evaluate(db, metric, rule, dict(day='2026-12-18', value=value), now)
            assert db.execute('SELECT COUNT(*) FROM outbox').fetchone()[0] == expected
            assert not db.execute('SELECT * FROM outbox_feishu').fetchall()


def test_held_symbols_and_selection_are_matched_locally(cached, engine):
    from app.api.routes.research import DIVIDEND_RULE
    from app.core.database import database_identity
    from app.services.system_configuration import database_config

    settings, _ = cached
    with TestClient(create_app(settings, engine)) as client:
        state = client.app.state
        monitor = state.personal_holdings
        monitor.configure(
            dict(
                host='db.test',
                port=3306,
                database='stocks',
                username='reader',
                password='test-only-secret',
                table='positions',
            )
        )
        with monitor.db() as db:
            snapshot = monitor.state(db)
            snapshot['rows'] = [dict(name='模拟', code='600001', strategy2='A', amt='3')]
            monitor.write(db, snapshot)
        with state.dividend_collection.db() as db:
            archive(
                db,
                database_identity(database_config(settings)),
                'bank',
                '2026-01-06',
                DIVIDEND_RULE,
                [dict(code='600001.XSHG')],
            )
        response = client.get('/api/v1/research/overlap')
        assert response.status_code == 200, response.text
        assert response.json()['items'][0]['matched'] == ['bank']
        assert 'strategy2' not in response.text
