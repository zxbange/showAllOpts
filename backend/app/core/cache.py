from app.services.collection_errors import safe_error as public_error
from app.services.collection_calendar import automatic_collection_allowed, manual_failure_isolated
from app.core.database import VersionedDatabase, database_identity
"""Shared persistent SQLite snapshots. Only refresh jobs read the source database."""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
from app.core.diagnostics import diagnostic_details
import os
import shutil
import sqlite3
from pathlib import Path
import threading
import time
import uuid

import portalocker

from app.core.history_sync import MODULES as HISTORY_MODULES
from app.core.cache_schedule import CacheSchedule
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.core.cache_errors import failure_details, retryable_source_error
from app.core.cache_sync import sync_tables
from app.core.append_sync import APPEND_PARTITIONS, copy_append
from app.core.sync_progress import reporter, report
from app.core.ownership_sync import copy_ownership
from app.core.result_sync import MODULE_IDS as JOURNAL_MODULES, copy_results
from app.models.ownership import OwnershipStock, OwnershipReport, OwnershipHolders
from app.models.etf_heat import Heat, Pool
from app.models.momentum import IndustryMomentum
from app.models.crowding import MarketCrowding
from app.models.sentiment import MarketSentiment
from app.models.microcap import MicrocapTemperature
from app.models.etf import ETFShare
from app.models.breadth import MicrocapBreadth
from app.models.dividend import DividendSnapshot, DividendStock
from app.models.cash_cow import CashCowSnapshot

logger = logging.getLogger(__name__)
CHINA = timezone(timedelta(hours=8))
MODULES = {
    'industry-momentum': ('行业动量', (IndustryMomentum,)),
    'market-crowding': ('抱团拥挤度', (MarketCrowding,)),
    'market-sentiment': ('市场热度', (MarketSentiment,)),
    'microcap-temperature': ('微盘温度计', (MicrocapTemperature,)),
    # Price table is optional and reconciled by etf_sync; keep legacy cache identity stable.
    'etf-shares': ('ETF份额仪表盘', (ETFShare,)),
    'microcap-breadth': ('微盘新高新低', (MicrocapBreadth,)),
    'dividend-selection': ('高股息选股', (DividendSnapshot, DividendStock)),
    'cash-cow': ('奶牛股', (CashCowSnapshot,)),
    'etf-momentum': ('ETF动量热度', (Pool, Heat)),
    'institution-ownership': ('个股机构持仓', (OwnershipStock, OwnershipReport, OwnershipHolders)),
    **HISTORY_MODULES,
}


# These modules publish their local results as part of external collection.
# Keep MODULES stable for cache identities and internal publication, but do not
# offer a second database-import workflow in the synchronization center.
COLLECTOR_OWNED_MODULES = frozenset({
    'market-crowding', 'market-sentiment', 'growth-dividend',
    'valuation-ruler', 'dividend-selection', 'cash-cow', 'etf-shares',
})
DATABASE_SYNC_MODULES = {key: value for key, value in MODULES.items()
                         if key not in COLLECTOR_OWNED_MODULES}


def now():
    return datetime.now(CHINA)


def latest_slot(moment, daily_time):
    hour, minute = map(int, daily_time.split(':'))
    slot = moment.astimezone(CHINA).replace(hour=hour, minute=minute, second=0, microsecond=0)
    if moment < slot:
        slot -= timedelta(days=1)
    return slot


class SyncCancelled(Exception):
    """Manual cancellation, not a source failure."""


class CacheUnavailable(RuntimeError):
    pass


class SnapshotCache:
    def __init__(self, settings, source):
        self.settings = settings
        self.source = source
        self.unified_source = isinstance(source, VersionedDatabase)
        initial = settings.database_url
        self.legacy_target_identity = database_identity(dict(host=initial.host, port=initial.port or 3306, database=initial.database))
        schema = [(key, [(m.__tablename__, [(c.name, str(c.type)) for c in m.__table__.columns])
                         for m in models]) for key, (_, models) in MODULES.items() if key not in ('market-sentiment', 'cash-cow') and key not in HISTORY_MODULES]
        # Preserve the pre-existing cache namespace and ownership resume checkpoint.
        # Sentiment owns separate files; removing retired modules must not reset other snapshots.
        source_url = settings.database_url if self.unified_source else source.url
        identity = [source_url.drivername, source_url.host, source_url.port, source_url.database,
                    source_url.username, schema, 'provider-results-v2']
        key = hashlib.sha256(json.dumps(identity, ensure_ascii=True).encode()).hexdigest()[:20]
        if self.unified_source:
            # The source file may change between worker restarts. All workers
            # must keep the same lock/snapshot namespace and legacy provenance.
            marker_root = settings.log_path / 'system-configuration'
            marker_root.mkdir(parents=True, exist_ok=True, mode=0o700)
            marker = marker_root / 'cache-namespace.json'
            with portalocker.Lock(str(marker_root / 'cache-namespace.lock'), timeout=10):
                if marker.exists():
                    try:
                        saved = json.loads(marker.read_text())
                        key = saved['key']
                        if len(key) != 20 or any(c not in '0123456789abcdef' for c in key):
                            raise ValueError()
                        self.legacy_target_identity = saved['legacy_target']
                    except Exception:
                        raise CacheUnavailable('缓存来源标识损坏，请恢复配置；不会猜测旧快照来源') from None
                else:
                    temporary = marker.with_name('cache-namespace-' + uuid.uuid4().hex + '.tmp')
                    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(fd, 'w') as stream:
                        json.dump(dict(key=key, legacy_target=self.legacy_target_identity), stream)
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.replace(temporary, marker)
        self.root = settings.cache_path / key
        self.state_file = self.root / 'state.json'
        self.stop_event = threading.Event()
        self.scheduler = None
        self.worker = None
        self.schedule_floor = None
        self.schedule_revision = None
        self.schedule = CacheSchedule(settings)
        self.sync_notes = {}
        self.history_services = {}

    def target_identity(self):
        return self.source.target_identity() if self.unified_source else None

    def read_state(self):
        try:
            state = json.loads(self.state_file.read_text(encoding='utf-8'))
            return state if isinstance(state, dict) and isinstance(state.get('modules'), dict) else {'modules': {}}
        except (OSError, ValueError):
            return {'modules': {}}

    def write_state(self, state):
        temporary = self.root / ('state-' + uuid.uuid4().hex + '.tmp')
        try:
            with temporary.open('w', encoding='utf-8') as stream:
                json.dump(state, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            for attempt in range(20):
                try:
                    os.replace(temporary, self.state_file)
                    break
                except PermissionError:
                    # Windows readers can briefly prevent replacement of an open state file.
                    if attempt == 19:
                        raise
                    time.sleep(0.05)
        finally:
            temporary.unlink(missing_ok=True)

    def acquire(self):
        self.root.mkdir(parents=True, exist_ok=True)
        lock = portalocker.Lock(str(self.root / 'refresh.lock'), timeout=0,
                                 flags=portalocker.LOCK_EX | portalocker.LOCK_NB)
        try:
            lock.acquire()
            return lock
        except portalocker.exceptions.LockException:
            return None

    def refreshing(self):
        lock = self.acquire()
        if lock is None:
            return True
        lock.release()
        return False

    def cancel(self, run_id, module=None):
        state = self.read_state()
        if not self.refreshing() or state.get('run_id') != run_id or not run_id:
            return False
        if len(run_id) != 32 or any(c not in '0123456789abcdef' for c in run_id):
            return False
        if module is not None:
            if module not in MODULES or module not in state.get('pending', []):
                return False
        (self.root / ('cancel-' + run_id + ('-' + module if module else ''))).touch()
        return True

    def etf_configuration(self):
        # Resolve on every operation, including standalone refresh_cache.py runs.
        from app.services.etf_collection import ETFCollection
        return ETFCollection(self.settings).configuration

    def etf_reader_target(self):
        configuration = self.etf_configuration()
        config = configuration.reader_configuration()
        if config is None:
            return configuration, None, 'application-default', None
        identity = [config.get(key) for key in ('host', 'port', 'database', 'username')]
        fingerprint = hashlib.sha256(json.dumps(identity, ensure_ascii=True).encode()).hexdigest()
        return configuration, config, fingerprint, config.get('revision')

    @contextmanager
    def etf_source(self, target=None):
        from app.services.etf_configuration import ConfigurationFailure
        from app.services.system_configuration import SystemConfigurationError
        from app.services.database_sources import SourceError
        if not self.unified_source:
            yield self.source
            return
        try:
            configuration, config, _, _ = target or self.etf_reader_target()
            engine = self.source
        except (ConfigurationFailure, SystemConfigurationError, SourceError):
            raise CacheUnavailable('ETF 数据库配置不可用，请检查或恢复配置；不会读取旧数据源。') from None
        try:
            yield engine
        except (ConfigurationFailure, SystemConfigurationError, SourceError):
            raise CacheUnavailable('ETF 数据库连接不可用，请检查配置、网络与账号权限；不会读取旧数据源。') from None
        finally:
            pass

    def etf_snapshot_matches(self, path, identity):
        try:
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as connection:
                exists = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='etf_cache_source_v1'").fetchone()
                if not exists:
                    return identity == 'application-default'
                row = connection.execute('SELECT identity FROM etf_cache_source_v1 WHERE id=1').fetchone()
                return row is not None and row[0] == identity
        except sqlite3.Error:
            return False

    def snapshot_path(self, module, entry):
        if self.unified_source:
            from app.services.system_configuration import SystemConfigurationError
            try:
                if entry.get('database_target', self.legacy_target_identity) != self.target_identity():
                    return None
            except SystemConfigurationError:
                return None
        name = entry.get('file', '')
        if not name or Path(name).name != name or not name.startswith(module + '-') or not name.endswith('.sqlite'):
            return None
        path = self.root / name
        if not path.is_file():
            return None
        if module in HISTORY_MODULES:
            from app.core.history_sync import snapshot_matches, source_identity
            identity = source_identity(self.source)
            published = self.settings.log_path / 'market-data' / module / 'history.sqlite3'
            if not snapshot_matches(path, identity) or not snapshot_matches(published, identity):
                return None
        if module == 'etf-shares':
            from app.services.etf_configuration import ConfigurationFailure
            try:
                identity = self.etf_reader_target()[2]
            except ConfigurationFailure:
                return None
            if not self.etf_snapshot_matches(path, identity):
                return None
        return path

    def schedule_floor_for(self, plan, moment):
        if self.schedule_floor is None:
            return latest_slot(moment, plan['daily_time']).isoformat()
        if self.schedule_revision != plan['revision']:
            changed = datetime.fromisoformat(plan['changed_at']) if plan['changed_at'] else moment
            return latest_slot(changed, plan['daily_time']).isoformat()
        return self.schedule_floor

    def schedule_status(self):
        plan = self.schedule.read()
        moment = now()
        slot = latest_slot(moment, plan['daily_time'])
        if slot.isoformat() <= self.schedule_floor_for(plan, moment):
            slot += timedelta(days=1)
        attempted = self.read_state().get('scheduled_slot', '')
        while slot.date().isoformat() <= attempted[:10]:
            slot += timedelta(days=1)
        from app.services.holdings_calendar import trading_day
        for _ in range(370):
            day_state = trading_day(slot.date())
            if day_state is None:
                slot = None
                break
            if day_state:
                break
            slot += timedelta(days=1)
        else:
            slot = None
        return {'daily_time': plan['daily_time'], 'timezone': 'Asia/Shanghai',
                'next_refresh_at': slot.isoformat() if slot is not None and self.settings.cache_enabled and plan.get('enabled', self.settings.cache_auto_refresh) else None}

    def save_schedule(self, daily_time):
        self.schedule.save(daily_time, now)
        return self.schedule_status()

    def status(self, *, modules=None):
        schedule = self.schedule_status()
        if not self.settings.cache_enabled:
            return {'enabled': False, 'refreshing': False, 'manual_enabled': False,
                    **schedule,
                    'auto_refresh': False, 'modules': []}
        state = self.read_state()
        running = self.refreshing()
        items = []
        selected = DATABASE_SYNC_MODULES if modules is None else {module: MODULES[module] for module in modules}
        for module, (name, _) in selected.items():
            entry = state['modules'].get(module, {})
            items.append({'id': module, 'name': name, 'ready': self.snapshot_path(module, entry) is not None,
                          'updated_at': entry.get('updated_at'), 'last_attempt_at': entry.get('last_attempt_at'),
                          'rows': entry.get('rows'), 'error': entry.get('error'), 'sync_note': entry.get('sync_note'),
                          'progress': dict(entry.get('progress') or {},
                              status=('interrupted' if not running and (entry.get('progress') or {}).get('status') in ('running', 'waiting')
                                      else (entry.get('progress') or {}).get('status', 'idle')))})
        for item in items:
            progress = item['progress']
            item['cancelling'] = bool(running and state.get('run_id') and progress.get('status') in ('running', 'waiting') and (self.root / ('cancel-' + state['run_id'] + '-' + item['id'])).exists())
            if running and progress.get('status') == 'running' and progress.get('started_at'):
                progress['elapsed_seconds'] = max(0, round((now() - datetime.fromisoformat(progress['started_at'])).total_seconds()))
        return {'enabled': True, 'refreshing': running,
                'run_id': state.get('run_id') if running else None,
                'cancelling': bool(running and state.get('run_id') and (self.root / ('cancel-' + state['run_id'])).exists()),
                'manual_enabled': True,
                **schedule,
                'auto_refresh': self.schedule.read().get('enabled', self.settings.cache_auto_refresh), 'modules': items}

    @contextmanager
    def session(self, module):
        entry = self.read_state()['modules'].get(module, {})
        path = self.snapshot_path(module, entry)
        if path is None:
            if module in COLLECTOR_OWNED_MODULES:
                raise CacheUnavailable('本地数据尚未准备好，请在对应功能页面采集数据，或等待自动采集完成。')
            raise CacheUnavailable('本地数据尚未准备好，请查看数据同步状态，等待首次同步或手动同步。')
        engine = create_engine('sqlite:///file:' + path.as_posix() + '?mode=ro&uri=true', poolclass=NullPool)
        try:
            with Session(engine) as session:
                session.info['cache_updated_at'] = entry.get('updated_at', '')
                yield session
        finally:
            engine.dispose()

    def validate_module(self, module, target):
        if module == 'cash-cow':
            from app.repositories.cash_cow_validation import validate_snapshot
            validate_snapshot(target)
        if module == 'etf-momentum':
            from app.core.etf_snapshot import validate_etf_snapshot
            validate_etf_snapshot(target)

    def index_module(self, module, target):
        if module == 'industry-momentum':
            target.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_local_momentum_type_date ON industry_momentum (industry_type, trade_date)')
            target.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_local_momentum_history ON industry_momentum (industry_type, industry_code, trade_date)')

    def copy_module(self, module, full=False):
        if module in HISTORY_MODULES:
            from app.core.history_sync import copy_history
            return copy_history(self, module, full)
        if module in JOURNAL_MODULES:
            result = copy_results(self, module, full)
            if result is not None:
                return result
        if module == 'institution-ownership':
            result = copy_ownership(self, full)
            if result is not None:
                return result
        models = MODULES[module][1]
        filename = module + '-' + uuid.uuid4().hex + '.sqlite'
        path = self.root / filename
        previous = self.snapshot_path(module, self.read_state()['modules'].get(module, {}))
        if module == 'etf-shares':
            from app.core.etf_sync import copy_etf
            try:
                target = self.etf_reader_target()
                # A config save can occur between snapshot lookup and target lookup.
                if previous is not None and not self.etf_snapshot_matches(previous, target[2]):
                    previous = None
                with self.etf_source(target) as source:
                    result = copy_etf(self, path, previous, full, source=source, identity=target[2])
                current = self.etf_reader_target()
                if current[2:] != target[2:]:
                    raise CacheUnavailable('ETF 数据库配置已变更，请重新同步。')
                return result
            except BaseException:
                path.unlink(missing_ok=True)
                raise
        if module in APPEND_PARTITIONS:
            try:
                return copy_append(self, module, path, previous, full)
            except BaseException:
                # Also cover source transaction teardown failures after local commit.
                path.unlink(missing_ok=True)
                raise
        destination = create_engine('sqlite:///' + path.as_posix(), poolclass=NullPool)
        # 高股息本来就完整替换几十行；新建本地表也能自动接收采集器新增字段。
        incremental = previous is not None and not full and module != 'dividend-selection'
        try:
            report('准备本地快照', percent=5)
            if incremental:
                # Published files are immutable: copy locally before applying changes.
                shutil.copyfile(previous, path)
            tables = [model.__table__ for model in models]
            tables[0].metadata.create_all(destination, tables=tables)
            with self.source.connect() as source:
                if self.source.dialect.name == 'mysql':
                    source = source.execution_options(isolation_level='REPEATABLE READ')
                with source.begin(), destination.begin() as target:
                    if module == 'institution-ownership':
                        # Legacy fallback cannot certify an existing journal cursor.
                        target.exec_driver_sql('DROP TABLE IF EXISTS ownership_cache_cursor')
                    count = sync_tables(source, target, tables, module, incremental)
                    self.validate_module(module, target)
                    if module in JOURNAL_MODULES:
                        target.exec_driver_sql('DROP TABLE IF EXISTS result_sync_cursor_v1')
                        # Legacy files may carry the retired MIN/MAX certificate.
                        # A full key manifest, not those bounds, now certifies them.
                        target.exec_driver_sql('DROP TABLE IF EXISTS append_cache_cursor_v1')
                        target.exec_driver_sql('DROP TABLE IF EXISTS append_cache_version')
                    self.index_module(module, target)
            report('校验本地快照', percent=95)
            with destination.connect() as connection:
                if connection.exec_driver_sql('PRAGMA quick_check').scalar() != 'ok':
                    raise CacheUnavailable('Local snapshot validation failed')
            return filename, count
        except BaseException:
            destination.dispose()
            path.unlink(missing_ok=True)
            raise
        finally:
            destination.dispose()

    def copy_with_retry(self, module, full=False, *, check_cancel=None, retry=True, retry_allowed=None):
        from app.services.system_runtime import runtime_config
        attempts = runtime_config(self.settings)['database_sync']['attempts'] if retry else 1
        for attempt in range(1, attempts + 1):
            if check_cancel is not None:
                check_cancel()
            if self.stop_event.is_set():
                return None
            try:
                return self.copy_module(module, full=True) if full else self.copy_module(module)
            except Exception as exc:
                if self.stop_event.is_set():
                    return None
                if (not retryable_source_error(exc) or attempt == attempts
                        or (retry_allowed is not None and not retry_allowed())):
                    raise
                report('网络重试 {}/{}'.format(attempt + 1, attempts))
                delay = min(2 ** attempt, 16)
                code, _, frames = failure_details(exc)
                logger.warning('Cache refresh retry module=%s attempt=%s/%s code=%s delay_seconds=%s frames=%s',
                               module, attempt, attempts, code, delay, frames)
                # A failed copy was removed; retry opens a new source transaction and fresh local copy.
                if self.stop_event.wait(delay):
                    return None

    def outcome_has_data(self, module, entry):
        """A successful copy is not proof that the module has research data.

        Pool/stock catalogues alone are metadata, not ETF metrics or ownership
        observations. Inspect only immutable local snapshots, never the source.
        """
        tables = {
            'industry-momentum': ('industry_momentum',),
            'microcap-temperature': ('microcap_temperature',),
            'microcap-breadth': ('microcap_breadth',),
            'etf-momentum': ('etf_momentum_heat',),
            'institution-ownership': ('ownership_report', 'ownership_holders'),
        }.get(module, ())
        if not tables or not entry.get('rows'):
            return False
        try:
            path = self.snapshot_path(module, entry)
            if path is None:
                return False
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
                return any(db.execute('SELECT 1 FROM "' + table + '" LIMIT 1').fetchone()
                           is not None for table in tables)
        except (OSError, sqlite3.Error, ValueError):
            return False

    def _refresh_locked(self, lock, modules, reason, slot=None, full=False, preserve_pending=False,
                        release_lock=True):
        run_id = uuid.uuid4().hex
        marker = self.root / ('cancel-' + run_id)
        deferred, deferred_full = [], False
        isolated_manual = reason == 'manual' and manual_failure_isolated(now())
        run_errors = {}
        def record_terminal(module, entry, outcome=None):
            # Collector-owned cache publication must not mask source failures.
            if module not in DATABASE_SYNC_MODULES or reason not in {'manual', 'scheduled'}:
                return
            outcome = outcome or entry.get('progress', {}).get('status')
            if outcome not in {'complete', 'failed', 'cancelled', 'interrupted'}:
                return
            if outcome == 'complete' and not self.outcome_has_data(module, entry):
                outcome = 'unknown'
            try:
                from app.services.collection_outcomes import record_outcome
                record_outcome(self.settings, module, run_key=run_id + ':' + module,
                               outcome=outcome, trigger=reason, error_details=run_errors.get(module) if outcome == 'failed' else None)
            except Exception as exc:
                logger.warning('Cache outcome recording failed module=%s error_type=%s', module, type(exc).__name__)
        def check_cancel():
            if reason == 'scheduled' and not automatic_collection_allowed(now()):
                raise SyncCancelled()
            if marker.exists() or module_marker.exists():
                raise SyncCancelled()
        try:
            state = self.read_state()
            if preserve_pending:
                deferred = [item for item in state.get('pending', []) if item not in modules and item in MODULES]
                deferred_full = bool(deferred and state.get('pending_full'))
            state['run_id'] = run_id
            state['last_attempt_at'] = now().isoformat()
            # Keep deferred work durable throughout ETF-only refresh, including process death.
            state['pending'] = list(modules) + deferred
            state['pending_full'] = full or deferred_full
            state['pending_manual_isolated'] = isolated_manual or bool(deferred and state.get('pending_manual_isolated'))
            for module in modules:
                state['modules'].setdefault(module, {})['error'] = None
                if module == 'etf-shares':
                    state['modules'][module].pop('error_code', None)
                state['modules'][module]['progress'] = {'status': 'waiting', 'stage': '等待同步', 'processed': 0, 'percent': 0}
            if slot:
                state['scheduled_slot'] = max(state.get('scheduled_slot', ''), slot)
            self.write_state(state)
            for module in modules:
                if self.stop_event.is_set() or marker.exists() or (reason == 'scheduled' and not automatic_collection_allowed(now())):
                    break
                module_marker = self.root / ('cancel-' + run_id + '-' + module)
                entry = state['modules'].setdefault(module, {})
                if module_marker.exists():
                    entry['progress'].update(status='cancelled', stage='已取消排队')
                    state['pending'].remove(module)
                    self.write_state(state)
                    record_terminal(module, entry)
                    continue
                started = time.monotonic()
                entry['last_attempt_at'] = now().isoformat()
                entry['progress'] = {'status': 'running', 'stage': '连接数据库', 'processed': 0, 'percent': 0, 'started_at': now().isoformat()}
                self.write_state(state)
                last_progress_write = [0.0]
                last_progress_log = [0.0]
                def progress(stage, rows=0, percent=None):
                    check_cancel()
                    data = entry['progress']
                    stage_changed = stage != data.get('stage')
                    changed = percent is not None and percent > data.get('percent', 0)
                    if percent is not None:
                        data['percent'] = max(data.get('percent', 0), min(99, percent))
                    data.update(stage=stage, processed=data['processed'] + rows,
                                elapsed_seconds=round(time.monotonic() - started, 1))
                    if time.monotonic() - last_progress_write[0] >= 1 or changed or stage_changed:
                        self.write_state(state)
                        last_progress_write[0] = time.monotonic()
                    if time.monotonic() - last_progress_log[0] >= 30:
                        logger.info('Cache progress module=%s stage=%s processed=%s seconds=%.1f',
                                    module, stage, data['processed'], data['elapsed_seconds'])
                        last_progress_log[0] = time.monotonic()
                token = reporter.set(progress)
                logger.info('Cache refresh started module=%s reason=%s', module, reason)
                try:
                    check_cancel()
                    source_identity = self.target_identity()
                    result = self.copy_with_retry(module, full, check_cancel=check_cancel,
                                                  retry=not isolated_manual,
                                                  retry_allowed=lambda: not (reason == 'manual' and manual_failure_isolated(now())))
                    if result is None:
                        break  # Leave this module pending so a restart can resume it.
                    if module not in HISTORY_MODULES:
                        check_cancel()
                    filename, rows = result
                    if source_identity != self.target_identity():
                        raise CacheUnavailable("数据库目标已变更，请重新全量同步")
                    if filename != entry.get('file') or not entry.get('updated_at'):
                        entry['updated_at'] = now().isoformat()
                    entry.update(file=filename, rows=rows, error=None, sync_note=self.sync_notes.get(module))
                    if self.unified_source:
                        entry["database_target"] = source_identity
                    entry['progress'].update(status='complete', stage='同步完成', percent=100, elapsed_seconds=round(time.monotonic()-started, 1))
                    logger.info('Cache refresh complete module=%s rows=%s seconds=%.2f', module, rows, time.monotonic()-started)
                except SyncCancelled:
                    if marker.exists() or self.stop_event.is_set():
                        break
                    entry['error'] = None
                    entry['progress'].update(status='cancelled', stage='已停止，可手动重新同步')
                except Exception as exc:
                    run_errors[module] = public_error(exc, stage='database_sync')
                    if reason == 'manual' and manual_failure_isolated(now()):
                        state['pending_manual_isolated'] = True
                    if marker.exists():
                        break
                    if not module_marker.exists():
                        entry['progress'].update(status='failed', stage='同步失败，保留旧快照')
                        code, hint, frames = failure_details(exc)
                        if module == 'etf-shares':
                            entry['error_code'] = code
                        entry['error'] = '同步失败，保留上次成功数据。[{}] {}'.format(code, hint)
                        logger.error('Cache refresh failed module=%s error_type=%s code=%s hint=%s frames=%s',
                                     module, type(exc).__name__, code, hint, frames)
                finally:
                    reporter.reset(token)
                if module_marker.exists() and entry['progress']['status'] != 'complete':
                    entry['error'] = None
                    entry['progress'].update(status='cancelled', stage='已停止，可手动重新同步')
                    logger.info('Cache module cancelled module=%s run_id=%s', module, run_id)
                state['pending'].remove(module)
                self.write_state(state)
                record_terminal(module, entry)
            if marker.exists():
                cancelled = [item for item in state['pending'] if item in modules]
                for pending_module in cancelled:
                    pending_entry = state['modules'][pending_module]
                    pending_entry['error'] = None
                    pending_entry['progress'].update(status='cancelled', stage='已停止，可手动重新同步')
                state['pending'] = [item for item in state['pending'] if item not in cancelled]
                state['pending_full'] = deferred_full
                self.write_state(state)
                for pending_module in cancelled:
                    record_terminal(pending_module, state['modules'][pending_module])
                logger.info('Cache refresh cancelled run_id=%s', run_id)
            if self.stop_event.is_set():
                for pending_module in state['pending']:
                    pending_entry = state['modules'][pending_module]
                    if pending_module in modules and pending_entry.get('progress', {}).get('status') == 'running':
                        record_terminal(pending_module, pending_entry, 'interrupted')
            self.cleanup(state)
        finally:
            try:
                marker.unlink(missing_ok=True)
                for module in modules:
                    (self.root / ('cancel-' + run_id + '-' + module)).unlink(missing_ok=True)
            finally:
                if release_lock:
                    lock.release()

    def refresh(self, module=None, background=True, reason='manual', full=False):
        if reason == 'scheduled' and not automatic_collection_allowed(now()):
            return False
        if not self.settings.cache_enabled:
            raise CacheUnavailable('本地缓存未启用。')
        if module is not None and module not in MODULES:
            raise ValueError('Unknown cache module')
        daily_time = self.schedule.read()['daily_time']
        lock = self.acquire()
        if lock is None:
            return False
        selected = [module] if module else list(DATABASE_SYNC_MODULES)
        # Preserve unfinished work left by an interrupted process.
        state = self.read_state()
        pending = ([] if reason == 'scheduled' and state.get('pending_manual_isolated') else
                   [m for m in state.get('pending', []) if m in DATABASE_SYNC_MODULES])
        selected += [m for m in pending if m not in selected]
        full = full or bool(pending and state.get('pending_full'))
        slot = latest_slot(now(), daily_time).isoformat() if module is None else None
        if background:
            self.worker = threading.Thread(target=self._run_background, args=(lock, selected, reason, slot, full),
                                           name='cache-refresh', daemon=True)
            try:
                self.worker.start()
            except BaseException:
                lock.release()
                raise
        else:
            self._refresh_locked(lock, selected, reason, slot, full)
        return True

    def refresh_etf_collection(self, *, repair_start=None):
        """Publish only ETF changes; leave interrupted non-ETF work for its own run."""
        return self.publish_etf_collection(repair_start=repair_start).successful

    def publish_etf_collection(self, *, repair_start=None, expected_keys=(), full=False):
        """Prove the selected immutable snapshot really contains the committed ETF keys."""
        from app.core.etf_publication import ETFPublicationResult
        from app.core.etf_sync import publication_expected_keys, repair_window_start

        if not self.settings.cache_enabled:
            return ETFPublicationResult('direct_read')
        expected = frozenset(expected_keys)
        if expected:
            oldest = min(day for _, _, day in expected)
            repair_start = min(oldest, repair_start) if repair_start is not None else oldest
        lock = self.acquire()
        if lock is None:
            logger.info('ETF cache publication waiting reason=refresh_lock')
            return ETFPublicationResult('waiting_lock')
        try:
            state = self.read_state()
            full = full or bool('etf-shares' in (state.get('pending') or []) and state.get('pending_full'))
            token = repair_window_start.set(repair_start)
            expected_token = publication_expected_keys.set(expected)
            try:
                self._refresh_locked(lock, ['etf-shares'], 'etf-collection', full=full,
                                     preserve_pending=True, release_lock=False)
            finally:
                publication_expected_keys.reset(expected_token)
                repair_window_start.reset(token)
            result = self.verify_etf_publication(expected_keys=expected)
            if result.status == 'published':
                logger.info('ETF cache publication verified shares_through=%s prices_through=%s required_keys=%s',
                            result.latest_share_date or '-', result.latest_price_date or '-', len(expected))
            return result
        finally:
            lock.release()

    def etf_recent_gaps(self, expected_keys):
        """Bounded read of the published local snapshot; never use MySQL."""
        from app.core.etf_publication import missing_local_coverage

        if not self.settings.cache_enabled:
            return None
        entry = self.read_state().get('modules', {}).get('etf-shares', {})
        if entry.get('error') or entry.get('progress', {}).get('status') != 'complete':
            return None
        path = self.snapshot_path('etf-shares', entry)
        if path is None:
            return None
        engine = create_engine('sqlite:///file:' + path.as_posix() + '?mode=ro&uri=true', poolclass=NullPool)
        try:
            with engine.connect() as local:
                gaps = missing_local_coverage(local, expected_keys)
        finally:
            engine.dispose()
        current = self.read_state().get('modules', {}).get('etf-shares', {})
        if current.get('file') != entry.get('file') or self.snapshot_path('etf-shares', current) != path:
            return None
        return gaps

    def verify_etf_publication(self, *, expected_keys):
        """Read-only proof from the same immutable snapshot served by the API."""
        from sqlalchemy import func, select

        from app.core.etf_publication import (
            ETFPublicationResult,
            safe_publication_error,
            validate_local_coverage,
        )
        from app.models.etf import ETFPrice

        if not self.settings.cache_enabled:
            return ETFPublicationResult('direct_read')
        entry = self.read_state().get('modules', {}).get('etf-shares', {})
        if entry.get('error') or entry.get('progress', {}).get('status') != 'complete':
            code = safe_publication_error(entry.get('error_code')) or 'UNKNOWN'
            return ETFPublicationResult('failed', error_code=code)
        try:
            path = self.snapshot_path('etf-shares', entry)
            if path is None:
                return ETFPublicationResult('failed', error_code='ETF_SNAPSHOT_UNAVAILABLE')
            engine = create_engine('sqlite:///file:' + path.as_posix() + '?mode=ro&uri=true', poolclass=NullPool)
            try:
                with engine.connect() as local:
                    validate_local_coverage(local, expected_keys)
                    shares = local.scalar(select(func.max(ETFShare.trade_date)))
                    prices = local.scalar(select(func.max(ETFPrice.trade_date)))
            finally:
                engine.dispose()
            # During a cache-only reconciliation another process may change
            # the pointer. Its new snapshot must be checked separately.
            current = self.read_state().get('modules', {}).get('etf-shares', {})
            if current.get('file') != entry.get('file') or self.snapshot_path('etf-shares', current) != path:
                return ETFPublicationResult('failed', error_code='ETF_SNAPSHOT_UNAVAILABLE')
        except Exception as exc:
            code, _, _ = failure_details(exc)
            logger.warning('ETF cache publication receipt unavailable code=%s %s', code, diagnostic_details(exc))
            return ETFPublicationResult('failed', error_code=safe_publication_error(code) or 'UNKNOWN')
        return ETFPublicationResult('published', latest_share_date=shares.isoformat() if shares else None,
                                    latest_price_date=prices.isoformat() if prices else None,
                                    published_at=entry.get('updated_at'))

    def refresh_market_collection(self):
        """Publish daily aggregates, including repaired earlier dates, in isolation."""
        if not self.settings.cache_enabled:
            return True
        lock = self.acquire()
        if lock is None:
            return False
        modules = ['market-sentiment', 'market-crowding']
        # These aggregate tables are small. Full reconciliation also picks up
        # older repaired dates in the crowding table's append-oriented cache.
        self._refresh_locked(lock, modules, 'market-collection', full=True, preserve_pending=True)
        state = self.read_state().get('modules', {})
        return all(not state.get(module, {}).get('error') and
                   state.get(module, {}).get('progress', {}).get('status') == 'complete'
                   for module in modules)

    def _run_background(self, lock, selected, reason, slot, full):
        try:
            self._refresh_locked(lock, selected, reason, slot, full)
        except Exception as exc:
            logger.error('Cache refresh interrupted %s', diagnostic_details(exc))

    def cleanup(self, state):
        from app.core.ownership_baseline import cleanup_completed_baseline
        cleanup_completed_baseline(self, state)
        keep = {entry.get('file') for entry in state['modules'].values()}
        for path in self.root.glob('*.sqlite'):
            try:
                if path.name not in keep and time.time() - path.stat().st_mtime > 86400:
                    path.unlink()
            except OSError:
                pass

    def tick(self, moment=None):
        moment = moment or now()
        if not automatic_collection_allowed(moment):
            return
        if self.schedule.read().get('enabled') is False:
            return
        # Observe startup even while a manual/module sync holds refresh.lock. A
        # first successful lock after today's deadline must not look like a late
        # startup and discard a slot that became due while this worker was alive.
        # The schedule file is atomically replaced; re-read it under the schedule
        # lock below so a concurrent edit still uses its own changed_at boundary.
        if self.schedule_floor is None:
            plan = self.schedule.read()
            self.schedule_floor = self.schedule_floor_for(plan, moment)
            self.schedule_revision = plan['revision']
        # Claim a run while holding both locks; saves only take the short schedule lock,
        # so changing tomorrow's plan never waits for a long database transfer.
        lock = self.acquire()
        if lock is None:
            return
        try:
            with self.schedule.locked():
                plan = self.schedule.read()
                slot = latest_slot(moment, plan['daily_time']).isoformat()
                if not automatic_collection_allowed(datetime.fromisoformat(slot)):
                    lock.release()
                    return
                self.schedule_floor = self.schedule_floor_for(plan, moment)
                self.schedule_revision = plan['revision']
                state = self.read_state()
                # At most one claimed daily slot, even after changing its clock time.
                if slot <= self.schedule_floor or state.get('scheduled_slot', '')[:10] >= slot[:10]:
                    lock.release()
                    return
                selected, reason = list(DATABASE_SYNC_MODULES), 'scheduled'
                full = bool(not state.get('pending_manual_isolated') and any(m in DATABASE_SYNC_MODULES for m in state.get('pending', [])) and state.get('pending_full'))
                state['scheduled_slot'] = slot
                self.write_state(state)
        except BaseException:
            lock.release()
            raise
        self._refresh_locked(lock, selected, reason, slot, full)

    def start(self):
        if not self.settings.cache_enabled:
            return
        def loop():
            while not self.stop_event.is_set():
                try:
                    if self.schedule.read().get('enabled', self.settings.cache_auto_refresh):
                        self.tick()
                except Exception as exc:
                    logger.error('Cache scheduler failed %s', diagnostic_details(exc))
                self.stop_event.wait(30)
        self.scheduler = threading.Thread(target=loop, name='cache-scheduler', daemon=True)
        self.scheduler.start()

    def stop(self):
        self.stop_event.set()
        if self.scheduler:
            self.scheduler.join()
        if self.worker:
            self.worker.join()
