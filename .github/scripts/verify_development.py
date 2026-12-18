"""Synthetic verification for an isolated checkout. No deployment or real data."""

import contextlib
import http.server
import os
from pathlib import Path
import re
import secrets
import selectors
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

HOST = "127.0.0.1"
BRANCH = "codex/research-optimization-20261218"


def navigate(url, expected):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(timeout=15000)
        try:
            page = browser.new_page()
            response = page.goto(url, timeout=10000, wait_until="domcontentloaded")
            if (
                not response
                or response.status != 200
                or response.url != url
                or response.body() != expected
            ):
                raise RuntimeError(
                    "Chromium did not receive the local verification page"
                )
        finally:
            browser.close()


def preflight():
    # A browser can launch and render supplied HTML while navigation is forbidden.
    payload = secrets.token_hex(20).encode("ascii")

    class Probe(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/probe":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    try:
        server = http.server.ThreadingHTTPServer((HOST, 0), Probe)
    except OSError as exc:
        raise SystemExit(f"BLOCKED loopback | 无法分配本机回环端口，{exc}") from None
    with server:
        thread = threading.Thread(
            target=server.serve_forever, args=(0.05,), daemon=True
        )
        thread.start()
        try:
            navigate(f"http://{HOST}:{server.server_port}/probe", payload)
        except Exception as exc:
            category = (
                "BLOCKED browser access"
                if "ERR_ACCESS_DENIED" in str(exc)
                else "FAILED browser preflight"
            )
            raise SystemExit(f"{category} | {str(exc)[:320]}") from None
        finally:
            server.shutdown()
            thread.join(timeout=3)
    print("PASS Chromium HTTP navigation on temporary loopback", flush=True)


def reserve(stack):
    try:
        sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
        sock.bind((HOST, 0))
        return sock
    except OSError as exc:
        raise SystemExit(f"无法分配本机回环端口，{exc}。未启动服务，未推送。") from None


def test_ports(web, frontend_port):
    for name, old, new, count in (
        # Synthetic Playwright sessions must never reach a real account backend.
        # Reject unmocked API calls locally, as with an unavailable CI upstream.
        (
            "vite.config.ts",
            "proxy: { '/api': 'http://127.0.0.1:8000' },",
            "proxy: {},",
            2,
        ),
        (
            "vite.config.ts",
            "  plugins: [react()],",
            """  plugins: [react(), {
    name: 'isolated-mock-api',
    configureServer(server) {
      server.middlewares.use('/api', (_req, res) => {
        res.statusCode = 503
        res.setHeader('Content-Type', 'application/json')
        res.end(JSON.stringify({ detail: 'No fixture for this test request' }))
      })
    },
  }],""",
            1,
        ),
        ("vite.config.ts", "port: 5173,", f"port: {frontend_port},", 1),
        (
            "playwright.config.ts",
            "http://127.0.0.1:5173",
            f"http://{HOST}:{frontend_port}",
            2,
        ),
    ):
        path = web / name
        text = path.read_text()
        if text.count(old) != count:
            raise RuntimeError(f"{name} 端口配置不符合预期，停止验证")
        path.write_text(text.replace(old, new))


def build_app(src, work):
    sys.path[:0] = [str(src / "backend"), str(src / "collectors")]
    os.environ["APP_ENV_FILE"] = str(work / "empty.config")
    (work / "empty.config").touch(mode=0o600)
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from app import main
    from app.core.config import Settings
    from app.models.momentum import Base

    # No scheduled collection, messaging or live data in this temporary process.
    for klass in (
        main.EarningsScheduler,
        main.RedBondSpread,
        main.Commodities,
        main.CCICoal,
        main.PersonalHoldings,
        main.MarketCollection,
        main.ETFCollection,
    ):
        klass.start = lambda self: None
    # Accounts and sessions live on disk below log_dir, outside the in-memory
    # engine. Each app needs its own state even within one verification run.
    state_dir = Path(tempfile.mkdtemp(prefix="app-state-", dir=work))
    cfg = Settings(
        _env_file=None,
        log_dir=state_dir,
        auth_allow_http=True,
        social_worker_enabled=False,
        etf_collection_enabled=False,
        market_collection_enabled=False,
        market_collection_worker_enabled=False,
        cache_auto_refresh=False,
        margin_worker_enabled=False,
        growth_dividend_worker_enabled=False,
        valuation_ruler_worker_enabled=False,
        cash_cow_worker_enabled=False,
    )
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    app = main.create_app(cfg, engine)
    password = secrets.token_urlsafe(30)
    app.state.accounts.create("localadmin", password, bootstrap=True)
    dist = src / "frontend/dist"

    @app.get("/research")
    def research():
        return FileResponse(dist / "index.html")

    app.mount("/", StaticFiles(directory=dist, html=True))
    return app, password


def check_pages(password, URL):
    import httpx
    from playwright.sync_api import sync_playwright

    with httpx.Client(base_url=URL, trust_env=False, timeout=10) as client:
        for path, status in [("health", "ok"), ("readiness", "ready")]:
            response = client.get("/api/v1/" + path)
            if response.status_code != 200 or response.json()["status"] != status:
                raise RuntimeError(path)
        if client.get("/api/v1/research/summary").status_code != 401:
            raise RuntimeError("匿名访问校验失败")
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            for width, height in [(1440, 1000), (390, 844)]:
                page = browser.new_page(viewport={"width": width, "height": height})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.set_default_timeout(15000)
                page.goto(URL)
                page.locator("input[autocomplete=username]").fill("localadmin")
                page.locator("input[type=password]").fill(password)
                page.locator(
                    "button[type=submit], .account-screen form button"
                ).first.click()
                with page.expect_response(URL + "/api/v1/research/summary") as summary:
                    page.locator('a[href="/research"]').first.click()
                if summary.value.status != 200:
                    raise RuntimeError("研究总览接口未通过")
                page.get_by_role("heading", name="研究看板", exact=True).wait_for()
                with page.expect_response(URL + "/api/v1/research/alerts") as alerts:
                    page.get_by_role("link", name="指标预警", exact=True).click()
                if alerts.value.status != 200:
                    raise RuntimeError("管理员接口未通过")
                page.locator(".research-tools form").first.wait_for()
                if errors:
                    raise RuntimeError(errors)
                page.close()
                print(f"浏览器登录与研究页通过 {width}x{height}", flush=True)
        finally:
            browser.close()


def smoke(app, password):
    from fastapi.testclient import TestClient

    # Some sandbox kernels do not notify the asyncio selector across threads.
    original = selectors.DefaultSelector.select

    def short_wait(self, timeout=None):
        return original(self, 0.01 if timeout is None else min(0.01, timeout))

    selectors.DefaultSelector.select = short_wait
    try:
        with TestClient(app, base_url="https://site.example") as client:
            for path, status in [("health", "ok"), ("readiness", "ready")]:
                resp = client.get("/api/v1/" + path)
                assert resp.status_code == 200 and resp.json()["status"] == status
            assert client.get("/api/v1/research/summary").status_code == 401
            client.headers.update(
                {"Origin": "https://site.example", "X-App-Client": "browser"}
            )
            login = client.post(
                "/api/auth/login", json={"username": "localadmin", "password": password}
            )
            assert login.status_code == 200
            for endpoint in [
                "summary",
                "alerts",
                "stocks/600001.XSHG",
                "selection?group=5",
                "history?metric=red-bond-spread",
            ]:
                response = client.get("/api/v1/research/" + endpoint)
                assert response.status_code == 200, (endpoint, response.status_code)
            for path in ["/", "/research?tab=compare"]:
                html = client.get(path)
                assert html.status_code == 200
                urls = re.findall(
                    r'(?:src|href)="(/assets/[^"]+\.(?:js|css))"', html.text
                )
                assert len(urls) >= 2
                for asset in urls:
                    result = client.get(asset)
                    assert result.status_code == 200 and len(result.content) > 1000
        print(
            "PASS in-process health, readiness, permissions, synthetic sign-in, 5 research API reads, HTML and assets"
        )
    finally:
        selectors.DefaultSelector.select = original


def browser_checks(src, work, report):
    web = src / "frontend"
    with contextlib.ExitStack() as stack:
        api, ui = (reserve(stack) for _ in range(2))
        test_ports(web, ui.getsockname()[1])
        app, password = build_app(src, work)
        import uvicorn

        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=api.getsockname()[1],
                access_log=False,
                proxy_headers=False,
                lifespan="on",
            )
        )
        worker = threading.Thread(
            target=server.run, kwargs={"sockets": [api]}, daemon=True
        )
        worker.start()
        try:
            deadline = time.monotonic() + 60
            while not server.started:
                if not worker.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Test server startup failed")
                time.sleep(0.1)
            check_pages(password, "http://127.0.0.1:" + str(api.getsockname()[1]))
        finally:
            server.should_exit = True
            worker.join(timeout=30)
            if worker.is_alive():
                raise RuntimeError("Test service did not stop")
        ui.close()
        subprocess.run(
            [
                "npm",
                "run",
                "test:e2e",
                "--",
                "--workers=2",
                "--output",
                report / "playwright",
            ],
            check=True,
            cwd=web,
        )


def snapshot(project, work, rev):
    src = work / "src"
    src.mkdir()
    archive = work / "project.tar"
    subprocess.run(
        [
            "git",
            "-C",
            project,
            "archive",
            "--format=tar",
            "--output",
            archive,
            rev,
            "frontend",
            "backend",
            "collectors",
        ],
        check=True,
    )
    with tarfile.open(archive) as bundle:
        bundle.extractall(src, filter="data")
    return src


def build(project, web, *, unit=False):
    subprocess.run(
        ["cp", "-a", "--reflink=auto", project / "frontend/node_modules", web],
        check=True,
    )
    if unit:
        subprocess.run(["npm", "run", "quality:check"], check=True, cwd=web)
        subprocess.run(["npm", "test", "--", "--maxWorkers=2"], check=True, cwd=web)
    subprocess.run(["npm", "run", "build"], check=True, cwd=web)


def offline_checks(project, src, work, mark, *, pytest_command=None):
    os.environ["APP_ENV_FILE"] = str(work / "empty.config")
    (work / "empty.config").touch(mode=0o600)
    subprocess.run(
        [
            *(pytest_command or [sys.executable, "-B", "-m", "pytest"]),
            "-q",
            "tests/test_research.py",
            "tests/test_holdings_close.py",
            "tests/test_accounts.py::test_private_collection_metadata_follows_role",
        ],
        cwd=src / "backend",
        check=True,
        timeout=300,
    )
    mark("PASS backend regression")
    build(project, src / "frontend", unit=True)
    mark("PASS unit + build")
    smoke(*build_app(src, work))
    mark("PASS in-process")


def ci():
    os.umask(0o077)
    project = Path(__file__).resolve().parents[2]
    required = {
        "GITHUB_ACTIONS": "true",
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_REPOSITORY": "zxbange/showAllOpts",
        "GITHUB_REF": "refs/heads/" + BRANCH,
    }
    rev = os.environ.get("GITHUB_SHA", "")
    if not re.fullmatch("[0-9a-f]{40}", rev) or any(
        os.environ.get(k) != v for k, v in required.items()
    ):
        raise SystemExit("Expected a development branch push in CI")
    if (
        subprocess.check_output(
            ["git", "-C", project, "rev-parse", "HEAD"], text=True
        ).strip()
        != rev
    ):
        raise SystemExit("Unexpected checkout")
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as directory:
        work = Path(directory)
        path, browsers = os.environ["PATH"], os.environ["PLAYWRIGHT_BROWSERS_PATH"]
        os.environ.clear()
        os.environ.update(
            PATH=path,
            HOME=directory,
            TMPDIR=directory,
            LANG="C.UTF-8",
            PLAYWRIGHT_BROWSER="chromium",
            PLAYWRIGHT_BROWSERS_PATH=browsers,
            CI="true",
            E2E_REAL_DATA="0",
            LOG_DIR=str(work / "logs"),
            PYTHONDONTWRITEBYTECODE="1",
        )
        print("Verifying", rev, flush=True)
        preflight()
        src = snapshot(project, work, rev)
        offline_checks(project, src, work, print)
        browser_checks(src, work, work)
        print("PASS development checks", rev, flush=True)


if __name__ == "__main__":
    ci()
