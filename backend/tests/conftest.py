import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.main import create_app
from app.models.momentum import Base


@pytest.fixture(autouse=True)
def authenticated_domain_tests(request, monkeypatch):
    # Security suites explicitly log in (or stay anonymous). Existing domain suites
    # exercise the same real session middleware after a test administrator logs in.
    if request.node.path.name in {
        'test_commodities.py', 'test_cci_coal.py', 'test_personal_holdings.py', 'test_accounts.py',
        'test_social_browser.py',
    }:
        return
    from account_helpers import domain_session
    enter = TestClient.__enter__
    def authenticated(client):
        result = enter(client)
        domain_session(client)
        return result
    monkeypatch.setattr(TestClient, '__enter__', authenticated)


@pytest.fixture
def engine():
    database = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(database)
    yield database
    database.dispose()


@pytest.fixture
def session(engine):
    with Session(engine) as session:
        yield session


@pytest.fixture(autouse=True)
def scheduled_workers_offline(monkeypatch):
    # API tests drive these collectors explicitly. Starting real schedules at
    # 21:10/23:00 Beijing races their manual requests and can call live providers.
    from app.services.earnings_schedule import EarningsScheduler
    from app.services.red_bond_spread import RedBondSpread
    monkeypatch.setattr(EarningsScheduler, 'start', lambda self: None)
    monkeypatch.setattr(RedBondSpread, 'start', lambda self: None)


@pytest.fixture
def client(engine, tmp_path):
    app = create_app(Settings(_env_file=None, log_dir=tmp_path / 'log'), engine=engine)
    with TestClient(app) as client:
        yield client
    logging.shutdown()


@pytest.fixture(autouse=True)
def direct_database_for_existing_tests(monkeypatch):
    # Existing repository/API tests intentionally verify source queries. Cache tests opt in explicitly.
    monkeypatch.setenv('CACHE_ENABLED', 'false')
    # Index history has a real startup backfill in production. Offline tests must
    # opt in explicitly and install their own provider fixtures before starting it.
    monkeypatch.setenv('GROWTH_DIVIDEND_WORKER_ENABLED', 'false')
    monkeypatch.setenv('MARKET_COLLECTION_WORKER_ENABLED', 'false')


@pytest.fixture(autouse=True)
def valuation_worker_offline(monkeypatch):
    # Production worker is tested explicitly with a stub source; never call HTTP
    # from unrelated app/lifespan suites.
    monkeypatch.setenv('VALUATION_RULER_WORKER_ENABLED', 'false')


@pytest.fixture(autouse=True)
def public_result_database(tmp_path, monkeypatch):
    """Public collectors exercise real persistence without touching configured MySQL."""
    from app.services import public_publication
    database = create_engine('sqlite:///' + str(tmp_path / 'public-source.sqlite'))
    monkeypatch.setattr(public_publication, 'build_engine', lambda *a, **kw: database)
    yield database
    database.dispose()
