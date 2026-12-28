"""Shared Telegram and Feishu text delivery for collection and research notifications."""

import base64
import hashlib
import hmac
import json
import logging
import re
import sqlite3
import time
from contextlib import closing
from urllib.parse import urlsplit

import httpx
import portalocker

from app.core.diagnostics import diagnostic_details

LOG = logging.getLogger(__name__)


CHANNELS = ('telegram', 'feishu')


class NotificationDeferred(Exception):
    def __init__(self, delay=30):
        super().__init__('Notification deferred')
        self.delay = delay


class NotificationDestinationMissing(NotificationDeferred):
    def __init__(self):
        super().__init__(300)


class NotificationError(RuntimeError):
    def __init__(self, message, retry_after=0):
        super().__init__(message)
        self.retry_after = retry_after


def validate_webhook(value):
    parts = urlsplit(value)
    if (
        parts.scheme != 'https'
        or parts.netloc != 'open.feishu.cn'
        or parts.query
        or parts.fragment
        or not re.fullmatch(r'/open-apis/bot/v2/hook/[A-Za-z0-9_-]{16,256}', parts.path)
    ):
        raise ValueError('飞书 Webhook 须为 open.feishu.cn 的 HTTPS 群机器人地址。')
    return value


def feishu_body(text, secret, timestamp=None):
    stamp = str(int(time.time()) if timestamp is None else timestamp)
    signature = base64.b64encode(
        hmac.new((stamp + '\n' + secret).encode(), b'', hashlib.sha256).digest()
    ).decode()
    return {'timestamp': stamp, 'sign': signature, 'msg_type': 'text', 'content': {'text': text}}


def send_feishu(webhook, secret, text):
    validate_webhook(webhook)
    data = json.dumps(feishu_body(text, secret), ensure_ascii=False, separators=(',', ':')).encode(
        'utf-8'
    )
    if len(data) > 20 * 1024:
        raise NotificationError('飞书消息超过 20 KB，请检查消息拆分。')
    try:
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            response = client.post(
                webhook, content=data, headers={'Content-Type': 'application/json; charset=utf-8'}
            )
            if response.status_code == 429:
                LOG.warning(
                    'Notification rejected channel=feishu http_status=429 reason=rate_limited'
                )
                retry = response.headers.get('Retry-After', '60')
                delay = min(3600, max(1, int(retry))) if retry.isdigit() else 60
                raise NotificationError('飞书发送触发限流，稍后自动重试。', delay)
            result = response.json()
            code = result.get('code') if isinstance(result, dict) else None
            if code == 11232:
                LOG.warning(
                    'Notification rejected channel=feishu http_status=%s provider_code=11232 reason=rate_limited',
                    response.status_code,
                )
                retry = response.headers.get('Retry-After', '60')
                delay = min(3600, max(1, int(retry))) if retry.isdigit() else 60
                raise NotificationError('飞书发送触发限流，稍后自动重试。', delay)
            if not response.is_success or type(code) is not int or code != 0:
                LOG.warning(
                    'Notification rejected channel=feishu http_status=%s provider_code=%s',
                    response.status_code,
                    code if type(code) is int and 0 <= code < 2**31 else '-',
                )
                raise NotificationError('飞书发送失败，请检查 Webhook、签名密钥或群机器人设置。')
    except (httpx.HTTPError, ValueError) as error:
        LOG.warning('Notification transport failed channel=feishu %s', diagnostic_details(error))
        raise NotificationError('飞书网络或响应异常，稍后自动重试。') from None


def send_telegram(token, chat_id, text):
    try:
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            response = client.post(
                f'https://api.telegram.org/bot{token}/sendMessage',
                json={'chat_id': chat_id, 'text': text},
            )
            result = response.json()
            if (
                not response.is_success
                or not isinstance(result, dict)
                or result.get('ok') is not True
            ):
                LOG.warning(
                    'Notification rejected channel=telegram http_status=%s', response.status_code
                )
                raise NotificationError('Telegram 发送失败，请检查机器人凭证或限流')
    except (httpx.HTTPError, ValueError) as error:
        LOG.warning('Notification transport failed channel=telegram %s', diagnostic_details(error))
        raise NotificationError('Telegram 网络或响应异常，下轮自动重试') from None


class NotificationSender:
    """Serialize independent text sends and persist provider pacing without the retired monitor."""

    def __init__(self, settings):
        self.settings = settings
        self.root = settings.log_path / 'collection-notifications'
        self.root.mkdir(parents=True, exist_ok=True)

    def send(self, channel, text, *, guard=lambda: True, lock_timeout=1):
        from app.services.system_integrations import integrations_config

        if channel not in CHANNELS:
            raise NotificationError('未知通知渠道')
        path = self.root / 'delivery-state.sqlite3'
        with portalocker.Lock(str(self.root / 'notification-send.lock'), timeout=lock_timeout):
            if not guard():
                raise NotificationDeferred()
            credentials = integrations_config(self.settings)[channel]
            fields = ('token', 'chat_id') if channel == 'telegram' else ('webhook', 'secret')
            if not all(credentials.get(field) for field in fields):
                raise NotificationDestinationMissing()
            with closing(sqlite3.connect(path, timeout=5)) as db, db:
                db.execute(
                    'CREATE TABLE IF NOT EXISTS pacing(channel TEXT PRIMARY KEY, next_send REAL NOT NULL)'
                )
                path.chmod(0o600)
                row = db.execute(
                    'SELECT next_send FROM pacing WHERE channel=?', (channel,)
                ).fetchone()
                delay = row[0] - time.time() if row else 0
                if delay > 1:
                    raise NotificationDeferred(delay)
                if delay > 0:
                    time.sleep(delay)
                if not guard():
                    raise NotificationDeferred()
                try:
                    if channel == 'telegram':
                        send_telegram(credentials['token'], credentials['chat_id'], text)
                    else:
                        send_feishu(credentials['webhook'], credentials['secret'], text)
                except NotificationError as error:
                    if error.retry_after:
                        db.execute(
                            'INSERT OR REPLACE INTO pacing VALUES(?,?)',
                            (channel, time.time() + error.retry_after),
                        )
                        db.commit()
                    raise
                if channel == 'feishu':
                    db.execute(
                        'INSERT OR REPLACE INTO pacing VALUES(?,?)', (channel, time.time() + 0.65)
                    )
