from app.services.collection_errors import safe_error as public_error
from app.services.collection_calendar import automatic_collection_allowed
from app.services.system_configuration import SystemConfiguration, task_config, window_open, next_window_time
"""Persistent social monitoring, independent of the market snapshot database."""
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import json
import logging
from app.core.diagnostics import diagnostic_details
import os
import random
import sqlite3
import threading
import time
import uuid

from cryptography.fernet import Fernet
import portalocker
import httpx

from app.services.social_sources import (fetch_posts, message_parts, PlatformIntervention,
                                         RateLimited, MonitoringDeferred)
from app.services.social_cube_sources import fetch_cube_rebalances
from app.services.social_cubes import CubeMonitorMixin, cube_monitoring_time, next_cube_check_time
from app.services.social_notifications import (NotificationMixin, enabled_channels, initial_delivery, aggregate_status,
    validate_webhook, NotificationSkipped, NotificationDeferred)

LOG = logging.getLogger(__name__)
# HTTPX logs request URLs at INFO, which would expose Telegram bot credentials.
logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)
CHINA = timezone(timedelta(hours=8))
POLL_INTERVAL_MIN = 600
POLL_INTERVAL_MAX = 960


def now():
    return datetime.now(CHINA).isoformat(timespec='seconds')


def night_time(moment):
    return moment.astimezone(CHINA).hour < 7


def next_check_time(moment, delay=0):
    moment = moment.astimezone(CHINA)
    if night_time(moment):
        return moment.replace(hour=7, minute=0, second=0, microsecond=0).timestamp()
    candidate = moment + timedelta(seconds=delay)
    if night_time(candidate):
        candidate = candidate.replace(hour=7, minute=0, second=0, microsecond=0)
    return candidate.timestamp()


def retention_cutoff(moment):
    """Keep last year's same date onward, with Feb 29 falling back to Feb 28."""
    day = moment.astimezone(CHINA).replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        return day.replace(year=day.year - 1)
    except ValueError:
        return day.replace(year=day.year - 1, day=28)


def published_time(value):
    try:
        moment = datetime.fromisoformat(str(value))
        return moment.replace(tzinfo=CHINA) if moment.tzinfo is None else moment.astimezone(CHINA)
    except (ValueError, TypeError):
        return None


class SocialMonitor(NotificationMixin, CubeMonitorMixin):
    def night_time(self, moment):
        return not window_open(self.settings, 'social', moment)

    def next_check_time(self, moment, delay=0):
        return next_window_time(self.settings, 'social', moment, delay)

    def cube_monitoring_time(self, moment):
        return automatic_collection_allowed(moment) and window_open(self.settings, 'social_cubes', moment, weekdays=True)

    def next_cube_check_time(self, moment, delay=0):
        from app.services.holdings_calendar import trading_day
        candidate = datetime.fromtimestamp(next_window_time(
            self.settings, 'social_cubes', moment, delay, weekdays=True), CHINA)
        for _ in range(370):
            day_state = trading_day(candidate.date())
            if day_state is None:
                return None
            if day_state:
                return candidate.timestamp()
            candidate = datetime.fromtimestamp(next_window_time(
                self.settings, 'social_cubes',
                (candidate + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0),
                weekdays=True), CHINA)
        return None

    @staticmethod
    def current_moment():
        return datetime.now(CHINA)

    def __init__(self, settings):
        self.settings = settings
        self._telegram_overlay = {}
        self.root = settings.log_path / 'social'
        self.root.mkdir(parents=True, exist_ok=True)
        # Serialize key creation across API workers. Never replace an existing key.
        with portalocker.Lock(str(self.root / 'key.lock'), timeout=10):
            key_path = self.root / 'secrets.key'
            if not key_path.exists():
                descriptor = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(descriptor, 'wb') as output:
                    output.write(Fernet.generate_key())
            self.cipher = Fernet(key_path.read_bytes())
        self.stop_event = threading.Event()
        self.thread = None
        with self.db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS config (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL);
                INSERT OR IGNORE INTO config VALUES(1, '{"enabled":false,"token":"","chat_id":"","weibo_cookie":"","xueqiu_cookie":"","next_check":0,"last_check":null,"last_error":null}');
                CREATE TABLE IF NOT EXISTS authors (
                    id INTEGER PRIMARY KEY, platform TEXT NOT NULL, uid TEXT NOT NULL,
                    name TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
                    initialized INTEGER NOT NULL DEFAULT 0, last_check TEXT, last_error TEXT,
                    UNIQUE(platform,uid));
                CREATE TABLE IF NOT EXISTS posts (
                    id INTEGER PRIMARY KEY, author_id INTEGER NOT NULL REFERENCES authors(id) ON DELETE CASCADE,
                    platform TEXT NOT NULL, uid TEXT NOT NULL, post_id TEXT NOT NULL,
                    payload TEXT NOT NULL, published_at TEXT NOT NULL, discovered_at TEXT NOT NULL,
                    status TEXT NOT NULL, next_part INTEGER NOT NULL DEFAULT 0,
                    sent_at TEXT, last_error TEXT, UNIQUE(platform,uid,post_id));
                CREATE INDEX IF NOT EXISTS posts_author ON posts(author_id,id);
                CREATE INDEX IF NOT EXISTS posts_recent ON posts(published_at DESC,id DESC);
                CREATE INDEX IF NOT EXISTS posts_platform_recent ON posts(platform,published_at DESC,id DESC);
                CREATE INDEX IF NOT EXISTS posts_author_recent ON posts(author_id,published_at DESC,id DESC);
            ''')
            self.init_cube_schema(db)
            db.execute('BEGIN IMMEDIATE')
            self.init_notification_schema(db)
            config = self.config(db)
            self.migrate_notifications(db, config)
            self.skip_disabled_deliveries(db, config)
            self.write_config(db, config)
            columns = {row['name'] for row in db.execute('PRAGMA table_info(authors)')}
            for name, definition in {'last_success_at': 'TEXT', 'scan_since': 'TEXT',
                                     'scan_page': 'INTEGER NOT NULL DEFAULT 1', 'added_at': 'TEXT', 'screen_name': 'TEXT',
                                     'name_checked_at': 'TEXT'}.items():
                if name not in columns:
                    db.execute(f'ALTER TABLE authors ADD COLUMN {name} {definition}')
            db.execute("UPDATE authors SET screen_name=(SELECT json_extract(p.payload,'$.name') FROM posts p "
                       "WHERE p.author_id=authors.id AND json_extract(p.payload,'$.name')<>authors.uid "
                       "AND json_extract(p.payload,'$.name')<>'' ORDER BY p.id DESC LIMIT 1) "
                       "WHERE screen_name IS NULL OR screen_name=''")

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.root / 'monitor.sqlite3', timeout=15)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def encode(self, value):
        return self.cipher.encrypt(value.encode()).decode() if value else ''

    def decode(self, value):
        return self.cipher.decrypt(value.encode()).decode() if value else ''

    def config(self, db):
        config = {'telegram_enabled': True, 'feishu_enabled': False, 'feishu_webhook': '', 'feishu_secret': '',
                **json.loads(db.execute('SELECT payload FROM config WHERE id=1').fetchone()[0])}
        schedule = task_config(self.settings, 'social')
        config.update(enabled=schedule['enabled'], interval_min=int(schedule['min_interval_minutes'] * 60),
                      interval_max=int(schedule['max_interval_minutes'] * 60))
        from app.services.system_integrations import integrations_config
        telegram = integrations_config(self.settings)['telegram']
        # Fernet encryption is randomized. A read must not appear to mutate
        # unchanged credentials or make in-flight queue guards observe a change.
        for key in ('token', 'chat_id'):
            desired = telegram[key]
            selected = None
            for encrypted in (config.get(key, ''), self._telegram_overlay.get(key, '')):
                try:
                    if self.decode(encrypted) == desired:
                        selected = encrypted
                        break
                except Exception:
                    continue
            if selected is None:
                selected = self.encode(desired)
            self._telegram_overlay[key] = selected
            config[key] = selected
        return config

    def write_config(self, db, value):
        db.execute('UPDATE config SET payload=? WHERE id=1', (json.dumps(value),))

    def update_config(self, changes, *, verified_platform=None):
        if any(changes.get(key) is not None for key in ('token', 'chat_id')):
            from app.services.system_configuration import SystemConfiguration
            if SystemConfiguration(self.settings).record() is not None:
                raise ValueError('请在系统配置页面修改 Telegram 凭据。')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            config = self.config(db)
            self.migrate_notifications(db, config)
            if any(changes.get(key) is not None for key in ('interval_min', 'interval_max')):
                intervals = {
                    'interval_min': config.get('interval_min', POLL_INTERVAL_MIN),
                    'interval_max': config.get('interval_max', POLL_INTERVAL_MAX),
                }
                intervals.update({key: changes[key] for key in intervals if changes.get(key) is not None})
                if any(type(value) is not int or not 60 <= value <= 86400 or value % 60
                       for value in intervals.values()):
                    raise ValueError('轮询间隔须为 1～1440 分钟的整数')
                if intervals['interval_min'] >= intervals['interval_max']:
                    raise ValueError('最小轮询间隔必须小于最大轮询间隔')
                # Keep the current round and in-flight task intact. Each platform
                # draws from the saved range when it starts its next round.
                config.update(intervals)
            for channel in ('telegram', 'feishu'):
                if changes.get(channel + '_enabled') is not None:
                    config[channel + '_enabled'] = changes[channel + '_enabled']
            if changes.get('feishu_webhook'):
                validate_webhook(changes['feishu_webhook'].strip())
            if changes.get('feishu_secret') is not None and len(changes['feishu_secret']) > 512:
                raise ValueError('飞书签名密钥不能超过 512 个字符。')
            for key in ('token', 'chat_id', 'weibo_cookie', 'xueqiu_cookie', 'feishu_webhook', 'feishu_secret'):
                if changes.get(key) is not None:
                    value = changes[key].strip()
                    config[key] = self.encode(value)
                    if key in ('weibo_cookie', 'xueqiu_cookie'):
                        platform = key.removesuffix('_cookie')
                        state = config.setdefault('platforms', {}).setdefault(platform, {})
                        if verified_platform == platform and value and state.get('login'):
                            state['verification_pending'] = True
                        state['login'] = dict(state='normal' if value and verified_platform == platform else
                                              'unknown' if value else 'logged_out',
                                              checked_at=now() if verified_platform == platform else None,
                                              source='scan' if verified_platform == platform else 'config')
                        if not value:
                            # Keep outstanding platform waits and restrictions across logout.
                            state.setdefault('logout_paused', not state.get('paused'))
                            state['paused'] = True
                            if not state.get('reason_code') and not state.get('retry_at'):
                                state.update(reason='已退出平台登录', reason_code='logged_out')
                        elif verified_platform == platform and state.pop('logout_paused', False):
                            state['paused'] = False
                        if verified_platform == platform and state.get('reason_code') in ('login_expired', 'login_redirect', 'logged_out'):
                            state.update(paused=False, reason=None, reason_code=None, retry_at=0, failures=0,
                                         http_status=None, incident_id=None, alert_sent_at=None)
                            config.get('platform_queues', {}).pop(platform, None)
            for channel in enabled_channels(config):
                if changes.get('enabled', config['enabled']) is True or changes.get(channel + '_enabled') is True:
                    if channel == 'telegram' and (not config['token'] or not config['chat_id']):
                        raise ValueError('请先配置 Telegram Bot Token 和 Chat ID，或关闭 Telegram 通知。')
                    if channel == 'feishu' and (not config['feishu_webhook'] or not config['feishu_secret']):
                        raise ValueError('请先配置飞书 Webhook 和签名密钥，或关闭飞书通知。')
            if 'enabled' in changes and changes['enabled'] is not None:
                was_enabled = config['enabled']
                config['enabled'] = changes['enabled']
                if config['enabled']:
                    if not (db.execute('SELECT 1 FROM authors WHERE enabled=1 LIMIT 1').fetchone()
                            or db.execute('SELECT 1 FROM cubes WHERE enabled=1 LIMIT 1').fetchone()):
                        raise ValueError('请先添加至少一个已启用的监控用户或组合；填写后需点击“添加用户”或“添加组合”')
                    config['next_check'] = self.next_check_time(datetime.now(CHINA))
                    if not was_enabled:
                        config['enabled_since'] = now()
                        config['platform_queues'] = {}
            self.skip_disabled_deliveries(db, config)
            self.write_config(db, config)
        self.save_next_check()

    def record_login_result(self, platform, expected_cookie, state, *, collection_started=None):
        # A response to old credentials must not revive a logged-out or replaced session.
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            config = self.config(db)
            if config[platform + '_cookie'] != expected_cookie:
                return False
            target = config.setdefault('platforms', {}).setdefault(platform, {})
            if expected_cookie:
                target['login'] = dict(state=state, checked_at=now(), source='monitor')
            if state == 'normal' and not target.get('paused'):
                if expected_cookie and collection_started is not None:
                    target['last_collection_started'] = max(collection_started, target.get('last_collection_started', 0))
                target.update(failures=0, retry_at=0, reason=None, reason_code=None, http_status=None,
                              verification_pending=False)
            self.write_config(db, config)
            return True

    def collection_succeeded_since(self, platform, since):
        with self.db() as db:
            config = self.config(db)
        state = config.get('platforms', {}).get(platform, {})
        return not state.get('paused') and state.get('last_collection_started', 0) >= since

    def platform_login(self, platform):
        with self.db() as db:
            config = self.config(db)
        state = config.get('platforms', {}).get(platform, {})
        if not config[platform + '_cookie']:
            return dict(state='logged_out', checked_at=None)
        login = dict(state.get('login', {'state': 'unknown', 'checked_at': None}))
        if state.get('paused') and state.get('reason_code') in ('login_expired', 'login_redirect'):
            login['state'] = 'expired'
        elif state.get('paused') and state.get('reason_code') != 'logged_out':
            login['state'] = 'restricted'
        if state.get('verification_pending'):
            login['verification_pending'] = True
        if state.get('paused') and state.get('reason_code') != 'logged_out':
            login.update(pause_reason=state.get('reason'), pause_reason_code=state.get('reason_code'))
        if state.get('retry_at', 0) > time.time():
            login.update(retry_at=state['retry_at'], retry_reason=state.get('reason'))
        return login

    def overview(self):
        with self.db() as db:
            config = self.config(db)
            authors = [dict(row) for row in db.execute('SELECT * FROM authors ORDER BY id')]
            counts = dict(db.execute('SELECT status,count(*) FROM posts GROUP BY status').fetchall())
            cubes = [dict(row) for row in db.execute('SELECT * FROM cubes ORDER BY id')]
            cube_counts = dict(db.execute('SELECT notify_status,count(*) FROM cube_rebalances GROUP BY notify_status').fetchall())
        return {
            'enabled': config['enabled'],
            'interval_min': config.get('interval_min', POLL_INTERVAL_MIN),
            'interval_max': config.get('interval_max', POLL_INTERVAL_MAX),
            'browser_login_available': bool(getattr(self, 'browser_login', None) and self.browser_login.available),
            'night_rest': self.night_time(datetime.now(CHINA)),
            'platforms': config.get('platforms', {}),
            'last_check': config['last_check'], 'last_error': config['last_error'],
            'last_cleanup_date': config.get('last_cleanup_date'),
            'last_cleanup_count': config.get('last_cleanup_count', 0),
            'next_check': datetime.fromtimestamp(config['next_check'], CHINA).isoformat() if config['next_check'] else None,
            'token_configured': bool(config['token']), 'chat_id_configured': bool(config['chat_id']),
            'telegram_enabled': config['telegram_enabled'], 'feishu_enabled': config['feishu_enabled'],
            'feishu_webhook_configured': bool(config['feishu_webhook']),
            'feishu_secret_configured': bool(config['feishu_secret']),
            'weibo_cookie_configured': bool(config['weibo_cookie']),
            'xueqiu_cookie_configured': bool(config['xueqiu_cookie']),
            'authors': authors, 'counts': counts,
            'cubes': cubes, 'cube_counts': cube_counts,
            'cube_monitoring_active': self.cube_monitoring_time(datetime.now(CHINA)),
        }

    def add_author(self, platform, uid, name):
        try:
            with self.db() as db:
                db.execute('INSERT INTO authors(platform,uid,name,added_at) VALUES(?,?,?,?)', (platform, uid, name or uid, now()))
                config = self.config(db)
                if config['enabled']:
                    config['next_check'] = self.next_check_time(datetime.now(CHINA))
                    self.write_config(db, config)
        except sqlite3.IntegrityError:
            raise ValueError('这个平台用户已经在监控列表中') from None

    def change_author(self, identifier, enabled=None, delete=False):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            author = db.execute('SELECT platform FROM authors WHERE id=?', (identifier,)).fetchone()
            if delete:
                result = db.execute('DELETE FROM authors WHERE id=?', (identifier,))
            else:
                result = db.execute('UPDATE authors SET enabled=? WHERE id=?', (int(enabled), identifier))
            if result.rowcount:
                config = self.config(db)
                queue = config.get('platform_queues', {}).get(author['platform'])
                if queue and (delete or not enabled):
                    # SQLite may reuse a deleted id. Keep this cycle's slot excluded
                    # even if a new author immediately receives the same id.
                    queue['excluded_ids'] = sorted(set(queue.get('excluded_ids', ())) | {identifier})
                if config['enabled']:
                    config['next_check'] = self.next_check_time(datetime.now(CHINA))
                self.write_config(db, config)
            return result.rowcount > 0

    def posts(self, author_id, platform, page, size, keyword=''):
        conditions, values = ['1=1'], []
        if author_id is not None:
            conditions.append('p.author_id=?')
            values.append(author_id)
        if platform:
            conditions.append('p.platform=?')
            values.append(platform)
        if keyword.strip():
            conditions.append("instr(lower(COALESCE(json_extract(p.payload,'$.text'),'')),lower(?))>0")
            values.append(keyword.strip())
        where = ' AND '.join(conditions)
        with self.db() as db:
            total = db.execute(f'SELECT count(*) FROM posts p WHERE {where}', values).fetchone()[0]
            rows = db.execute(f"SELECT p.*,COALESCE(NULLIF(a.screen_name,''),NULLIF(a.name,a.uid),'待获取博主名称') AS author_name FROM posts p JOIN authors a ON a.id=p.author_id "
                              f'WHERE {where} ORDER BY p.published_at DESC,p.id DESC LIMIT ? OFFSET ?',
                              (*values, size, (page - 1) * size)).fetchall()
        return {'total': total, 'page': page, 'items': [dict(row, payload=json.loads(row['payload'])) for row in rows]}

    def active_author(self, db, author):
        row = db.execute('SELECT * FROM authors WHERE id=? AND platform=? AND uid=? AND enabled=1',
                         (author['id'], author['platform'], author['uid'])).fetchone()
        if row and author.get('_queue_id'):
            config = self.config(db)
            queue = config.get('platform_queues', {}).get(author['platform'])
            if (not config['enabled'] or not queue or queue['id'] != author['_queue_id']
                    or author['id'] in queue['excluded_ids']):
                return None
        return row

    def active_task(self, db, task):
        return self.active_cube(db, task) if task.get('_kind') == 'cube' else self.active_author(db, task)

    def queue_targets(self, db, platform, moment):
        targets = {row['id']: dict(row, _kind='author') for row in db.execute(
            'SELECT * FROM authors WHERE platform=? AND enabled=1 ORDER BY id', (platform,))}
        if platform == 'xueqiu' and self.cube_monitoring_time(moment):
            targets.update({-row['id']: dict(row, _kind='cube', platform='xueqiu') for row in db.execute(
                'SELECT * FROM cubes WHERE enabled=1 ORDER BY id')})
        return targets

    def update_author_name(self, identifier, name, source=None):
        if not isinstance(name, str) or not name.strip():
            return
        name = name.strip()[:100]
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if source is not None and not self.active_author(db, source):
                return
            row = db.execute('SELECT uid FROM authors WHERE id=?', (identifier,)).fetchone()
            if not row or name == row['uid']:
                return
            db.execute('UPDATE authors SET screen_name=?,name_checked_at=? WHERE id=?', (name, now(), identifier))
            db.execute("UPDATE posts SET payload=json_set(payload,'$.name',?) WHERE author_id=? "
                       "AND COALESCE(json_extract(payload,'$.name'),'') IN ('',?)", (name, identifier, row['uid']))

    def collect(self, author, posts, baseline=None, finalize=True, notify_since=None, *, next_page=None):
        discovered = now()
        cutoff = retention_cutoff(datetime.fromisoformat(discovered))
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            # Re-read after network I/O: user may have paused/deleted the author.
            active = self.active_author(db, author)
            if not active:
                return False
            config = self.config(db)
            for post in posts:
                if post.get('name') and post['name'] != active['uid'] and (post['name'] != active['name'] or not active['screen_name']):
                    db.execute('UPDATE authors SET screen_name=? WHERE id=?', (post['name'], author['id']))
                published = published_time(post['time'])
                if published is not None and published < cutoff:
                    # Old pinned posts must not be reinserted/notified after cleanup.
                    continue
                historical = not active['initialized'] if baseline is None else baseline
                if notify_since is not None and published is not None and published >= notify_since:
                    historical = False
                delivery = {} if historical else initial_delivery(config)
                db.execute('INSERT OR IGNORE INTO posts(author_id,platform,uid,post_id,payload,published_at,discovered_at,status,delivery) '
                           'VALUES(?,?,?,?,?,?,?,?,?)',
                           (author['id'], author['platform'], author['uid'], post['id'], json.dumps(post, ensure_ascii=False),
                            post['time'], discovered, 'baseline' if historical else aggregate_status(delivery), json.dumps(delivery)))
            if next_page is not None:
                # A saved post becomes a resume overlap marker. Commit its page
                # cursor atomically, or a failed checkpoint could skip unread pages.
                db.execute('UPDATE authors SET scan_page=? WHERE id=?', (next_page, author['id']))
            if finalize:
                db.execute('UPDATE authors SET initialized=1,last_check=?,last_error=NULL WHERE id=?', (now(), author['id']))
        return True

    def platform_state(self, platform, **changes):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            config = self.config(db)
            state = config.setdefault('platforms', {}).setdefault(platform, {})
            state.update(changes)
            self.write_config(db, config)
            return dict(state)

    def pause_platform(self, platform, reason, reason_code='platform_restricted', http_status=None, expected_cookie=None):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            config = self.config(db)
            if expected_cookie is not None and config[platform + '_cookie'] != expected_cookie:
                return
            state = config.setdefault('platforms', {}).setdefault(platform, {})
            if not state.get('paused'):
                state.update(paused=True, reason=reason, paused_at=now(), incident_id=uuid.uuid4().hex,
                             alert_sent_at=None, alert_next_try=0, reason_code=reason_code, http_status=http_status,
                             alert_delivery=initial_delivery(config))
            self.write_config(db, config)

    def resume_platform(self, platform):
        self.platform_state(platform, paused=False, reason=None, retry_at=0, failures=0,
                            incident_id=None, alert_sent_at=None, alert_next_try=0, reason_code=None, http_status=None)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            config = self.config(db)
            config.get('platform_queues', {}).pop(platform, None)
            config['next_check'] = self.next_check_time(datetime.now(CHINA))
            self.write_config(db, config)

    def advance_queue(self, queue, moment):
        queue['index'] += 1
        # Schedule from completion, never replay overdue slots in a burst.
        queue['next_check'] = self.next_check_time(moment, queue['interval'] / len(queue['author_ids']))

    def scheduled_author(self, platform):
        """Return at most one due author; each platform owns its own stable queue."""
        moment = datetime.now(CHINA)
        if self.stop_event.is_set() or self.night_time(moment):
            return None
        if getattr(self, 'browser_login', None) and self.browser_login.active(platform):
            return None
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            config = self.config(db)
            state = config.get('platforms', {}).get(platform, {})
            if not config['enabled'] or state.get('paused') or moment.timestamp() < state.get('retry_at', 0):
                return None
            authors = self.queue_targets(db, platform, moment)
            queues = config.setdefault('platform_queues', {})
            if not authors:
                queues.pop(platform, None)
                self.write_config(db, config)
                return None
            queue = queues.get(platform)
            today = moment.date().isoformat()
            if queue and queue['day'] == today and queue['next_check'] > moment.timestamp():
                return None
            window = 'cubes' if any(key < 0 for key in authors) else 'authors'
            if (not queue or queue['day'] != today or queue['index'] >= len(queue['author_ids'])
                    or queue.get('window', 'authors') != window):
                queue = queues[platform] = {
                    'id': uuid.uuid4().hex, 'author_ids': list(authors), 'excluded_ids': [],
                    'index': 0, 'interval': random.uniform(config.get('interval_min', POLL_INTERVAL_MIN),
                                                         config.get('interval_max', POLL_INTERVAL_MAX)),
                    'next_check': moment.timestamp(), 'day': today, 'window': window,
                }
            identifier = queue['author_ids'][queue['index']]
            author = authors.get(identifier) if identifier not in queue['excluded_ids'] else None
            if author is None:
                # Preserve empty slots after a pause/deletion; additions join next cycle.
                self.advance_queue(queue, moment)
            self.write_config(db, config)
            return (dict(author, _queue_id=queue['id']), queue['id']) if author else None

    def finish_scheduled_author(self, platform, queue_id):
        if self.stop_event.is_set():
            return
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            config = self.config(db)
            queue = config.get('platform_queues', {}).get(platform)
            # An operator may have restarted this platform/master switch during I/O.
            if queue and queue['id'] == queue_id:
                self.advance_queue(queue, datetime.now(CHINA))
                self.write_config(db, config)

    def save_next_check(self, error_message=None, checked=False):
        moment = datetime.now(CHINA)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            config = self.config(db)
            due_times = []
            platforms = {row[0] for row in db.execute('SELECT DISTINCT platform FROM authors WHERE enabled=1')}
            has_cubes = bool(db.execute('SELECT 1 FROM cubes WHERE enabled=1 LIMIT 1').fetchone())
            if has_cubes:
                platforms.add('xueqiu')
            for platform in platforms:
                state = config.get('platforms', {}).get(platform, {})
                if state.get('paused'):
                    continue
                queue = config.get('platform_queues', {}).get(platform)
                due = queue['next_check'] if queue and queue['day'] == moment.date().isoformat() else moment.timestamp()
                due = max(due, state.get('retry_at', 0), moment.timestamp())
                has_authors = bool(db.execute('SELECT 1 FROM authors WHERE platform=? AND enabled=1 LIMIT 1',
                                             (platform,)).fetchone())
                if platform == 'xueqiu' and has_cubes and not has_authors:
                    due = self.next_cube_check_time(datetime.fromtimestamp(due, CHINA))
                    if due is None:
                        continue
                if getattr(self, 'browser_login', None) and self.browser_login.active(platform):
                    due = max(due, moment.timestamp() + 5)
                due_times.append(self.next_check_time(datetime.fromtimestamp(due, CHINA)))
                if platform == 'xueqiu' and has_cubes:
                    opens = self.next_cube_check_time(moment)
                    if opens is not None and opens > moment.timestamp():
                        due_times.append(max(opens, state.get('retry_at', 0)))
            config['next_check'] = min(due_times) if due_times and config['enabled'] else None
            if checked:
                config.update(last_check=now(), last_error=error_message)
            self.write_config(db, config)

    def send_alerts(self):
        with self.db() as db:
            config = self.config(db)
        if not config['enabled']:
            return
        for platform, state in config.get('platforms', {}).items():
            if (state.get('login', {}).get('state') == 'logged_out' or not state.get('paused') or state.get('alert_sent_at')
                    or time.time() < state.get('alert_next_try', 0)):
                continue
            routes = state.get('alert_delivery', {})
            label = '微博' if platform == 'weibo' else '雪球'
            message = (f'ShowAllOpts：{label}监控已自动暂停。\n{state["reason"]}\n'
                       '请在浏览器人工处理登录/验证码，更新 Cookie 后，在监控页面点击“人工处理完成，恢复”。')
            for channel, delivery in routes.items():
                if delivery['status'] != 'pending':
                    continue
                with self.db() as db:
                    refreshed = self.config(db).get('platforms', {}).get(platform, {})
                    if not refreshed.get('paused') or refreshed.get('incident_id') != state.get('incident_id'):
                        break
                try:
                    def still_paused(db, current):
                        active = current.get('platforms', {}).get(platform, {})
                        return active.get('paused') and active.get('incident_id') == state.get('incident_id')
                    self.send_channel(channel, message, guard=still_paused)
                    delivery.update(status='sent', last_error=None)
                except NotificationSkipped:
                    delivery.update(status='skipped', last_error=None)
                except NotificationDeferred:
                    return
                except Exception as error:
                    delivery['last_error'] = '通知发送失败，稍后重试。'
                    LOG.warning('Social intervention alert failed platform=%s channel=%s type=%s',
                                platform, channel, type(error).__name__)
                with self.db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    current = self.config(db)
                    active = current.get('platforms', {}).get(platform, {})
                    if active.get('incident_id') == state.get('incident_id'):
                        saved = active.setdefault('alert_delivery', {}).get(channel, {})
                        if saved.get('status') != 'skipped' or delivery['status'] == 'sent':
                            active['alert_delivery'][channel] = delivery
                        self.write_config(db, current)
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                current = self.config(db)
                active = current.get('platforms', {}).get(platform, {})
                if active.get('incident_id') == state.get('incident_id'):
                    active['alert_next_try'] = time.time() + random.uniform(180, 360)
                    if aggregate_status(active.get('alert_delivery', {})) != 'pending':
                        active['alert_sent_at'] = now()
                    self.write_config(db, current)

    def cleanup_posts(self, moment=None):
        moment = (moment or datetime.now(CHINA)).astimezone(CHINA)
        today = moment.date().isoformat()
        cutoff = retention_cutoff(moment).isoformat()
        with self.db() as db:
            if self.config(db).get('last_cleanup_date') == today:
                return 0
            db.execute('BEGIN IMMEDIATE')
            config = self.config(db)
            if config.get('last_cleanup_date') == today:
                return 0
            # Unknown publication dates expire by discovery time instead.
            result = db.execute('DELETE FROM posts WHERE '
                                'COALESCE(julianday(published_at),julianday(discovered_at)) < julianday(?)', (cutoff,))
            count = result.rowcount
            config.update(last_cleanup_date=today, last_cleanup_count=count)
            self.write_config(db, config)
        LOG.info('Social post cleanup date=%s removed=%s cutoff=%s', today, count, cutoff)
        return count

    def send_part(self, token, chat_id, text):
        try:
            with httpx.Client(timeout=30) as client:
                response = client.post(f'https://api.telegram.org/bot{token}/sendMessage',
                                       json={'chat_id': chat_id, 'text': text})
                result = response.json()
                if not response.is_success or not isinstance(result, dict) or result.get('ok') is not True:
                    LOG.warning('Notification rejected channel=telegram http_status=%s', response.status_code)
                    raise RuntimeError(f'Telegram 发送失败（HTTP {response.status_code}），请检查 Token、Chat ID 或限流')
        except (httpx.HTTPError, ValueError) as error:
            LOG.warning('Notification transport failed channel=telegram %s', diagnostic_details(error))
            raise RuntimeError('Telegram 网络或响应异常，下轮自动重试') from None

    def send_photo(self, token, chat_id, part, before_upload=None):
        from app.services.social_images import download_image
        data, mime = download_image(part['url'], part['platform'])
        if before_upload is not None:
            before_upload()
        try:
            with httpx.Client(timeout=30, follow_redirects=False, trust_env=False) as client:
                response = client.post(f'https://api.telegram.org/bot{token}/sendPhoto',
                                       data={'chat_id': chat_id, 'caption': part['caption']},
                                       files={'photo': ('image.' + mime.split('/')[1], data, mime)})
                result = response.json()
                if not response.is_success or not isinstance(result, dict) or result.get('ok') is not True:
                    raise RuntimeError('Telegram image rejected')
        except (httpx.HTTPError, ValueError):
            raise RuntimeError('Telegram image delivery uncertain') from None

    def test_telegram(self):
        with self.db() as db:
            config = self.config(db)
        if not config['token'] or not config['chat_id']:
            raise ValueError('请先保存 Telegram Bot Token 和 Chat ID')
        if not config['telegram_enabled']:
            raise ValueError('请先开启 Telegram 通知。')
        try:
            self.send_channel('telegram', 'ShowAllOpts 博主监控：Telegram 连接测试成功。', require_enabled=False)
        except (NotificationSkipped, NotificationDeferred):
            raise ValueError('Telegram 通知已关闭，本次测试未发送。') from None

    def test_feishu(self):
        with self.db() as db:
            config = self.config(db)
        if not config['feishu_enabled']:
            raise ValueError('请先开启飞书通知。')
        if not config['feishu_webhook'] or not config['feishu_secret']:
            raise ValueError('请先保存飞书 Webhook 和签名密钥。')
        try:
            self.send_channel('feishu', 'ShowAllOpts 博主监控：飞书连接测试成功。', require_enabled=False)
        except (NotificationSkipped, NotificationDeferred):
            raise ValueError('飞书通知已关闭，本次测试未发送。') from None

    def deliver_notifications(self, config):
        """Send the known backlog by event time, after each source scan completes."""
        with self.db() as db:
            current = self.config(db)
            if not current['enabled']:
                return
            platforms = current.get('platforms', {})
            weibo = not platforms.get('weibo', {}).get('paused')
            xueqiu = not platforms.get('xueqiu', {}).get('paused')
            cubes = xueqiu and self.cube_monitoring_time(self.current_moment())
            rows = self.pending_channel_rows(db,
                "SELECT 'post' AS kind,p.id AS id,COALESCE(julianday(p.published_at),"
                "julianday(p.discovered_at),0) AS event_time FROM posts p "
                "JOIN authors a ON a.id=p.author_id WHERE p.status='pending' "
                "AND a.enabled=1 AND a.scan_since IS NULL "
                "AND json_extract(p.delivery,'$.{channel}.status')='pending' "
                "AND CASE p.platform WHEN 'weibo' THEN ? WHEN 'xueqiu' THEN ? ELSE 0 END "
                "UNION ALL SELECT 'cube' AS kind,r.id AS id,COALESCE(julianday(r.occurred_at),"
                "julianday(r.discovered_at),0) AS event_time FROM cube_rebalances r "
                "JOIN cubes c ON c.id=r.cube_id WHERE r.notify_status='pending' "
                "AND json_extract(r.delivery,'$.{channel}.status')='pending' "
                "AND c.enabled=1 AND c.scan_started_at IS NULL AND ? "
                "ORDER BY event_time,kind,id LIMIT 100", current, (weibo, xueqiu, cubes))
        blocked, errors = set(), []
        for row in rows:
            try:
                if row['kind'] == 'cube':
                    self.deliver_cubes(current, identifier=row['id'], blocked=blocked)
                else:
                    self.deliver(current, identifier=row['id'], blocked=blocked)
            except RuntimeError as error:
                errors.append(error)
        if errors:
            raise errors[0]

    def deliver(self, config, identifier=None, blocked=None):
        blocked = set() if blocked is None else blocked
        with self.db() as db:
            rows = self.pending_channel_rows(db,
                              "SELECT p.*,COALESCE(julianday(p.published_at),julianday(p.discovered_at),0) AS event_time "
                              "FROM posts p JOIN authors a ON a.id=p.author_id "
                              "WHERE p.status='pending' AND a.enabled=1 AND a.scan_since IS NULL "
                              "AND json_extract(p.delivery,'$.{channel}.status')='pending' "
                              "AND (? IS NULL OR p.id=?) ORDER BY "
                              "COALESCE(julianday(p.published_at),julianday(p.discovered_at),0),p.id LIMIT 100",
                              self.config(db), (identifier, identifier), blocked)
        errors = []
        for row in rows:
            parts = message_parts(row['platform'], json.loads(row['payload']))
            def active(db, current):
                author = db.execute('SELECT enabled FROM authors WHERE id=?', (row['author_id'],)).fetchone()
                return (not self.night_time(datetime.now(CHINA)) and author and author['enabled']
                        and not current.get('platforms', {}).get(row['platform'], {}).get('paused'))
            errors.extend(self.deliver_message('posts', 'status', row, parts, active, blocked))
        if errors:
            raise errors[0]

    def check_author(self, author, current):
        moment = datetime.now(CHINA)
        with self.db() as db:
            known = {row[0] for row in db.execute('SELECT post_id FROM posts WHERE author_id=?', (author['id'],))}
        scan_since = author['scan_since'] or author['last_success_at'] or author['last_check']
        scan_started = now()
        added = published_time(author['added_at'])
        enabled_since = published_time(current.get('enabled_since'))
        tracking_start = max(filter(None, (added, enabled_since)), default=None)
        notify_since = None
        if not author['initialized'] and tracking_start:
            midnight = tracking_start.replace(hour=0, minute=0, second=0, microsecond=0)
            notify_since = midnight if self.night_time(tracking_start) else midnight + timedelta(days=1)
            if notify_since > moment:
                notify_since = None
            elif not author['scan_since']:
                scan_since = notify_since.isoformat()
        if not scan_since:
            scan_since = scan_started
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if not self.active_author(db, author):
                raise MonitoringDeferred('用户已暂停或删除，原任务停止')
            db.execute('UPDATE authors SET scan_since=? WHERE id=?', (scan_since, author['id']))

        def should_stop():
            if self.stop_event.is_set() or self.night_time(datetime.now(CHINA)):
                return True
            if getattr(self, 'browser_login', None) and self.browser_login.active(author['platform']):
                return True
            with self.db() as db:
                row = self.active_author(db, author)
                cfg = self.config(db)
                return not row or not row['enabled'] or not cfg['enabled'] or cfg.get('platforms', {}).get(author['platform'], {}).get('paused', False)

        def save_page(posts, next_page, complete):
            if not self.collect(author, posts, baseline=not author['initialized'], finalize=False,
                                notify_since=notify_since, next_page=next_page):
                raise MonitoringDeferred('用户已暂停或删除，本页补抓进度保留')

        source = dict(author, cookie=self.decode(current[author['platform'] + '_cookie']),
                      _known_ids=known, _scan_since=scan_since, _scan_page=author['scan_page'],
                      _initial=not author['initialized'] and notify_since is None,
                      _stop_before=notify_since.isoformat() if notify_since else None,
                      _should_stop=should_stop, _on_page=save_page,
                      _profile_lookup_due=author['platform'] == 'xueqiu' and (
                          not published_time(author['name_checked_at']) or
                          published_time(author['name_checked_at']) <= moment - timedelta(days=1)),
                      _on_author_name=lambda name: self.update_author_name(author['id'], name, source=author),
                      _wait=self.stop_event.wait, _retention_cutoff=retention_cutoff(moment).isoformat())
        result = fetch_posts(source, pages=3 if source['_initial'] else 20)
        if not self.collect(author, result, baseline=not author['initialized'],
                            finalize=getattr(result, 'complete', True), notify_since=notify_since):
            raise MonitoringDeferred('用户已暂停或删除')
        if getattr(result, 'complete', True):
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                if not self.active_author(db, author):
                    raise MonitoringDeferred('用户已暂停或删除，原任务停止')
                db.execute('UPDATE authors SET last_success_at=?,scan_since=NULL,scan_page=1 WHERE id=?',
                           (scan_started, author['id']))


    def cycle(self):
        moment = datetime.now(CHINA)
        if self.night_time(moment):
            self.save_next_check()
            return
        error_message = None
        checked = False
        for platform in ('weibo', 'xueqiu'):
            if self.stop_event.is_set():
                return
            scheduled = self.scheduled_author(platform)
            if scheduled is None:
                continue
            author, queue_id = scheduled
            with self.db() as db:
                current = self.config(db)
                if not current['enabled']:
                    return
                state = current.get('platforms', {}).get(author['platform'], {})
                if state.get('paused') or time.time() < state.get('retry_at', 0):
                    continue
                if not self.active_task(db, author):
                    continue
            checked = True
            outcome = 'failed'
            run_error = None
            outcome_run = uuid.uuid4().hex
            outcome_key = 'social-cubes' if author.get('_kind') == 'cube' else 'social-' + platform
            collection_started = time.time()
            try:
                if author.get('_kind') == 'cube':
                    self.check_cube(author, current, fetch_cube_rebalances)
                else:
                    self.check_author(author, current)
                # Only a fully accepted scan clears its persistent cursor.
                with self.db() as db:
                    table = 'cubes' if author.get('_kind') == 'cube' else 'authors'
                    cursor = 'scan_started_at' if table == 'cubes' else 'scan_since'
                    completed = db.execute(f'SELECT {cursor},last_success_at FROM {table} WHERE id=?',
                                           (author['id'],)).fetchone()
                outcome = ('success' if completed and completed[0] is None and completed[1]
                           else 'partial')
                self.record_login_result(platform, current[platform + '_cookie'], 'normal',
                                         collection_started=collection_started if outcome == 'success' else None)
            except PlatformIntervention as error:
                outcome = 'failed'
                LOG.warning('Social monitoring paused platform=%s reason=%s status=%s',
                            author['platform'], error.reason_code, error.http_status)
                if not self.record_login_result(platform, current[platform + '_cookie'],
                                                'expired' if error.reason_code in ('login_expired', 'login_redirect') else 'restricted'):
                    continue
                self.pause_platform(author['platform'], str(error), error.reason_code, error.http_status,
                                    expected_cookie=current[platform + '_cookie'])
                with self.db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    if self.active_task(db, author):
                        table = 'cubes' if author.get('_kind') == 'cube' else 'authors'
                        db.execute(f'UPDATE {table} SET last_check=?,last_error=? WHERE id=?', (now(), str(error), author['id']))
                error_message = '平台监控已暂停，需要人工处理；详情见平台状态'
            except RateLimited as error:
                outcome = 'failed'
                LOG.warning('Social monitoring deferred platform=%s reason=rate_limited retry_seconds=%s',
                            author['platform'], error.retry_after)
                with self.db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    latest = self.config(db)
                    target = latest.setdefault('platforms', {}).setdefault(platform, {})
                    target['retry_at'] = max(target.get('retry_at', 0), time.time() + error.retry_after)
                    if not target.get('paused'):
                        target.update(reason=str(error), reason_code='rate_limited', http_status=None)
                        if (latest[platform + '_cookie'] == current[platform + '_cookie']
                                and target.get('verification_pending')):
                            target.update(paused=True, verification_pending=False, paused_at=now(),
                                          incident_id=uuid.uuid4().hex, alert_sent_at=None, alert_next_try=0,
                                          alert_delivery=initial_delivery(latest))
                    self.write_config(db, latest)
                    if latest[platform + '_cookie'] != current[platform + '_cookie']:
                        outcome = 'cancelled'
                        continue
                    if self.active_task(db, author):
                        table = 'cubes' if author.get('_kind') == 'cube' else 'authors'
                        db.execute(f'UPDATE {table} SET last_check=?,last_error=? WHERE id=?', (now(), str(error), author['id']))
                error_message = '平台已限流，已遵守等待时间暂缓请求'
            except MonitoringDeferred:
                outcome = 'interrupted' if self.stop_event.is_set() else 'cancelled'
            except Exception as error:
                run_error = public_error(error, stage='fetch')
                outcome = 'failed'
                # Only controlled RuntimeError strings are safe for UI/logs.
                message = str(error) if type(error) is RuntimeError else '抓取失败，请检查网络、UID、Cookie 或平台访问限制'
                if isinstance(error, httpx.TimeoutException):
                    message = '平台请求超时，已暂缓抓取；请检查服务器网络，系统会自动退避重试'
                elif isinstance(error, httpx.ConnectError):
                    message = '无法连接平台，已暂缓抓取；请检查服务器网络、域名解析或代理设置'
                elif isinstance(error, httpx.HTTPError):
                    message = '平台网络传输异常，已暂缓抓取，系统会自动退避重试'
                with self.db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    latest = self.config(db)
                    if latest[platform + '_cookie'] != current[platform + '_cookie']:
                        outcome = 'cancelled'
                        continue
                    if self.active_task(db, author):
                        table = 'cubes' if author.get('_kind') == 'cube' else 'authors'
                        db.execute(f'UPDATE {table} SET last_check=?,last_error=? WHERE id=?', (now(), message, author['id']))
                    target = latest.setdefault('platforms', {}).setdefault(platform, {})
                    failures = target.get('failures', 0) + 1
                    if not target.get('paused') and not (target.get('reason_code') == 'rate_limited'
                                                        and target.get('retry_at', 0) > time.time()):
                        verifying = target.get('verification_pending', False)
                        if failures >= 3 or verifying:
                            prefix = ('重新登录后的采集验证失败，请检查平台登录或网络：' if verifying
                                      else '连续三次采集失败，请检查平台登录或网络：')
                            target.update(failures=failures, verification_pending=False, paused=True, reason=prefix + message,
                                          reason_code='fetch_failed_limit', http_status=None, paused_at=now(),
                                          incident_id=uuid.uuid4().hex, alert_sent_at=None, alert_next_try=0,
                                          alert_delivery=initial_delivery(latest))
                        else:
                            target.update(failures=failures, reason=message, reason_code='fetch_failed', http_status=None,
                                          retry_at=max(target.get('retry_at', 0), time.time() + min(21600, random.uniform(POLL_INTERVAL_MIN, POLL_INTERVAL_MAX) * 2 ** min(failures - 1, 6))))
                        self.write_config(db, latest)
                error_message = '部分用户抓取失败，请查看用户列表'
                LOG.warning('Social fetch failed platform=%s kind=%s %s', author['platform'],
                            'cube' if author.get('_kind') == 'cube' else 'author', diagnostic_details(error))
            finally:
                # Collection results are independent of delivery attempts below.
                from app.services.collection_outcomes import record_outcome
                record_outcome(self.settings, outcome_key, run_key=outcome_run,
                               outcome=outcome, trigger='scheduled', error_details=run_error if outcome in ('failed', 'partial') else None)
                self.finish_scheduled_author(platform, queue_id)
            try:
                # Do not hold one author's new posts until the whole queue finishes.
                self.send_alerts()
                self.deliver_notifications(current)
            except Exception as error:
                error_message = str(error) if type(error) is RuntimeError else '通知发送失败，已保留对应渠道的待发送进度'
                LOG.warning('Social delivery failed %s', diagnostic_details(error))
        self.save_next_check(error_message, checked)

    def start(self):
        if not self.thread or not self.thread.is_alive():
            self.thread = threading.Thread(target=self.run, name='social-monitor', daemon=True)
            self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread:
            # Requests have finite timeouts; the thread checks stop between authors/parts.
            self.thread.join(timeout=45)

    def run(self):
        while not self.stop_event.is_set():
            if not self.settings.social_worker_enabled and not SystemConfiguration(self.settings).path.exists():
                self.stop_event.wait(1)
                continue
            try:
                # Exactly one background poller across Uvicorn workers sharing this directory.
                with portalocker.Lock(str(self.root / 'worker.lock'), timeout=0):
                    while not self.stop_event.is_set():
                        # Retention runs daily even when polling is paused.
                        self.cleanup_posts()
                        self.send_alerts()
                        with self.db() as db:
                            config = self.config(db)
                        if self.night_time(datetime.now(CHINA)):
                            if config['next_check'] is not None and time.time() >= config['next_check']:
                                self.save_next_check()
                            self.stop_event.wait(1)
                            continue
                        if config['enabled'] and config['next_check'] is not None and time.time() >= config['next_check']:
                            self.cycle()
                        self.stop_event.wait(1)
            except portalocker.exceptions.LockException:
                self.stop_event.wait(5)
            except Exception as error:
                LOG.error('Social worker failure %s', diagnostic_details(error))
                self.stop_event.wait(30)
