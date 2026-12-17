"""Short-lived remote login windows; profiles remain on the application server."""
import json
import logging
import os
import re
import threading
import shutil
import tempfile
import time
from urllib.parse import urlsplit
import uuid
from contextlib import contextmanager

import portalocker

from app.core.config import PROJECT_ROOT


PLATFORMS = {'weibo': 'https://weibo.com/login.php', 'xueqiu': 'https://www.xueqiu.com/'}
HOSTS = {
    'weibo': ('weibo.com', 'weibo.cn', 'sina.com.cn', 'sina.cn', 'sinaimg.cn', 'sinajs.cn'),
    'xueqiu': ('xueqiu.com', 'imedao.com', 'qq.com', 'qpic.cn', 'gtimg.com', 'geetest.com'),
}
HOLDING = 'awaiting_collection'
ACTIVE = {'starting', 'waiting', 'verification', 'cancelling', HOLDING}
LIFETIME = 360
COLLECTION_WINDOW_SECONDS = 20 * 60
WIDTH, HEIGHT = 1100, 800
MAX_PAGE_TRANSITIONS = 3
COMMAND_CHECK_INTERVAL = 0.125
FRAME_WAIT_STEPS = 8
logger = logging.getLogger(__name__)


class LoginRestricted(RuntimeError):
    def __init__(self, status):
        self.status = status
        super().__init__('Login identity verification was restricted')


class LoginPageClosed(RuntimeError):
    pass


def browser_error(error):
    """Classify locally; never return exception text containing URLs or credentials."""
    text = str(error).lower()
    if isinstance(error, ModuleNotFoundError) and (getattr(error, 'name', None) or '').startswith('playwright'):
        return 'python_dependency_missing', '服务虚拟环境未安装 Playwright，请使用服务的 Python 安装 backend/requirements.lock.txt'
    if ('executable doesn\'t exist' in text or 'executable not found' in text
            or ('distribution' in text and 'not found' in text)):
        return 'browser_missing', '未找到 Chromium，请用服务对应的虚拟环境运行 scripts/install_social_browser.py，并核对浏览器安装目录'
    if any(word in text for word in ('missing x server', 'missing xserver', 'without having a xserver', '$display')):
        return 'display_unavailable', '已选择显示窗口模式，但服务没有可用显示环境；命令行 Linux 需配置 Xvfb，或改回 SOCIAL_BROWSER_HEADLESS=true'
    if any(word in text for word in ('no usable sandbox', 'operation not permitted', 'failed to move to new namespace', 'running as root without --no-sandbox')):
        return 'sandbox_denied', 'Chromium 沙箱启动被系统拒绝，请检查服务运行账号、用户命名空间及 systemd/AppArmor/容器限制'
    if any(word in text for word in ('error while loading shared libraries', 'host system is missing dependencies', 'cannot open shared object file')):
        return 'system_dependencies_missing', 'Chromium 缺少系统库，请运行虚拟环境中的 python -m playwright install-deps chromium'
    if isinstance(error, PermissionError) or any(word in text for word in ('permission denied', 'eacces', 'read-only file system')):
        return 'permission_denied', '服务账号无法读取浏览器或写入会话目录，请检查 .runtime/playwright 和 LOG_DIR 的权限及 systemd 路径限制'
    if any(word in text for word in ('processsingleton', 'singletonlock', 'profile appears to be in use')):
        return 'profile_busy', '浏览器资料目录被其他进程占用，请检查是否存在残留浏览器；不要在浏览器运行时删除资料目录'
    if any(word in text for word in ('execution context was destroyed', 'cannot find context with specified id',
                                     'frame was detached', 'frame has been detached')):
        return 'page_navigating', '登录页正在跳转，连续等待后仍未稳定，请重新打开扫码窗口'
    if isinstance(error, LoginPageClosed):
        return 'page_closed', '官方登录标签页已关闭，且未能确认登录，请重新打开扫码窗口'
    if any(word in text for word in ('target crashed', 'page crashed')):
        return 'page_crashed', '登录页面渲染进程崩溃，请检查浏览器运行环境和服务器资源'
    if any(word in text for word in ('target page, context or browser has been closed',
                                     'browser has been closed', 'browser closed', 'target closed')):
        return 'browser_closed', '登录标签页或浏览器连接已关闭，请查看服务日志中的关闭、崩溃及断连状态'
    if 'net::err_' in text:
        return 'network_failed', '服务器访问官方登录页失败，请检查 DNS、代理、TLS 和出口网络'
    if type(error).__name__ == 'TimeoutError':
        return 'timeout', '官方登录页加载或操作超时，请检查服务器网络后重试'
    if isinstance(error, (json.JSONDecodeError, UnicodeDecodeError)):
        return 'invalid_response', '登录验证未得到预期数据，可能为平台验证页或接口变化，请检查官方登录画面'
    if 'protocol error' in text:
        return 'browser_protocol_error', '浏览器协议操作失败，请查看服务日志中的操作阶段与浏览器状态'
    return 'browser_failed', '浏览器进程或登录操作失败，请运行 scripts/check_social_browser.py 检查启动环境；若检查通过，请反馈本页失败阶段'


def browser_diagnostics(error, context=None, page=None, events=None):
    """Allowlisted metadata only. Never log exception text, page URLs or contents."""
    name = type(error).__name__
    details = {'error_type': name if name in {
        'Error', 'TimeoutError', 'TargetClosedError', 'RuntimeError', 'PermissionError',
        'ModuleNotFoundError', 'JSONDecodeError', 'UnicodeDecodeError', 'LoginPageClosed',
        'OSError', 'ValueError', 'TypeError', 'AttributeError', 'LockException',
    } else 'OtherError', 'page_count': None, 'page_closed': None, 'browser_connected': None}
    details.update({key: bool((events or {}).get(key))
                    for key in ('page_crashed', 'context_closed', 'browser_disconnected')})
    # These calls inspect local Playwright state, not the page or network.
    try:
        if page is not None:
            details['page_closed'] = page.is_closed()
        if context is not None:
            details['page_count'] = sum(not item.is_closed() for item in context.pages)
            if context.browser is not None:
                details['browser_connected'] = context.browser.is_connected()
    except Exception:
        pass
    return details


def allowed_url(platform, url):
    parsed = urlsplit(url)
    host = (parsed.hostname or '').lower()
    return parsed.scheme == 'https' and parsed.port in (None, 443) and any(
        host == suffix or host.endswith('.' + suffix) for suffix in HOSTS[platform])


def authenticated_xueqiu(cookies, user):
    """Guest cookies alone must never be accepted as a logged-in account."""
    values = {item['name']: item['value'] for item in cookies}
    return (bool(values.get('xq_a_token') and values.get('xq_r_token'))
            and str(values.get('u', '')).isdigit() and isinstance(user, dict)
            and str(user.get('id', '')) == values['u'] and bool(user.get('screen_name')))


class BrowserLogin:
    def __init__(self, settings, monitor):
        self.settings, self.monitor = settings, monitor
        self.root = monitor.root / 'browser-login'
        self.profiles = monitor.root / 'browser-profiles'
        for path in (self.root, self.profiles):
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            if os.name != 'nt':
                path.chmod(0o700)
        self.threads = []
        self.stopping = threading.Event()

    @property
    def available(self):
        return True  # Access is enforced by the unified administrator session.

    def path(self, platform, kind):
        if platform not in PLATFORMS:
            raise ValueError('不支持的平台')
        return self.root / f'{platform}.{kind}'

    def write(self, path, data):
        temporary = path.with_name(path.name + '.' + uuid.uuid4().hex)
        try:
            with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as file:
                file.write(self.monitor.cipher.encrypt(data))
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def read(self, path):
        try:
            return self.monitor.cipher.decrypt(path.read_bytes())
        except FileNotFoundError:
            return None

    def raw_status(self, platform):
        data = self.read(self.path(platform, 'state'))
        return json.loads(data) if data else {'state': 'idle', 'message': '尚未打开登录窗口'}

    def status(self, platform):
        result = self.raw_status(platform)
        if result['state'] in ACTIVE and (result['expires_at'] <= time.time()
                                         or result.get('updated_at', 0) < time.time() - 70):
            if result.get('scan_saved_at'):
                result = dict(result, state='success', message='登录正常', image=False,
                              window_notice='窗口已超时关闭，登录已保存，采集尚未确认成功。')
            else:
                result = dict(result, state='expired', message='扫码已超时，请重新扫码', image=False)
        if result['state'] in ACTIVE:
            pending = self.read(self.path(platform, 'command'))
            command = json.loads(pending) if pending else {}
            if command.get('id') == result.get('id') and command.get('action') == 'cancel':
                result = dict(result, state='cancelling', message='正在关闭扫码窗口…', image=False)
        login = self.monitor.platform_login(platform)
        # Compatibility for credentials verified before monitor-derived state existed.
        if login['state'] == 'unknown' and 'source' not in login and result['state'] == 'success':
            login = dict(state='normal', checked_at=result.get('updated_at'), source='scan')
        return dict(result, session=login)

    def logout(self, platform):
        lease = portalocker.Lock(str(self.path(platform, 'lock')), timeout=0)
        try:
            lease.acquire()
        except portalocker.exceptions.LockException:
            raise ValueError('请先取消正在进行的扫码登录') from None
        try:
            self.monitor.update_config({platform + '_cookie': ''})
            profile = self.profiles / platform
            # Remove only this platform's local browser credentials, never a resolved external path.
            if profile.is_symlink() or profile.resolve().parent != self.profiles.resolve():
                raise ValueError('浏览器凭据目录异常，请检查服务目录')
            if profile.exists():
                shutil.rmtree(profile)
            for kind in ('image', 'command'):
                self.path(platform, kind).unlink(missing_ok=True)
            self.save(platform, {}, state='idle', message='未登录', image=False)
            return self.status(platform)
        finally:
            lease.release()

    def active(self, platform):
        status = self.status(platform)
        # Collection may continue under the normal scheduler, but never bypass a platform pause.
        return status['state'] in ACTIVE and not status.get('scan_saved_at')

    def save(self, platform, record, **changes):
        record.update(changes, updated_at=time.time())
        self.write(self.path(platform, 'state'), json.dumps(record, ensure_ascii=False).encode())

    def start(self, platform):
        current = self.status(platform)
        if current['state'] in ACTIVE or current['session']['state'] == 'normal':
            return current
        lease = portalocker.Lock(str(self.path(platform, 'lock')), timeout=0)
        try:
            lease.acquire()
        except portalocker.exceptions.LockException:
            current = self.status(platform)
            if current['state'] in ACTIVE:
                return current
            raise ValueError('该平台已有登录窗口，请先完成或取消') from None
        state = {'id': uuid.uuid4().hex, 'state': 'starting', 'message': '正在打开官方登录页',
                 'expires_at': time.time() + LIFETIME, 'image': False, 'revision': 0,
                 'hold_after_scan': platform == 'xueqiu'
                 and current['session'].get('pause_reason_code') == 'captcha_required'}
        try:
            self.path(platform, 'command').unlink(missing_ok=True)
            self.path(platform, 'image').unlink(missing_ok=True)
            self.save(platform, state)
            thread = threading.Thread(target=self.run, args=(platform, state, lease), daemon=True)
            self.threads = [item for item in self.threads if item.is_alive()]
            self.threads.append(thread)
            thread.start()
        except BaseException:
            lease.release()
            raise
        return state

    def action(self, platform, job_id, action, x=None, y=None):
        with portalocker.Lock(str(self.path(platform, 'commands.lock')), timeout=2):
            state = self.status(platform)
            if state.get('id') != job_id or state['state'] not in ACTIVE:
                raise ValueError('登录窗口已结束，请重新打开')
            if action in {'click', 'scroll_up', 'scroll_down'} and not state.get('image'):
                raise ValueError('登录画面正在更新，请稍后操作')
            if action == 'click' and not (x is not None and y is not None and 0 <= x < WIDTH and 0 <= y < HEIGHT):
                raise ValueError('点击位置超出登录画面')
            # A single outstanding command avoids an unbounded remote interaction queue.
            if self.path(platform, 'command').exists() and action != 'cancel':
                raise ValueError('上一操作仍在处理中，请稍后再试')
            self.write(self.path(platform, 'command'), json.dumps({
                'id': job_id, 'action': action, 'x': x, 'y': y}).encode())
        return self.status(platform)

    def command(self, platform):
        with portalocker.Lock(str(self.path(platform, 'commands.lock')), timeout=2):
            data = self.read(self.path(platform, 'command'))
            self.path(platform, 'command').unlink(missing_ok=True)
        return json.loads(data) if data else None

    def wait_for_frame_or_command(self, platform):
        # Keep the screenshot rate bounded, but wake promptly for a command from any API worker.
        pending = self.path(platform, 'command')
        for _ in range(FRAME_WAIT_STEPS):
            if pending.exists() or self.stopping.wait(COMMAND_CHECK_INTERVAL):
                return

    def image(self, platform, job_id):
        state = self.status(platform)
        if state.get('id') != job_id or state['state'] not in ACTIVE or not state.get('image'):
            return None
        return self.read(self.path(platform, 'image'))

    def verify(self, platform, context, page):
        origin = 'https://m.weibo.cn/' if platform == 'weibo' else 'https://www.xueqiu.com/'
        cookies = context.cookies([origin])
        if platform == 'weibo':
            if not any(item['name'] == 'SUB' for item in cookies):
                return None
            response = context.request.get('https://m.weibo.cn/api/config', timeout=12000, max_redirects=0)
            if response.status in (401, 403, 418, 429, 567):
                raise LoginRestricted(response.status)
            if response.status != 200:
                return None
            data = response.json().get('data', {})
            if not data.get('login') or not data.get('uid'):
                return None
        else:
            values = {item['name']: item['value'] for item in cookies}
            if not (values.get('xq_a_token') and values.get('xq_r_token')):
                return None
            if urlsplit(page.url).hostname not in ('xueqiu.com', 'www.xueqiu.com'):
                return None
            # Use the same browser session/network stack as the site's login component.
            result = page.evaluate('''async () => {
                try {
                    const response = await fetch('https://www.xueqiu.com/user/show.json', {
                        credentials: 'include', redirect: 'error',
                        headers: {'X-Requested-With': 'XMLHttpRequest'},
                        signal: AbortSignal.timeout(12000),
                    });
                    const data = response.ok ? await response.json() : null;
                    return {status: response.status, user: data && {
                        id: data.id, screen_name: data.screen_name,
                    }};
                } catch { return {status: 0}; }
            }''')
            if result.get('status') in (401, 403, 418, 429, 567):
                raise LoginRestricted(result['status'])
            user = result.get('user') if result.get('status') == 200 else None
            if not authenticated_xueqiu(cookies, user):
                return None
        # Re-read after the verification request, which can rotate session cookies.
        return '; '.join(f"{item['name']}={item['value']}" for item in context.cookies([origin]))

    @contextmanager
    def browser_context(self, playwright, platform):
        profile = self.profiles / platform
        profile.mkdir(mode=0o700, exist_ok=True)
        options = {'headless': self.settings.social_browser_headless, 'chromium_sandbox': os.name != 'nt',
                   'viewport': {'width': WIDTH, 'height': HEIGHT},
                   'accept_downloads': False, 'service_workers': 'block'}
        if self.settings.social_browser_channel:
            options['channel'] = self.settings.social_browser_channel
        # A fresh profile avoids restoring multiple old tabs/windows. Only encrypted
        # cookies survive; localStorage and browser history are discarded at close.
        with tempfile.TemporaryDirectory(prefix=platform + '-', dir=self.profiles,
                                         ignore_cleanup_errors=True) as temporary:
            context = playwright.chromium.launch_persistent_context(temporary, **options)
            failed = False
            try:
                snapshot = self.read(profile / 'cookies.enc')
                if snapshot and self.monitor.platform_login(platform)['state'] not in ('expired', 'restricted', 'logged_out'):
                    context.add_cookies(json.loads(snapshot))
                yield context
            except BaseException:
                failed = True
                raise
            finally:
                try:
                    if not failed and self.monitor.platform_login(platform)['state'] == 'normal':
                        self.write(profile / 'cookies.enc', json.dumps(context.cookies()).encode())
                except Exception as error:
                    # The verified credential is already in the encrypted monitor DB.
                    # Optional profile persistence must not overwrite success or a primary failure.
                    self.log_cleanup_error(platform, '保存浏览器凭据快照', error, context)
                finally:
                    try:
                        context.close()
                    except Exception as error:
                        self.log_cleanup_error(platform, '关闭浏览器', error, context)

    def log_cleanup_error(self, platform, stage, error, context):
        logger.warning('Browser login cleanup failed platform=%s stage=%s code=%s diagnostics=%s',
                       platform, stage, browser_error(error)[0],
                       json.dumps(browser_diagnostics(error, context), sort_keys=True))

    def complete(self, platform, state, credential):
        # Serialize completion against a concurrent cancellation request from any worker.
        with portalocker.Lock(str(self.path(platform, 'commands.lock')), timeout=2):
            pending = self.read(self.path(platform, 'command'))
            command = json.loads(pending) if pending else {}
            cancelled = command.get('id') == state['id'] and command.get('action') == 'cancel'
            if cancelled or self.stopping.is_set() or time.time() >= state['expires_at']:
                return False
            self.monitor.update_config({platform + '_cookie': credential}, verified_platform=platform)
            if state.get('hold_after_scan'):
                stamp = time.time()
                self.save(platform, state, state=HOLDING, scan_saved_at=stamp,
                          expires_at=state['expires_at'] if state.get('scan_saved_at')
                          else stamp + COLLECTION_WINDOW_SECONDS,
                          window_notice='已确认并保存当前登录状态。请在完成平台验证后手动恢复监控。'
                          if state.get('scan_saved_at') else None,
                          message='扫码成功，画面保留至采集成功')
            else:
                self.save(platform, state, state='success', image=False, message='登录正常')
            return True

    def run(self, platform, state, lease):
        started_at = time.monotonic()
        stage = '启动浏览器'
        context = page = None
        diagnostics = None
        transitions = 0
        events = {'page_crashed': False, 'context_closed': False, 'browser_disconnected': False}
        try:
            from playwright.sync_api import sync_playwright
            os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH', str(PROJECT_ROOT / '.runtime' / 'playwright'))
            with sync_playwright() as playwright, self.browser_context(playwright, platform) as context:
                try:
                    context.on('close', lambda _: events.update(context_closed=True))
                    if context.browser is not None:
                        context.browser.on('disconnected', lambda _: events.update(browser_disconnected=True))
                    observed_pages = set()

                    def observe(item):
                        if item not in observed_pages:
                            observed_pages.add(item)
                            item.set_default_timeout(10000)
                            item.on('dialog', lambda dialog: dialog.dismiss())
                            item.on('crash', lambda _: events.update(page_crashed=True))

                    context.on('page', observe)
                    context.route('**/*', lambda route: route.continue_() if allowed_url(platform, route.request.url)
                                  else route.abort())
                    context.route_web_socket('**/*', lambda socket: socket.close())
                    page = context.pages[0] if context.pages else context.new_page()
                    observe(page)
                    stage = '打开官方登录页'
                    response = page.goto(PLATFORMS[platform], wait_until='domcontentloaded', timeout=45000)
                    if response and response.status in (401, 403, 418, 429, 567):
                        self.save(platform, state, state='blocked', image=False,
                                  http_status=response.status, error_code='login_page_restricted',
                                  message=f'平台登录页返回 HTTP {response.status}，当前浏览器会话访问受限，已停止重试；这不表示已确认服务器 IP 被封')
                        return
                    last_probe = 0
                    opened_at = time.time()
                    open_xueqiu_entry = platform == 'xueqiu'
                    previous_screenshot = None
                    while time.time() < state['expires_at'] and not self.stopping.is_set():
                        try:
                            stage = '读取登录操作'
                            command = self.command(platform)
                            if command and command['id'] == state['id'] and command['action'] == 'cancel':
                                if state.get('scan_saved_at'):
                                    self.save(platform, state, state='success', image=False,
                                              window_notice='已关闭窗口，登录凭据仍保留。')
                                else:
                                    self.save(platform, state, state='cancelled', message='登录已取消', image=False)
                                return
                            if state.get('scan_saved_at') and self.monitor.collection_succeeded_since(
                                    platform, state['scan_saved_at']):
                                self.save(platform, state, state='success', image=False,
                                          window_notice='采集成功，窗口已关闭。')
                                return
                            stage = '查找登录页面'
                            pages = [item for item in context.pages if not item.is_closed()]
                            if not pages:
                                # A scan popup can close after setting cookies. Never query the stale page.
                                # Weibo's mobile identity check does not require a live page or create a new one.
                                if platform == 'weibo' and not events['context_closed']:
                                    stage = '验证平台登录状态'
                                    credential = self.verify(platform, context, None)
                                    if credential:
                                        stage = '保存登录凭据'
                                        if self.complete(platform, state, credential):
                                            return
                                        continue
                                    # Verification may take time; let cancellation/expiry win even
                                    # when it returns no credential, instead of reporting page_closed.
                                    if (self.stopping.is_set() or time.time() >= state['expires_at']
                                            or self.status(platform)['state'] == 'cancelling'):
                                        continue
                                stage = '查找登录页面'
                                raise LoginPageClosed()
                            page = pages[-1]
                            observe(page)
                            if command and command['id'] == state['id']:
                                if command['action'] == 'reload':
                                    stage = '重新打开官方登录页'
                                    response = page.goto(PLATFORMS[platform], wait_until='domcontentloaded', timeout=45000)
                                    if response and response.status in (401, 403, 418, 429, 567):
                                        raise LoginRestricted(response.status)
                                    last_probe = 0
                                elif command['action'] == 'click':
                                    stage = '点击登录画面'
                                    page.mouse.click(command['x'], command['y'])
                                elif command['action'] in {'scroll_up', 'scroll_down'}:
                                    stage = '滚动登录画面'
                                    page.mouse.wheel(0, 560 if command['action'] == 'scroll_down' else -560)
                                elif command['action'] == 'check':
                                    last_probe = 0
                            # Don't block the first frame for a login entry that may never appear.
                            if open_xueqiu_entry:
                                if command or time.time() - opened_at >= 15:
                                    open_xueqiu_entry = False
                                else:
                                    stage = '打开官方登录入口'
                                    entry = page.get_by_text(
                                        re.compile(r'^\s*登录\s*(?:[/／]\s*注册)?\s*$'),
                                    ).filter(visible=True).first
                                    if entry.is_visible():
                                        open_xueqiu_entry = False
                                        try:
                                            entry.click(timeout=750)
                                        except Exception as error:
                                            if type(error).__name__ != 'TimeoutError':
                                                raise
                            stage = '读取登录画面'
                            text = page.locator('body').inner_text(timeout=10000)
                            if (platform == 'weibo' and '/visitor/visitor' in urlsplit(page.url).path
                                    and time.time() - opened_at > 25):
                                self.save(platform, state, state='blocked', image=False,
                                          message='微博停留在访客验证页，服务器未能进入登录页。请检查服务器网络或在平台处理后重试')
                                return
                            if any(word in text for word in ('安全策略拦截', '访问被拒绝', 'Access Denied')):
                                self.save(platform, state, state='blocked', message='平台拒绝服务器访问。请检查服务器网络或联系平台处理，程序已停止重试', image=False)
                                return
                            verification = any(word in text for word in ('请输入验证码', '请完成安全验证', '拖动滑块'))
                            holding = bool(state.get('scan_saved_at'))
                            check_requested = command and command['id'] == state['id'] and command['action'] == 'check'
                            if not verification and ((holding and check_requested)
                                                     or (not holding and time.time() - last_probe >= 10)):
                                last_probe = time.time()
                                stage = '验证平台登录状态'
                                try:
                                    credential = self.verify(platform, context, page)
                                except LoginRestricted:
                                    if not holding:
                                        raise
                                    credential = None
                                if credential:
                                    stage = '保存登录凭据'
                                    if self.complete(platform, state, credential) and state['state'] != HOLDING:
                                        return
                                    continue
                                if holding:
                                    self.save(platform, state, window_notice='雪球尚未确认验证后的登录状态，未更新凭据。')
                            stage = '截取登录画面'
                            screenshot = page.screenshot(type='png', timeout=15000)
                            stage = '保存登录画面'
                            if screenshot != previous_screenshot or not state.get('image'):
                                self.write(self.path(platform, 'image'), screenshot)
                                if previous_screenshot is None:
                                    logger.info('Browser login first frame platform=%s job=%s seconds=%.3f',
                                                platform, state['id'], time.monotonic() - started_at)
                                previous_screenshot = screenshot
                                state['revision'] += 1
                            self.save(platform, state, state=HOLDING if holding else 'verification' if verification else 'waiting',
                                      image=True, challenge_visible=verification,
                                      message='平台要求人工验证，请查看官方画面' if verification else
                                      '扫码成功，画面保留至采集成功' if holding else
                                      '请选择官方扫码入口，用对应应用扫描并确认；可点击下方画面切换登录方式')
                            transitions = 0
                            self.wait_for_frame_or_command(platform)
                        except Exception as error:
                            details = browser_diagnostics(error, context, page, events)
                            code = browser_error(error)[0]
                            healthy = (not details['context_closed'] and not details['browser_disconnected']
                                       and not details['page_crashed'] and details['browser_connected'] is not False)
                            changed = (code == 'page_navigating' or
                                       (code == 'browser_closed' and details['page_closed'] is True
                                        and (details['page_count'] or platform == 'weibo')))
                            # Retry only local page observations after a recognized transition. Commands
                            # were consumed once above: never replay clicks/reloads or retry a denial.
                            if (stage in {'打开官方登录入口', '点击登录画面', '滚动登录画面',
                                          '读取登录画面', '验证平台登录状态', '截取登录画面'}
                                    and healthy and changed and transitions < MAX_PAGE_TRANSITIONS):
                                transitions += 1
                                logger.info('Browser login page changed platform=%s job=%s stage=%s code=%s attempt=%s diagnostics=%s',
                                            platform, state['id'], stage, code, transitions, json.dumps(details, sort_keys=True))
                                self.save(platform, state, state=HOLDING if state.get('scan_saved_at') else 'waiting', image=False,
                                          message='登录页正在跳转，正在等待官方页面稳定')
                                last_probe = 0
                                self.stopping.wait(1)
                                continue
                            raise
                    if state.get('scan_saved_at'):
                        self.save(platform, state, state='success', image=False,
                                  window_notice='窗口已超时关闭，登录已保存，采集尚未确认成功。')
                    else:
                        self.save(platform, state, state='expired', image=False, message='登录窗口已结束，请重新打开')
                except Exception as error:
                    # Capture BEFORE our own cleanup closes the browser and changes these flags.
                    diagnostics = browser_diagnostics(error, context, page, events)
                    raise
        except Exception as error:
            if isinstance(error, LoginRestricted):
                self.save(platform, state, state='blocked', image=False, error_code='login_verification_restricted',
                          http_status=error.status, stage=stage,
                          message=f'登录校验或页面返回 HTTP {error.status}，已停止重试，请在官方浏览器检查账号状态')
                return
            code, reason = browser_error(error)
            diagnostics = diagnostics or browser_diagnostics(error, context, page, events)
            logger.warning('Browser login failed platform=%s job=%s stage=%s code=%s transitions=%s diagnostics=%s',
                           platform, state['id'], stage, code, transitions, json.dumps(diagnostics, sort_keys=True))
            self.save(platform, state, state='error', image=False, error_code=code, stage=stage,
                      diagnostics=diagnostics, message=f'{stage}：{reason}（{code}）')
        finally:
            # Releasing the platform lease must not depend on screenshot cleanup succeeding.
            try:
                self.path(platform, 'image').unlink(missing_ok=True)
            finally:
                lease.release()

    def stop(self):
        self.stopping.set()
        for thread in self.threads:
            thread.join(timeout=50)
