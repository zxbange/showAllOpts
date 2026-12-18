import sqlite3
from contextlib import closing
from datetime import date
from types import SimpleNamespace

import test_cache
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.collection_notifications import _database
from app.services.research_alerts import alert_state, evaluate, rules, save_rule
from app.services.research_history import archive, compare_selection, coverage, rotation

cached = test_cache.cached


def test_snapshot_views(cached, engine):
    settings, cache = cached
    cache.refresh('industry-momentum', background=False)
    with TestClient(create_app(settings, engine)) as client:
        base = '/api/v1/research/'
        for path in (
            'summary',
            'calendar',
            'audit',
            'alerts',
            'selection?group=3',
            'selection?group=value',
        ):
            response = client.get(base + path)
            assert response.status_code == 200, response.text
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
