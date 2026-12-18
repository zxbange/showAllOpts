"""Update an existing native Linux deployment; never writes database data/configuration."""
import argparse
from contextlib import contextmanager
import datetime as dt
import getpass
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import tempfile
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
LOG = logging.getLogger('deploy')
NON_INTERACTIVE = False
RESTRICTED_HELPER = False
ADMIN_HELPER = '/usr/local/libexec/showallopts-admin'
PROC = Path('/proc')
INTERRUPT_SIGNALS = (signal.SIGINT, signal.SIGTERM) + ((signal.SIGHUP,) if hasattr(signal, 'SIGHUP') else ())


class DeployError(RuntimeError):
    pass


class InspectionBlocked(DeployError):
    """A retry cannot safely resolve this inspection failure."""


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description='Update an existing Linux systemd + Nginx deployment.')
    parser.add_argument('--web-root', default='/var/www/showallopts', help='Existing Nginx static root')
    parser.add_argument('--service', default='showallopts-api', help='Existing systemd API service')
    parser.add_argument('--remote', default='origin')
    parser.add_argument('--branch', default='main')
    parser.add_argument('--skip-pull', action='store_true', help='Deploy the current clean local commit without fetching')
    parser.add_argument('--api-url', default='http://127.0.0.1:8000', help='Direct local API URL')
    parser.add_argument('--web-url', help='Optional actual website URL, including custom HTTP/HTTPS port')
    parser.add_argument('--commit', help='Exact tested 40-character commit SHA')
    parser.add_argument('--non-interactive', action='store_true', help='Never prompt; use existing sudo permissions only')
    parser.add_argument('--restricted-helper', action='store_true',
                        help='Ubuntu automation: fixed service helper; static files written as the service user')
    return parser.parse_args(argv)


def run(args, *, capture=False, env=None, cwd=None, timeout=900, require_clean_stderr=False):
    child_env = dict(os.environ if env is None else env)
    if NON_INTERACTIVE:
        child_env.update(GIT_TERMINAL_PROMPT='0', GIT_SSH_COMMAND='ssh -oBatchMode=yes',
                         PIP_NO_INPUT='1', CI='true')
    interactive_sudo = args[0] == 'sudo' and not NON_INTERACTIVE
    process = subprocess.Popen(args, cwd=cwd or ROOT, env=child_env, text=True,
                               stdin=None if interactive_sudo else subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               start_new_session=not interactive_sudo)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except BaseException:
        # Reap the entire command group before recovery can touch its files.
        handlers = {sig: signal.signal(sig, signal.SIG_IGN) for sig in INTERRUPT_SIGNALS}
        try:
            try:
                if interactive_sudo:
                    process.terminate()  # sudo remains attached to the terminal and forwards signals.
                else:
                    os.killpg(process.pid, signal.SIGTERM)
                process.communicate(timeout=5)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                pass
            # A leader can exit while a grandchild keeps running with closed pipes.
            try:
                if interactive_sudo:
                    process.kill()
                else:
                    os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.communicate(timeout=5)
        finally:
            for sig, handler in handlers.items():
                signal.signal(sig, handler)
        raise
    if require_clean_stderr and stderr.strip():
        # Never relay stderr: diagnostics can include private paths.
        if args[:3] == ['sudo', '-n', 'lsof']:
            if stderr.lstrip().startswith('sudo:'):
                raise InspectionBlocked('sudo diagnostic during lsof inspection')
            if "can't stat()" in stderr:
                raise DeployError('lsof filesystem metadata unavailable')
            raise DeployError('lsof reported incomplete inspection')
        raise DeployError('Command reported incomplete inspection: '+Path(args[0]).name)
    if process.returncode:
        raise DeployError('Command failed: {} (exit {}).'.format(Path(args[0]).name, process.returncode))
    if not capture:
        LOG.info('Completed: %s', Path(args[0]).name)
    return stdout.strip()


def sudo(*args):
    if RESTRICTED_HELPER:
        operations = {('-v',): 'check', ('nginx', '-t'): 'nginx-test',
                      ('systemctl', 'stop', 'showallopts-api'): 'api-stop',
                      ('systemctl', 'restart', 'showallopts-api'): 'api-restart'}
        if args in operations:
            return ['sudo', '-n', ADMIN_HELPER, operations[args]]
        if args and args[0] in ('rsync', 'install', 'mv', 'rm'):
            return list(args)  # Dedicated site directory belongs to the deployment user.
        raise DeployError('Operation is not supported by the restricted Ubuntu helper.')
    return ['sudo'] + (['-n'] if NON_INTERACTIVE else []) + list(args)


def property_value(service, name):
    return run(['systemctl', 'show', service, '--property='+name, '--value'], capture=True, timeout=30)


def validate_url(value, local=False):
    url = urlsplit(value)
    if (url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password
            or url.query or url.fragment or url.path not in ('', '/')
            or (local and url.hostname not in ('localhost', '127.0.0.1', '::1'))):
        raise DeployError('Use a site origin URL without credentials, path or query; --api-url must be loopback.')
    if local and url.hostname == 'localhost':
        value = value.replace('://localhost', '://127.0.0.1', 1)
    return value.rstrip('/')


def static_root(value):
    path = Path(value)
    if not path.is_absolute():
        raise DeployError('--web-root must be an absolute existing directory.')
    path = path.resolve()
    reserved = {'/', '/home', '/var', '/var/www', '/usr', '/usr/share', '/usr/share/nginx', '/etc', '/tmp'}
    if (str(path) in reserved or path == ROOT or path in ROOT.parents or ROOT in path.parents
            or not path.is_dir()):
        raise DeployError('--web-root must be the dedicated existing site directory, outside the source tree.')
    return path


@contextmanager
def deployment_lock():
    import fcntl  # Linux only; keep help and unit tests portable.
    runtime = ROOT / '.runtime'
    runtime.mkdir(exist_ok=True)
    with (runtime / 'deploy.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DeployError('Another deployment is running in this project.') from None
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def require_combined_runtime(check_env, service=None):
    """The existing CD transaction owns API only; never cut over a split deployment.

    Parse the role with the live application's configuration dependency, even
    when the currently deployed application predates the role setting. Do not
    print configuration values or import application startup code.
    """
    if service is not None:
        # A service override can change while the staged build is running. Do
        # not activate with a different role, config source, or service env.
        current = dict(item.split('=', 1) for item in
                       shlex.split(property_value(service, 'Environment')) if '=' in item)
        config = current.get('APP_ENV_FILE')
        if property_value(service, 'EnvironmentFiles') or not config:
            raise DeployError('Service environment changed during release preparation.')
        candidate = Path(config)
        if not candidate.is_absolute():
            candidate = ROOT / candidate
        current['APP_ENV_FILE'] = str(candidate.resolve())
        effective = {'PATH': os.defpath, 'HOME': str(Path.home()), 'LANG': 'C.UTF-8', **current}
        if effective != check_env:
            raise DeployError('Service environment changed during release preparation.')
    code = """
from typing import Literal
import os
from pydantic_settings import BaseSettings, SettingsConfigDict
class DeployRole(BaseSettings):
    collection_runtime_role: Literal['combined', 'split-api', 'queue-worker'] = 'combined'
    model_config = SettingsConfigDict(extra='ignore', env_file_encoding='utf-8')
if DeployRole(_env_file=os.environ['APP_ENV_FILE']).collection_runtime_role != 'combined':
    raise SystemExit(1)
"""
    try:
        run([str(ROOT / 'backend/.venv/bin/python'), '-c', code],
            cwd=ROOT / 'backend', env=check_env, capture=True, timeout=30)
    except Exception:
        raise DeployError('API-only deployment requires verified combined runtime. '
                          'Split runtime must use coordinated API/worker deployment.') from None

    # Reject the documented worker unit if it is running or transitioning, even
    # when someone has already changed the API configuration back to combined.
    # list-units succeeds if that exact unit has never been installed.
    units = run(['systemctl', 'list-units', '--all', '--type=service',
                 '--no-legend', '--no-pager', '--plain', 'showallopts-queue-worker.service'],
                capture=True, timeout=30)
    for row in units.splitlines():
        fields = row.split()
        if len(fields) < 4 or fields[0] != 'showallopts-queue-worker.service':
            raise DeployError('Cannot verify independent queue worker service state.')
        if fields[2] not in ('inactive', 'failed'):
            raise DeployError('Independent queue worker is not stopped; API-only deployment refused.')



def preflight(options):
    for name in ('git', 'node', 'npm', 'sudo', 'systemctl', 'rsync'):
        if not shutil.which(name):
            raise DeployError('Missing executable: {}. Load your Node.js/nvm environment first.'.format(name))
    for value in (options.service, options.remote, options.branch):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_./-]*', value):
            raise DeployError('Invalid service, remote or branch name.')
    if options.commit is not None and not re.fullmatch(r'[0-9a-fA-F]{40}', options.commit):
        raise DeployError('--commit requires a full 40-character SHA.')
    options.api_url = validate_url(options.api_url, local=True)
    if options.web_url:
        options.web_url = validate_url(options.web_url)
    web_root = static_root(options.web_root)
    if RESTRICTED_HELPER:
        if (not NON_INTERACTIVE or options.service != 'showallopts-api' or not options.web_url
                or web_root != Path('/var/www/showallopts')):
            raise DeployError('Restricted helper requires non-interactive mode, the fixed API service/static root and --web-url.')
        for item in (web_root, *web_root.rglob('*')):
            if item.is_symlink() or item.stat().st_uid != os.getuid() or not os.access(item, os.W_OK):
                raise DeployError('Restricted helper requires a symlink-free static tree owned/writable by the service user.')
        if shutil.which('selinuxenabled') and subprocess.run(['selinuxenabled'], capture_output=True).returncode == 0:
            raise DeployError('Restricted helper is for Ubuntu without enforcing SELinux; manual policy required.')
    if Path(run(['git', 'rev-parse', '--show-toplevel'], capture=True)).resolve() != ROOT:
        raise DeployError('Project must be its own Git checkout.')
    if run(['git', 'status', '--porcelain', '--untracked-files=normal'], capture=True):
        raise DeployError('Working tree has local changes/untracked files. Commit or move them first; ignored config/logs are preserved.')
    if run(['git', 'branch', '--show-current'], capture=True) != options.branch:
        raise DeployError('Checkout does not match --branch. Switch branches explicitly before deploying.')
    run(['node', '-e', 'const [a,b]=process.versions.node.split(".").map(Number); process.exit(a<22 || (a===22 && b<12) ? 1 : 0)'])
    run(sudo('-v'), timeout=30)
    if property_value(options.service, 'LoadState') != 'loaded':
        raise DeployError('Install and configure the systemd service first.')
    if property_value(options.service, 'User') != getpass.getuser():
        raise DeployError('Run as the systemd service user, without sudo on deploy.sh.')
    if Path(property_value(options.service, 'WorkingDirectory')).resolve() != ROOT / 'backend':
        raise DeployError('systemd WorkingDirectory does not match this checkout; fix its override first.')
    command = property_value(options.service, 'ExecStart')
    if str(ROOT / 'backend/.venv/bin/python') not in command or str(ROOT / 'backend/run.py') not in command:
        raise DeployError('systemd ExecStart does not use this checkout; fix its override first.')
    if property_value(options.service, 'EnvironmentFiles'):
        raise DeployError('Use the documented APP_ENV_FILE configuration, not systemd EnvironmentFile, before deploying.')
    service_env = dict(item.split('=', 1) for item in shlex.split(property_value(options.service, 'Environment')) if '=' in item)
    config = service_env.get('APP_ENV_FILE', '')
    if not config:
        raise DeployError('Set APP_ENV_FILE=config/app.config in the systemd override first.')
    config_path = Path(config)
    if not config_path.is_absolute():
        config_path = ROOT / config_path
    options.config_paths = []
    for candidate in (config_path, config_path.resolve()):
        if candidate.is_relative_to(ROOT):
            options.config_paths.append(candidate.relative_to(ROOT).as_posix())
    tracked = run(['git', 'ls-files'], capture=True).splitlines()
    if any(paths_overlap(path, config) for path in tracked for config in options.config_paths):
        raise DeployError('APP_ENV_FILE or its parent is Git-tracked; move private configuration outside tracked source.')
    with config_path.open('rb'):
        pass  # Check readability without printing its contents or overwriting it.
    service_env['APP_ENV_FILE'] = str(config_path.resolve())
    # Match service variables, not interactive-shell DB_* overrides.
    check_env = {'PATH': os.defpath, 'HOME': str(Path.home()), 'LANG': 'C.UTF-8', **service_env}
    require_combined_runtime(check_env)
    run(sudo('nginx', '-t'), timeout=30)
    run(['systemctl', 'is-active', '--quiet', 'nginx'])
    return web_root, check_env


def health_check(base_url, attempts=20):
    opener = build_opener(ProxyHandler({}))  # Local checks must not use shell HTTP proxies.
    for attempt in range(attempts):
        try:
            with opener.open(base_url + '/api/v1/health', timeout=3) as response:
                if response.geturl() != base_url + '/api/v1/health':
                    raise DeployError('Health endpoint redirected; check the exact origin.')
                payload = json.load(response)
            if isinstance(payload, dict) and payload.get('status') == 'ok' and payload.get('service') == 'showallopts-api':
                return
        except (URLError, OSError, ValueError):
            pass
        if attempt + 1 < attempts:
            time.sleep(2)
    raise DeployError('Health check failed. Check systemd, application logs and the configured URL/proxy.')


def publish_frontend(web_root, dist):
    if not (dist / 'index.html').is_file() or not (dist / 'assets').is_dir():
        raise DeployError('Frontend build output is incomplete.')
    # Copy assets first, retain old hashed assets, then atomically switch index.html.
    run(sudo('rsync', '-rlt', '--checksum', '--chmod=D755,F644', '--exclude=/index.html', str(dist)+'/', str(web_root)+'/'), timeout=120)
    temporary_index = web_root / '.showallopts-index.next'
    run(sudo('install', '-m', '0644', str(dist / 'index.html'), str(temporary_index)), timeout=30)
    if shutil.which('selinuxenabled') and subprocess.run(['selinuxenabled'], capture_output=True).returncode == 0:
        run(sudo('restorecon', '-R', str(web_root)), timeout=120)
    run(sudo('mv', '-f', str(temporary_index), str(web_root / 'index.html')), timeout=30)


def clean_head(expected=None, branch=None):
    if run(['git', 'status', '--porcelain', '--untracked-files=normal'], capture=True):
        raise DeployError('Checkout changed; refusing to overwrite local files.')
    head = run(['git', 'rev-parse', 'HEAD'], capture=True)
    if expected is not None and head != expected:
        raise DeployError('Checkout HEAD changed during deployment; reconcile manually.')
    if branch is not None and run(['git', 'branch', '--show-current'], capture=True) != branch:
        raise DeployError('Checkout branch changed during deployment; reconcile manually.')
    return head


def paths_overlap(left, right):
    return left == right or left.startswith(right+'/') or right.startswith(left+'/')


def protected_target(target, config_paths=()):
    paths = run(['git', 'ls-tree', '-r', '--name-only', target], capture=True).splitlines()
    prefixes = ('.runtime', 'log', 'backend/.venv', 'backend/.env',
                'frontend/node_modules', 'frontend/dist', '.env')
    for path in paths:
        if (any(path == p or path.startswith(p+'/') for p in prefixes)
                or (path.startswith('config/') and path != 'config/app.config.example')
                or any(paths_overlap(path, config) for config in config_paths)):
            raise DeployError('Target tracks protected deployment configuration/runtime data.')


def target_commit(options, previous):
    if options.skip_pull:
        if options.commit and options.commit.lower() != previous:
            raise DeployError('--skip-pull --commit must exactly match current HEAD.')
        target = previous
    else:
        run(['git', 'fetch', options.remote, options.branch])
        fetched = run(['git', 'rev-parse', 'FETCH_HEAD^{commit}'], capture=True)
        target = options.commit.lower() if options.commit else fetched
        if run(['git', 'rev-parse', target+'^{commit}'], capture=True) != target:
            raise DeployError('Target commit did not resolve exactly.')
        run(['git', 'merge-base', '--is-ancestor', target, fetched], capture=True)
        run(['git', 'merge-base', '--is-ancestor', previous, target], capture=True)
    protected_target(target, getattr(options, 'config_paths', ()))
    return target


def identity(service):
    return tuple(property_value(service, name) for name in ('ActiveState', 'MainPID', 'InvocationID'))


def owns_listener(pid, base_url):
    """Tie HTTP readiness to the new MainPID's listening socket, not another API."""
    import ipaddress
    url = urlsplit(base_url)
    host = '127.0.0.1' if url.hostname == 'localhost' else url.hostname
    wanted = ipaddress.ip_address(host)
    port = url.port or (443 if url.scheme == 'https' else 80)
    proc = PROC / str(pid)
    inodes = set()
    try:
        for fd in (proc / 'fd').iterdir():
            try:
                link = os.readlink(fd)
                if link.startswith('socket:['):
                    inodes.add(link[8:-1])
            except FileNotFoundError:
                continue
        table = proc / 'net' / ('tcp' if wanted.version == 4 else 'tcp6')
        for line in table.read_text().splitlines()[1:]:
            fields = line.split()
            address, raw_port = fields[1].split(':')
            if fields[3] != '0A' or int(raw_port, 16) != port or fields[9] not in inodes:
                continue
            raw = bytes.fromhex(address)
            raw = b''.join(raw[i:i+4][::-1] for i in range(0, len(raw), 4))
            bound = ipaddress.ip_address(raw)
            if bound == wanted or bound.is_unspecified:
                return True
    except (OSError, ValueError, IndexError):
        pass
    return False


def process_identity(pid, cgroup):
    """Read only process metadata, never /proc/*/environ (which can contain secrets)."""
    proc = PROC / str(pid)
    try:
        # comm may contain spaces and ')'; fields after the final ')' start at field 3.
        fields = (proc / 'stat').read_text().rsplit(')', 1)[1].split()
        groups = (proc / 'cgroup').read_text().splitlines()
        if not any(line == '0::'+cgroup or line.startswith('0::'+cgroup+'/') for line in groups):
            return None
        parent, started = int(fields[1]), int(fields[19])
        boot_ticks = int(time.clock_gettime(time.CLOCK_BOOTTIME) * os.sysconf('SC_CLK_TCK'))
        if parent < 0 or started <= 0 or started > boot_ticks:
            return None
        status = (proc / 'status').read_text().splitlines()
        uid_lines = [line.split()[1:] for line in status if line.startswith('Uid:')]
        if len(uid_lines) != 1 or len(uid_lines[0]) != 4:
            return None
        uids = tuple(int(value) for value in uid_lines[0])
        if uids != (os.getuid(),) * 4:
            return None
        # HTTP probes run here, whereas /proc/PID/net/tcp describes PID's namespace.
        # Bind the listener AND every ancestor to this probe's namespace and UID.
        network = (proc / 'ns/net').stat()
        probe_network = (PROC / 'self/ns/net').stat()
        namespace = (network.st_dev, network.st_ino)
        if namespace != (probe_network.st_dev, probe_network.st_ino):
            return None
        return parent, started, namespace, uids
    except (OSError, ValueError, IndexError):
        return None


def listener_identity(main_pid, cgroup, url):
    """Require a live listener descended from MainPID in this systemd unit's cgroup."""
    main = process_identity(main_pid, cgroup)
    if main is None:
        raise DeployError('Cannot verify the systemd main process metadata.')
    for proc in PROC.iterdir():
        if not proc.name.isdigit():
            continue
        pid = proc.name
        chain = {}
        current = pid
        while current not in chain:
            metadata = process_identity(current, cgroup)
            if metadata is None:
                break
            chain[current] = metadata
            if current == main_pid:
                if metadata == main and owns_listener(pid, url) and all(
                        process_identity(p, cgroup) == value for p, value in chain.items()):
                    return pid, chain
                break
            current = str(metadata[0])
    raise DeployError('No stable API listener belongs to the current systemd process tree.')


def ready(service, url, previous=None):
    health_check(url)
    now = identity(service)
    if now[0] != 'active' or not now[1].isdigit() or int(now[1]) <= 0 or not now[2]:
        raise DeployError('API is not an active systemd process.')
    if previous and now[2] == previous[2]:
        raise DeployError('Expected a new invocation after restart.')
    cgroup = property_value(service, 'ControlGroup')
    if not cgroup or not cgroup.startswith('/') or cgroup == '/':
        raise DeployError('Cannot verify the systemd unit cgroup.')
    pid, chain = listener_identity(now[1], cgroup, url)
    health_check(url, attempts=1)
    if (not owns_listener(pid, url)
            or any(process_identity(p, cgroup) != value for p, value in chain.items())
            or identity(service) != now or property_value(service, 'ControlGroup') != cgroup):
        raise DeployError('API process changed during readiness checks.')


def frontend_check(url, expected):
    opener = build_opener(ProxyHandler({}))
    with opener.open(url + '/index.html', timeout=5) as response:
        if response.geturl() != url+'/index.html' or response.read() != expected.read_bytes():
            raise DeployError('Website did not serve the new index.html.')
    for asset in re.findall(r'(?:src|href)=["\'](/assets/[^"\']+)["\']', expected.read_text()):
        local = expected.parent / asset.lstrip('/')
        if not local.is_file() or expected.parent.resolve() not in local.resolve().parents:
            raise DeployError('Build references an invalid frontend asset.')
        with opener.open(url + asset, timeout=5) as response:
            if response.geturl() != url+asset or response.read() != local.read_bytes():
                raise DeployError('Website asset content does not match this release.')


def prepare_release(target, stage, check_env):
    source = stage / 'source'
    run(['git', 'worktree', 'add', '--detach', str(source), target])
    run(['npm', 'ci', '--no-fund', '--no-audit'], cwd=source / 'frontend')
    run(['npm', 'run', 'build'], cwd=source / 'frontend')
    dist = source / 'frontend/dist'
    if not (dist / 'index.html').is_file() or not (dist / 'assets').is_dir():
        raise DeployError('Frontend build output is incomplete.')
    venv = stage / 'venv'  # Permanent final path: generated shebangs remain valid.
    run([sys.executable, '-m', 'venv', str(venv)])
    python = str(venv / 'bin/python')
    run([python, '-m', 'pip', 'install', '--disable-pip-version-check', '-r', str(source / 'backend/requirements.lock.txt')])
    # Keep subprocess output private, while distinguishing the readiness
    # gates in Actions logs instead of reporting three identical python errors.
    for label, args, kwargs in (
        ('dependency compatibility', [python, '-m', 'pip', 'check'], {}),
        ('database read-only connectivity', [python, str(source / 'scripts/check_database.py')], {'env': check_env}),
        ('backend import', [python, '-c', 'import app.main'], {'cwd': source / 'backend', 'env': check_env}),
    ):
        LOG.info('Release preflight start stage=%s', label)
        try:
            run(args, capture=True, **kwargs)
        except Exception:
            LOG.error('Release preflight failed stage=%s', label)
            raise
        LOG.info('Release preflight passed stage=%s', label)
    if run(['git', 'status', '--porcelain', '--untracked-files=normal'], capture=True, cwd=source):
        raise DeployError('Build changed tracked source; refusing to publish.')
    return dist, venv


def write_status(stage, status, **details):
    temporary = stage / 'status.next'
    with temporary.open('w') as stream:
        json.dump({'status': status, **details}, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(stage / 'status.json')
    fd = os.open(stage, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def restore_frontend(web_root, backup):
    run(sudo('rsync', '-rlt', '--checksum', '--chmod=D755,F644', '--exclude=/index.html',
             str(backup)+'/', str(web_root)+'/'), timeout=120)
    if (backup / 'index.html').exists():
        temporary = web_root / '.showallopts-index.restore'
        run(sudo('install', '-m', '0644', str(backup / 'index.html'), str(temporary)), timeout=30)
        run(sudo('mv', '-f', str(temporary), str(web_root / 'index.html')), timeout=30)
    else:
        run(sudo('rm', '-f', str(web_root / 'index.html')), timeout=30)
    if shutil.which('selinuxenabled') and subprocess.run(['selinuxenabled'], capture_output=True).returncode == 0:
        run(sudo('restorecon', '-R', str(web_root)), timeout=120)
    for item in backup.rglob('*'):
        if item.is_file():
            restored = web_root / item.relative_to(backup)
            with item.open('rb') as old, restored.open('rb') as current:
                if hashlib.file_digest(old, 'sha256').digest() != hashlib.file_digest(current, 'sha256').digest():
                    raise DeployError('Restored static content did not match its backup.')
    if not (backup / 'index.html').exists() and (web_root / 'index.html').exists():
        raise DeployError('Initial deployment index was not removed during recovery.')


def process_references(records, owner, *, targeted):
    """Return only a complete snapshot. Never log command lines or file names."""
    processes = {}
    restricted = set()
    protected = set()
    for process in PROC.iterdir():
        if not process.name.isdigit():
            continue
        try:
            if process.stat().st_uid != os.getuid():
                continue
            text = (process / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
            stat_fields = (process / 'stat').read_text().rsplit(')', 1)[1].split()
            if stat_fields[0] == 'Z':  # zombie: no address space or open files
                continue
            if not text.strip():
                raise DeployError('live process arguments unavailable')
            start = stat_fields[19]
            processes[process] = start
            protected.update(stage for stage in records if str(stage) + '/' in text)
            try:
                paths = [process / 'cwd', process / 'exe']
                paths.extend((process / 'fd').iterdir())
                for path in paths:
                    try:
                        target = owner(Path(os.readlink(path)))
                        if target is not None:
                            protected.add(target)
                    except FileNotFoundError:
                        pass
                mappings = (process / 'maps').read_text()
                protected.update(stage for stage in records if str(stage) + '/' in mappings)
            except PermissionError:
                restricted.add(process.name)
        except (FileNotFoundError, ProcessLookupError):
            continue
    if restricted:
        if RESTRICTED_HELPER:
            raise InspectionBlocked('restricted helper does not support lsof')
        if not shutil.which('lsof'):
            raise InspectionBlocked('lsof not installed')
        # Directly inspected processes already have a complete snapshot.
        # Narrow the second attempt to denied PIDs, avoiding unrelated churn.
        selection = ['-p', ','.join(sorted(restricted))] if targeted else []
        output = run(['sudo', '-n', 'lsof', '-nP', '-a', '-u', str(os.getuid()), *selection, '-F', 'pfn'],
                     capture=True, timeout=60, require_clean_stderr=True)
        seen = set()
        named = set()
        pid = None
        for line in output.splitlines():
            if line.startswith('p') and line[1:].isdigit():
                pid = line[1:]
                seen.add(pid)
            elif line == 'fNOFD':
                raise DeployError('lsof could not inspect process files')
            elif line.startswith('n'):
                if any(error in line for error in ('Permission denied', '(readlink:', '(opendir:', '(stat:')):
                    raise DeployError('lsof returned unreadable process files')
                if pid is None or len(line) == 1:
                    raise DeployError('invalid lsof name record')
                named.add(pid)
                target = owner(Path(line[1:]))
                if target is not None:
                    protected.add(target)
        # Missing processes may have exited. A still-live or reused PID not
        # represented in lsof means the snapshot is incomplete: do not delete.
        for process, start in processes.items():
            try:
                now = (process / 'stat').read_text().rsplit(')', 1)[1].split()[19]
                if now != start:
                    raise InspectionBlocked('PID reused during inspection')
                if (not targeted or process.name in restricted) and process.name not in named:
                    raise DeployError('incomplete lsof snapshot')
            except (FileNotFoundError, ProcessLookupError):
                continue
        LOG.info('Release cleanup process inspection source=sudo_lsof targeted=%s processes=%s', targeted, len(seen))
    return protected


def cleanup_releases():
    """Bound deploy artifacts, under deployment_lock; never remove application data.

    Keep the live environment and two actual rollback predecessors. Unknown or
    unfinished releases and their complete dependency chains are protected.
    """
    runtime = ROOT / '.runtime/releases'
    if not runtime.is_dir() or runtime.is_symlink():
        return
    runtime = runtime.resolve()
    records = {}
    protected = set()
    for stage in runtime.iterdir():
        if not stage.is_dir() or stage.is_symlink():
            continue
        try:
            record = json.loads((stage / 'status.json').read_text())
            if not isinstance(record, dict):
                raise ValueError('invalid record')
            records[stage] = record
        except (OSError, ValueError):
            protected.add(stage)
    def owner(path):
        try:
            relative = path.resolve().relative_to(runtime)
            return runtime / relative.parts[0] if relative.parts else None
        except (OSError, ValueError, RuntimeError):
            return None
    current = owner(ROOT / 'backend/.venv')
    if current not in records or records[current].get('status') != 'complete':
        LOG.warning('Release cleanup skipped: live release cannot be verified')
        return
    keep = {current}
    cursor = current
    rollback_count = 0
    while rollback_count < 2:
        predecessor = owner(cursor / 'previous-venv')
        if predecessor is None or predecessor in keep or not predecessor.exists():
            break
        keep.add(predecessor)
        if (predecessor / 'venv/bin/python').is_file():
            rollback_count += 1
        cursor = predecessor
    terminal = {'complete', 'preparation-failed', 'recovered'}
    protected.update(stage for stage, record in records.items()
                     if record.get('status') not in terminal)
    full_chain = set(protected)
    for targeted in (False, True):
        try:
            protected.update(process_references(records, owner, targeted=targeted))
            break
        except (OSError, RuntimeError, ValueError, IndexError, subprocess.TimeoutExpired) as exc:
            # DeployError here contains only fixed inspection diagnostics from
            # this module. Never expose stderr, process arguments or paths.
            reason = str(exc) if isinstance(exc, DeployError) else type(exc).__name__
            if targeted or isinstance(exc, (InspectionBlocked, subprocess.TimeoutExpired)):
                LOG.warning('Release cleanup skipped: process references unavailable reason=%s', reason)
                return
            LOG.warning('Release cleanup retrying process inspection reason=%s', reason)
            time.sleep(0.25)
    # Never recurse into a mounted filesystem inside a historical release.
    try:
        for line in Path('/proc/self/mountinfo').read_text().splitlines():
            mount = Path(re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), line.split()[4]))
            target = owner(mount)
            if target is not None:
                protected.add(target)
                full_chain.add(target)
    except (OSError, IndexError):
        LOG.warning('Release cleanup skipped: mount references unavailable')
        return
    # Preflight every candidate before deleting anything: retained workspaces may
    # still own a rollback dependency, even when their status says complete.
    for stage in records.keys() - keep:
        try:
            allowed = {'source', 'venv', 'previous-venv', 'previous-static', 'status.json', 'status.next'}
            source = stage / 'source'
            if (any(p.name not in allowed for p in stage.iterdir())
                    or any(p.is_symlink() and p.name != 'previous-venv' for p in stage.iterdir())):
                raise DeployError('unknown layout')
            if source.exists():
                if run(['git', 'status', '--porcelain', '--untracked-files=all'], capture=True, cwd=source):
                    raise DeployError('modified source')
                ignored = run(['git', 'ls-files', '--others', '--ignored', '--exclude-standard'], capture=True, cwd=source)
                if any(not (name.startswith(('frontend/node_modules/', 'frontend/dist/', 'log/'))
                            or name in {'frontend/tsconfig.app.tsbuildinfo', 'frontend/tsconfig.node.tsbuildinfo'}
                            or ('__pycache__' in Path(name).parts and name.endswith('.pyc')))
                       for name in ignored.splitlines()):
                    raise DeployError('unknown ignored files')
                if (source/'log').is_symlink() or ((source/'log').exists()
                        and (ROOT/'log/release-archive'/stage.name).exists()):
                    raise DeployError('logs require inspection')
        except (OSError, DeployError, subprocess.TimeoutExpired):
            protected.add(stage)
            full_chain.add(stage)
            LOG.warning('Release cleanup protecting %s: workspace requires inspection', stage.name)
    # A protected failed/unknown release may still need its full recovery chain.
    queue = list((protected - keep) | full_chain)
    visited = set()
    while queue:
        stage = queue.pop()
        if stage in visited:
            continue
        visited.add(stage)
        dependency = owner(stage / 'previous-venv')
        if dependency is not None and dependency.exists():
            protected.add(dependency)
            queue.append(dependency)
    keep.update(protected)
    deleted = 0
    free_before = shutil.disk_usage(runtime).free
    for stage, record in records.items():
        if stage in keep:
            continue
        try:
            # Only recognized deploy layout is eligible. Never discard user files.
            allowed = {'source', 'venv', 'previous-venv', 'previous-static', 'status.json', 'status.next'}
            if any(p.name not in allowed for p in stage.iterdir()):
                LOG.warning('Release cleanup retained %s: unknown files', stage.name)
                continue
            source = stage / 'source'
            if source.is_symlink() or any(p.is_symlink() for p in (stage/'venv', stage/'previous-static')):
                LOG.warning('Release cleanup retained %s: unexpected symlink', stage.name)
                continue
            if source.exists():
                if run(['git', 'status', '--porcelain', '--untracked-files=all'], capture=True, cwd=source):
                    LOG.warning('Release cleanup retained %s: modified source', stage.name)
                    continue
                ignored = run(['git', 'ls-files', '--others', '--ignored', '--exclude-standard'], capture=True, cwd=source)
                prefixes = ('frontend/node_modules/', 'frontend/dist/', 'log/')
                files = {'frontend/tsconfig.app.tsbuildinfo', 'frontend/tsconfig.node.tsbuildinfo'}
                if any(not (name.startswith(prefixes) or name in files
                            or ('__pycache__' in Path(name).parts and name.endswith('.pyc')))
                       for name in ignored.splitlines()):
                    LOG.warning('Release cleanup retained %s: unknown ignored files', stage.name)
                    continue
                # Preserve logs outside releases before unregistering the worktree.
                logs = source / 'log'
                if logs.exists() or logs.is_symlink():
                    if logs.is_symlink():
                        LOG.warning('Release cleanup retained %s: linked logs', stage.name)
                        continue
                    archive = ROOT / 'log/release-archive' / stage.name
                    archive.parent.mkdir(parents=True, exist_ok=True)
                    if archive.exists():
                        LOG.warning('Release cleanup retained %s: log archive exists', stage.name)
                        continue
                    logs.rename(archive)
                run(['git', 'worktree', 'remove', '--force', str(source)])
            shutil.rmtree(stage)
            deleted += 1
            LOG.info('Release cleanup removed=%s', stage.name)
        except (OSError, DeployError, subprocess.TimeoutExpired):
            LOG.warning('Release cleanup retained %s: cleanup failed', stage.name, exc_info=True)
    # Explicitly terminate the bounded rollback chain, not leave dangling links.
    for stage in keep:
        link = stage / 'previous-venv'
        target = owner(link)
        if stage not in protected and link.is_symlink() and target is not None and not target.exists():
            link.unlink()
            LOG.info('Release cleanup rollback boundary=%s', stage.name)
    LOG.info('Release cleanup finish deleted=%s retained=%s rollback_limit=2 disk_free_before=%s disk_free_after=%s',
             deleted, sum(1 for p in runtime.iterdir() if p.is_dir()),
             free_before, shutil.disk_usage(runtime).free)


def safe_cleanup_releases():
    try:
        cleanup_releases()
    except Exception:
        LOG.warning('Release cleanup failed; live deployment unchanged', exc_info=True)


# Keep this standalone: the restricted SSH entry loads only this tested file.
# Compare the live healthy release, never the previous push or latest CI run.
NO_DEPLOY_PREFIXES = ('scripts/', 'collectors/', 'docs/', 'backend/tests/', 'frontend/tests/')


def cumulative_deployment_required(previous, target, was_active, options):
    if not was_active:
        raise DeployError('Deployment baseline unavailable: service is not healthy/active.')
    runtime = ROOT / '.runtime/releases'
    live = ROOT / 'backend/.venv'
    try:
        if not live.is_symlink() or runtime.is_symlink():
            raise ValueError('not a managed release')
        environment = live.resolve(strict=True)
        relative = environment.relative_to(runtime.resolve(strict=True))
        if len(relative.parts) != 2 or relative.parts[1] != 'venv':
            raise ValueError('not a release environment')
        stage = runtime / relative.parts[0]
        record_path = stage / 'status.json'
        if stage.is_symlink() or record_path.is_symlink():
            raise ValueError('unexpected release link')
        record = json.loads(record_path.read_text())
        if not isinstance(record, dict):
            raise ValueError('invalid release record')
        base = record['target']
        if (record.get('status') != 'complete' or not re.fullmatch(r'[0-9a-f]{40}', base)
                or base != previous or record.get('service') != options.service
                or record.get('branch') != options.branch):
            raise ValueError('release metadata does not match active checkout')
        if options.web_url:
            # The current release retains its build artifacts; never infer a
            # healthy frontend from API health or an unrelated HTTP 200 alone.
            expected = stage / 'source/frontend/dist/index.html'
            if not expected.is_file():
                raise ValueError('live frontend build evidence is missing')
            frontend_check(options.web_url, expected)
        if run(['git', 'rev-parse', base+'^{commit}'], capture=True) != base:
            raise ValueError('unresolved baseline')
        run(['git', 'merge-base', '--is-ancestor', base, target], capture=True)
        changed = run(['git', 'diff', '--no-renames', '--name-status', '-z', base, target, '--'],
                      capture=True).rstrip('\0')
        entries = changed.split('\0') if changed else []
        if len(entries) % 2 or any(status not in ('A', 'D', 'M', 'T') for status in entries[::2]):
            raise ValueError('unrecognized diff')
        paths = entries[1::2]
    except (OSError, ValueError, KeyError, TypeError, DeployError) as exc:
        raise DeployError('Deployment baseline cannot be verified; no release attempted.') from exc
    required = any(path and (path == 'scripts/deploy.py' or (path != 'README.md' and not path.startswith(NO_DEPLOY_PREFIXES)))
                   for path in paths)
    LOG.info('Deployment cumulative impact baseline=%s target=%s required=%s', base, target, required)
    return required


def deploy(options):
    web_root, check_env = preflight(options)
    previous = clean_head(branch=options.branch)
    before = identity(options.service)
    if before[0] not in ('active', 'inactive', 'failed'):
        raise DeployError('Service is changing state; wait for it to settle.')
    was_active = before[0] == 'active'
    if was_active:
        ready(options.service, options.api_url)
    runtime = ROOT / '.runtime/releases'
    runtime.mkdir(parents=True, exist_ok=True)
    for record in runtime.glob('*/status.json'):
        if json.loads(record.read_text()).get('status') in ('activating', 'recovery-failed'):
            raise DeployError('Unfinished deployment: inspect {} before another release.'.format(record))
    target = target_commit(options, previous)
    # Existing installed SSH entry already supplies these flags. No privileged
    # entry replacement or new secret is required to adopt cumulative gating.
    if options.non_interactive and options.commit:
        if not cumulative_deployment_required(previous, target, was_active, options):
            if options.web_url:
                health_check(options.web_url)
            ready(options.service, options.api_url)
            safe_cleanup_releases()
            LOG.info('Deployment not required: no cumulative runtime changes; live release unchanged.')
            return
    safe_cleanup_releases()
    stage = Path(tempfile.mkdtemp(prefix=target[:12]+'-', dir=runtime))
    os.chmod(stage, 0o700)
    details = {'previous': previous, 'target': target, 'was_active': was_active,
               'branch': options.branch, 'service': options.service, 'web_root': str(web_root)}
    write_status(stage, 'preparing', **details)
    live, saved = ROOT / 'backend/.venv', stage / 'previous-venv'
    static_touched = activation_started = False
    try:
        LOG.info('Preparing commit %s; running service unchanged.', target)
        dist, venv = prepare_release(target, stage, check_env)
        for directory in (web_root, dist):
            for name in ('.showallopts-index.next', '.showallopts-index.restore'):
                if (directory / name).exists() or (directory / name).is_symlink():
                    raise DeployError('Reserved frontend temporary filename already exists; inspect it manually.')
        if any(p.is_symlink() for p in web_root.rglob('*')):
            raise DeployError('Static root contains symlinks; use an ordinary dedicated site directory.')
        backup = stage / 'previous-static'
        shutil.copytree(web_root, backup)
        if not live.exists():
            raise DeployError('Existing backend/.venv is missing.')
        clean_head(previous, branch=options.branch)
        if identity(options.service) != before:
            raise DeployError('Service changed during preparation; not stopping it.')
        require_combined_runtime(check_env, options.service)
        write_status(stage, 'activating', **details)
        activation_started = True
        run(sudo('systemctl', 'stop', options.service), timeout=60)
        if property_value(options.service, 'ActiveState') not in ('inactive', 'failed'):
            raise DeployError('Cannot confirm API stopped; refusing activation.')
        clean_head(previous, branch=options.branch)
        run(['git', 'merge', '--ff-only', '--no-overwrite-ignore', target])
        clean_head(target, branch=options.branch)
        live.rename(saved)
        live.symlink_to(venv, target_is_directory=True)
        run(sudo('systemctl', 'restart', options.service), timeout=60)
        ready(options.service, options.api_url, previous=before if was_active else None)
        static_touched = True
        publish_frontend(web_root, dist)
        if options.web_url:
            health_check(options.web_url)
            frontend_check(options.web_url, dist / 'index.html')
        ready(options.service, options.api_url, previous=before if was_active else None)
        write_status(stage, 'complete', **details)
        LOG.info('Deployment complete: %s. Recovery files retained: %s', target, stage)
        # Cleanup failure must not roll back an already healthy published release.
        safe_cleanup_releases()
        if not options.web_url:
            LOG.warning('Website proxy/static checks skipped: supply --web-url.')
    except BaseException:
        if not activation_started:
            write_status(stage, 'preparation-failed', **details)
            safe_cleanup_releases()
            raise
        handlers = {sig: signal.signal(sig, signal.SIG_IGN) for sig in INTERRUPT_SIGNALS}
        errors = []
        try:
            try:
                run(sudo('systemctl', 'stop', options.service), timeout=60)
                if property_value(options.service, 'ActiveState') not in ('inactive', 'failed'):
                    raise DeployError('Cannot confirm API stopped for recovery.')
                head = clean_head(branch=options.branch)
                if head not in (previous, target):
                    raise DeployError('Checkout changed; manual recovery required.')
                if head != previous:
                    run(['git', 'switch', '--detach', '--no-overwrite-ignore', previous])
                    clean_head(previous)
                if saved.exists() or saved.is_symlink():
                    if live.is_symlink() and live.resolve() == venv.resolve():
                        live.unlink()
                    elif live.exists() or live.is_symlink():
                        raise DeployError('Environment path changed; refusing to overwrite it.')
                    saved.rename(live)
                if was_active:
                    run(sudo('systemctl', 'restart', options.service), timeout=60)
                    ready(options.service, options.api_url)
            except Exception:
                errors.append('api')
                LOG.error('API recovery failed; retained code/environment backups require manual inspection.')
            if static_touched:
                try:
                    restore_frontend(web_root, backup)
                    if options.web_url and (backup / 'index.html').exists():
                        frontend_check(options.web_url, backup / 'index.html')
                        if was_active:
                            health_check(options.web_url)
                except Exception:
                    errors.append('static')
                    LOG.error('Static recovery failed; previous-static is retained.')
            write_status(stage, 'recovery-failed' if errors else 'recovered', **details)
            if errors:
                raise DeployError('Release failed AND recovery is incomplete. Inspect '+str(stage))
            LOG.error('Release failed; prior code/environment and old static files restored; extra new assets retained. '
                      'Service was %s. Git may be detached at %s; reconcile before redeploying. '
                      'No database/application-data rollback was attempted.', before[0], previous)
        finally:
            for sig, handler in handlers.items():
                signal.signal(sig, handler)
        raise


def interrupted(signum, frame):
    raise DeployError('Interrupted by signal {}; attempting recovery if activation began.'.format(signum))


def main(argv=None):
    global NON_INTERACTIVE, RESTRICTED_HELPER
    options = parse_args(argv)
    NON_INTERACTIVE = options.non_interactive
    RESTRICTED_HELPER = options.restricted_helper
    if not sys.platform.startswith('linux') or os.geteuid() == 0 or sys.version_info < (3, 11):
        print('Run on Linux with Python 3.11+ as the service user, without sudo.', file=sys.stderr)
        return 1
    handlers = {sig: signal.signal(sig, interrupted) for sig in INTERRUPT_SIGNALS}
    try:
        with deployment_lock():
            log_dir = ROOT / 'log'
            log_dir.mkdir(exist_ok=True)
            logging.basicConfig(level=logging.INFO, format='%(asctime)s | %(levelname)s | deploy | %(message)s',
                                handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler(
                                    log_dir / ('deploy-'+dt.date.today().isoformat()+'.log'), encoding='utf-8')])
            deploy(options)
    except (DeployError, OSError, ValueError, subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
        LOG.error('Deployment failed: %s', str(exc) if isinstance(exc, DeployError) else type(exc).__name__)
        return 1
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())


