"""Daily same-date CSI D/P2 minus ten-year ChinaBond yield, stored atomically."""

import json
import logging
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import httpx
import portalocker

from app.services.collection_calendar import CHINA, automatic_collection_allowed, latest_due_slot
from app.services.collection_errors import safe_error
from app.services.collection_lifecycle import is_running, start_worker, try_lease
from app.services.collection_notifications import emit_collection_result
from app.services.collection_outcomes import record_outcome
from app.services.holdings_calendar import trading_day
from app.services.red_bond_metrics import summarize
from app.services.red_bond_source import SpreadSourceError, fetch_bond, fetch_csi
from app.services.system_configuration import task_config
from app.services.system_runtime import source_client

LOG = logging.getLogger(__name__)
KEY = 'red-bond-spread'
TASK = 'red_bond_spread'


class SpreadNotReady(SpreadSourceError):
    pass


def _now():
    return datetime.now(timezone.utc)


class RedBondSpread:
    def __init__(self, settings, *, client_factory=None):
        self.settings = settings
        self.root = settings.log_path / 'market-data' / KEY
        self.root.mkdir(parents=True, exist_ok=True)
        self.client_factory = client_factory or (
            lambda: source_client(
                settings, timeout=httpx.Timeout(45, connect=15), follow_redirects=False
            )
        )
        self.stop_event = threading.Event()
        self.scheduler = self.worker = None
        with self.db() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS observations (
                    trade_date TEXT PRIMARY KEY,
                    dividend_yield TEXT NOT NULL,
                    bond_yield TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS state (
                    id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL
                );
                INSERT OR IGNORE INTO state VALUES(1,'{}');
                """
            )

    @contextmanager
    def db(self):
        connection = sqlite3.connect(self.root / 'history.sqlite3', timeout=15)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def acquire(self):
        lock = portalocker.Lock(
            str(self.root / 'collection.lock'),
            timeout=0,
            flags=portalocker.LOCK_EX | portalocker.LOCK_NB,
        )
        return try_lease(lock, portalocker.exceptions.LockException)

    def running(self):
        return is_running(self.acquire)

    def _state(self, db):
        return json.loads(db.execute('SELECT payload FROM state WHERE id=1').fetchone()[0])

    def _save(self, db, state):
        db.execute(
            'UPDATE state SET payload=? WHERE id=1', (json.dumps(state, ensure_ascii=False),)
        )

    def status(self):
        with self.db() as db:
            state = self._state(db)
        state['running'] = self.running()
        if not state['running'] and state.get('active'):
            state['error'] = '上次采集已中断，保留已发布数据。'
        state['cancelling'] = False
        return state

    def history(self):
        with self.db() as db:
            rows = [
                dict(row) for row in db.execute('SELECT * FROM observations ORDER BY trade_date')
            ]
        points = [
            dict(
                trade_date=row['trade_date'],
                dividend_yield=float(row['dividend_yield']),
                bond_yield=float(row['bond_yield']),
                updated_at=row['updated_at'],
            )
            for row in rows
        ]
        return {'points': points, 'latest': summarize(points), 'status': self.status()}

    def refresh(self, background=True, *, moment=None, scheduled=False):
        moment = moment or _now()
        config = task_config(self.settings, TASK)
        slot = latest_due_slot(moment, config['times'], is_open=trading_day)
        if slot is None or (
            scheduled
            and (
                not config['enabled']
                or not automatic_collection_allowed(moment)
                or slot.date() != moment.astimezone(CHINA).date()
            )
        ):
            return False
        lease = self.acquire()
        if lease is None:
            return False
        try:
            with self.db() as db:
                state = self._state(db)
                if scheduled and state.get('scheduled_slot') == slot.isoformat():
                    retry_at = state.get('scheduled_retry_at')
                    if not retry_at or moment < datetime.fromisoformat(retry_at):
                        lease.release()
                        return False
                state.update(
                    active=True,
                    last_attempt_at=moment.isoformat(),
                    error=None,
                    run_id=uuid.uuid4().hex,
                    target_date=str(slot.date()),
                    stage='读取官方数据',
                )
                if scheduled:
                    previous = (
                        state.get('scheduled_attempts', 0)
                        if state.get('scheduled_slot') == slot.isoformat()
                        else 0
                    )
                    state.update(
                        scheduled_slot=slot.isoformat(),
                        scheduled_attempts=previous + 1,
                        scheduled_retry_at=None,
                    )
                self._save(db, state)
            if background:
                start_worker(
                    self._collect,
                    name=TASK,
                    assign=lambda thread: setattr(self, 'worker', thread),
                    args=(lease, state, slot.date(), scheduled),
                )
            else:
                self._collect(lease, state, slot.date(), scheduled)
        except BaseException:
            lease.release()
            raise
        return True

    def _collect(self, lease, state, target, scheduled):
        outcome, changed, detail = 'failed', 0, None
        stage = 'fetch'
        try:
            with self.client_factory() as client:
                equity = {day: value for day, value in fetch_csi(client).items() if day <= target}
                if target not in equity:
                    raise SpreadNotReady('中证尚未发布目标交易日股息率')
                bond = fetch_bond(client, min(equity), max(equity))
            if self.stop_event.is_set():
                raise RuntimeError('采集已中断')
            for day in equity:
                if trading_day(day) is False:
                    raise SpreadSourceError('中证估值包含非交易日')
            day = min(equity)
            while day <= target:
                if trading_day(day) is True and day not in equity:
                    raise SpreadSourceError('中证估值最近窗口存在缺口')
                day += timedelta(days=1)
            if not equity.keys() <= bond.keys():
                raise SpreadNotReady('中债缺少与中证估值同日的收益率')
            stamp = _now().isoformat()
            stage = 'database_write'
            with self.db() as db:
                for day in sorted(equity):
                    values = str(equity[day]), str(bond[day])
                    old = db.execute(
                        'SELECT dividend_yield,bond_yield FROM observations WHERE trade_date=?',
                        (str(day),),
                    ).fetchone()
                    if old is not None and tuple(old) == values:
                        continue
                    db.execute(
                        'INSERT INTO observations VALUES(?,?,?,?) ON CONFLICT(trade_date) DO UPDATE SET '
                        'dividend_yield=excluded.dividend_yield,bond_yield=excluded.bond_yield,updated_at=excluded.updated_at',
                        (str(day), *values, stamp),
                    )
                    changed += 1
                state.update(active=False, stage='采集完成', last_success_at=stamp, error=None)
                self._save(db, state)
            outcome = 'success'
        except Exception as exc:
            changed = 0
            not_ready = isinstance(exc, SpreadNotReady)
            detail = safe_error(
                exc,
                stage=stage,
                trade_date=str(target),
                code='red_bond_target_not_ready' if not_ready else None,
            )
            if not_ready and scheduled and state.get('scheduled_attempts', 0) < 3:
                state['scheduled_retry_at'] = (
                    datetime.fromisoformat(state['last_attempt_at']) + timedelta(minutes=30)
                ).isoformat()
            state.update(active=False, stage='采集失败', error='官方数据暂不可核实，保留上次结果。')
            with self.db() as db:
                self._save(db, state)
            LOG.warning('Red bond collection failed target=%s type=%s', target, type(exc).__name__)
        finally:
            try:
                record_outcome(
                    self.settings,
                    KEY,
                    outcome=outcome,
                    run_key=state['run_id'],
                    trigger='scheduled' if scheduled else 'manual',
                    error_details=detail,
                )
                latest = self.history()['latest']
                summary = []
                if latest:
                    summary = [
                        f'已发布日期：{latest["trade_date"]}',
                        f'中证红利股息率：{latest["dividend_yield"]:.2f}%',
                        f'10年国债收益率：{latest["bond_yield"]:.4f}%',
                        f'股债利差：{latest["spread"]:.4f}个百分点',
                        f'已有样本分位：{latest["sample_percentile"]:.1f}% '
                        f'（{latest["sample_start"]}至{latest["trade_date"]}，{latest["sample_count"]}个交易日）',
                    ]
                    if latest['change'] is not None:
                        summary.append(f'较前观测日：{latest["change"]:+.4f}个百分点')
                    for years in (5, 10):
                        rank = latest[f'percentile_{years}y']
                        summary.append(
                            f'近{years}年分位：' + ('历史不足' if rank is None else f'{rank:.1f}%')
                        )
                emit_collection_result(
                    self.settings,
                    TASK,
                    scheduled=scheduled,
                    run_key=state['run_id'],
                    outcome=outcome,
                    changed_count=changed,
                    summary=summary,
                    data_date=str(target),
                    error_details=detail,
                    retrying=scheduled and bool(state.get('scheduled_retry_at')),
                )
            finally:
                lease.release()

    def tick(self, moment=None):
        return self.refresh(moment=moment, scheduled=True)

    def start(self):
        if self.scheduler and self.scheduler.is_alive():
            return
        self.stop_event.clear()

        def loop():
            while not self.stop_event.is_set():
                try:
                    self.tick()
                except Exception as exc:
                    LOG.warning('Red bond scheduler failed type=%s', type(exc).__name__)
                self.stop_event.wait(30)

        start_worker(
            loop, name=TASK + '-scheduler', assign=lambda thread: setattr(self, 'scheduler', thread)
        )

    def stop(self):
        self.stop_event.set()
        for thread in (self.scheduler, self.worker):
            if thread:
                thread.join(timeout=5)
