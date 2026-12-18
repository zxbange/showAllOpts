"""Authenticated, on-demand research views of local results only."""

from contextlib import closing
from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.api.routes.accounts import require_admin
from app.core.cache import CacheUnavailable
from app.core.database import database_identity
from app.models.breadth import DEFAULT_SERIES as BREADTH_SERIES
from app.models.breadth import MicrocapBreadth
from app.models.crowding import MarketCrowding
from app.models.etf_heat import Heat
from app.models.microcap import DEFAULT_SERIES as MICRO_SERIES
from app.models.microcap import MicrocapTemperature
from app.models.momentum import IndustryMomentum
from app.models.sentiment import MarketSentiment
from app.repositories.etf_heat import ETFHeatRepository
from app.services.cash_cow import RULE_VERSION as CASH_RULE
from app.services.collection_notifications import _database
from app.services.dividend_public_source import RULE_VERSION as DIVIDEND_RULE
from app.services.holdings_calendar import CALENDARS, first_uncovered_day, trading_day
from app.services.momentum import china_today
from app.services.research_alerts import NAMES, research_readings, rules, save_rule
from app.services.research_history import compare_selection, coverage, rotation, stock_selection
from app.services.system_configuration import database_config

router = APIRouter(prefix='/research', tags=['研究总览'])
Admin = Annotated[dict, Depends(require_admin)]


@router.get('/selection')
def selection(
    request: Request,
    group: Literal['value', 'bank', '3', '5', '10'],
    day: date | None = None,
):
    state = request.app.state
    target = database_identity(database_config(state.accounts.settings))
    cash = group.isdigit()
    service = state.cash_cow[int(group)] if cash else state.dividend_collection
    with service.db() as db:
        db.execute('BEGIN')
        return compare_selection(
            db,
            target,
            group,
            CASH_RULE if cash else DIVIDEND_RULE,
            day.isoformat() if day else None,
        )


@router.get('/stocks/{code}')
def stock_overview(
    request: Request, code: Annotated[str, Path(pattern=r'^[0-9]{6}(\.(XSHG|XSHE|XBSE))?$')]
):
    state = request.app.state
    target = database_identity(database_config(state.accounts.settings))
    rows = []
    for section in ('value', 'bank', '3', '5', '10'):
        cash = section.isdigit()
        service = state.cash_cow[int(section)] if cash else state.dividend_collection
        with service.db() as db:
            db.execute('BEGIN')
            rows.append(
                stock_selection(db, target, section, CASH_RULE if cash else DIVIDEND_RULE, code)
            )
    return rows


@router.get('/rotation')
def momentum_rotation(
    request: Request, module: Literal['industry-momentum', 'etf-momentum'], compact: bool = False
):
    cache = request.app.state.cache
    if not cache.settings.cache_enabled:
        raise HTTPException(409, '请先启用本地快照。')
    with cache.session(module) as session:
        if module == 'industry-momentum':
            model = IndustryMomentum
            fields = (model.trade_date, model.industry_code, model.industry_name, model.momentum)
            scope = (model.industry_type == 'sw_l2', model.trade_date <= china_today())
        else:
            head = ETFHeatRepository(session).head()
            if not head:
                return rotation([])
            model = Heat
            fields = (model.trade_date, model.code, model.name, model.score)
            scope = (
                model.code.in_([row['code'] for row in head.members]),
                model.trade_date <= head.as_of_date,
            )
        days = (
            select(model.trade_date)
            .where(*scope)
            .distinct()
            .order_by(model.trade_date.desc())
            .limit(6 if compact else 21)
        )
        return rotation(
            session.execute(select(*fields).where(*scope, model.trade_date.in_(days))),
            compact=compact,
        )


@router.get('/calendar')
def calendar(user: Admin):
    today = china_today()
    missing = first_uncovered_day(today, horizon_days=367)
    remaining = (missing - today).days if missing else None
    return {
        'today': today,
        'open': trading_day(today),
        'years': sorted(CALENDARS),
        'unknown_from': missing,
        'remaining': remaining,
        'warning': next(
            (n for n in (0, 7, 15, 30, 45) if remaining is not None and remaining <= n), None
        ),
    }


@router.get('/audit')
def audit(request: Request, user: Admin, full: bool = False):
    cache = request.app.state.cache
    today = china_today()
    if not cache.settings.cache_enabled:
        raise HTTPException(409, '请先启用本地快照。')
    queries = {
        'industry-momentum': (IndustryMomentum, IndustryMomentum.industry_type == 'sw_l2'),
        'etf-momentum': (Heat, Heat.score.is_not(None)),
        'microcap-breadth': (MicrocapBreadth, MicrocapBreadth.series_id == BREADTH_SERIES),
        'microcap-temperature': (
            MicrocapTemperature,
            MicrocapTemperature.series_id == MICRO_SERIES,
        ),
        'market-sentiment': (MarketSentiment, True),
        'market-crowding': (MarketCrowding, MarketCrowding.top_pct == 0.05),
    }
    report = {}
    for key, (model, criteria) in queries.items():
        try:
            with cache.session(key) as session:
                stmt = (
                    select(model.trade_date).distinct().where(criteria, model.trade_date <= today)
                )
                if not full:
                    stmt = stmt.where(model.trade_date >= today - timedelta(days=89))
                days = session.scalars(stmt).all()
                report[key] = dict(
                    coverage(days), count=len(days), published=session.info.get('cache_updated_at')
                )
        except (CacheUnavailable, SQLAlchemyError):
            report[key] = None
    return report


@router.get('/summary')
def summary(request: Request):
    return research_readings(request, [key for key in NAMES if key != 'calendar'], 12)


@router.get('/history')
def metric_history(request: Request, metric: str):
    if metric not in NAMES or metric == 'calendar':
        raise HTTPException(422, '不支持该研究指标')
    data = research_readings(request, [metric], 120).get(metric, {})
    if data.get('unavailable'):
        raise HTTPException(503, '指标历史暂时无法读取')
    return data.get('history', [])


class AlertRule(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    low: float | None = None
    high: float | None = None
    telegram: bool = False
    feishu: bool = False
    recovery: bool = True
    cooldown: int = Field(default=24, ge=0, le=720)
    revision: str | None = Field(default=None, max_length=32)


@router.get('/alerts')
def alerts(request: Request, user: Admin):
    with closing(_database(request.app.state.accounts.settings)) as db:
        return rules(db)


@router.put('/alerts/{metric}')
def configure(metric: str, body: AlertRule, request: Request, user: Admin):
    if metric not in NAMES:
        raise HTTPException(422, '未知指标')
    if body.low is not None and body.high is not None and body.low >= body.high:
        raise HTTPException(422, '下限须小于上限')
    if (
        metric != 'calendar'
        and (body.telegram or body.feishu)
        and body.low is None
        and body.high is None
    ):
        raise HTTPException(422, '请设置至少一个阈值')
    with closing(_database(request.app.state.accounts.settings)) as db:
        if not save_rule(db, metric, body.model_dump()):
            raise HTTPException(409, '设置已变更，请重新读取后保存。')
        return rules(db)[metric]


@router.get('/overlap')
def overlap(request: Request, user: Admin):
    from app.models.ownership import OwnershipStock
    from app.services.holdings_valuation import quote_symbol

    state = request.app.state
    monitor = state.personal_holdings
    _, _, ref = monitor._system_configuration()
    with monitor.db() as db:
        snapshot = monitor.state(db)
    if not ref or snapshot['source'] != ref:
        raise HTTPException(409, '请先读取当前数据源的持仓。')
    stocks = {row['code']: row['name'] for row in snapshot['rows']}
    industries = {}
    published = None
    if state.cache.settings.cache_enabled:
        try:
            with state.cache.session('institution-ownership') as session:
                stmt = select(OwnershipStock.code, OwnershipStock.industry)
                industries = {quote_symbol(code): name for code, name in session.execute(stmt)}
                published = session.info.get('cache_updated_at')
        except (CacheUnavailable, SQLAlchemyError):
            pass
    dates = {}
    selected = {}
    for group in ('value', 'bank', '3', '5', '10'):
        report = selection(request, group)
        dates[group] = report['day']
        for row in report['items']:
            code = row['code']
            if row.get('exchange') and '.' not in code:
                code += '.' + row['exchange']
            symbol = quote_symbol(code)
            if symbol:
                selected.setdefault(symbol, []).append(group)
    items = []
    for code, name in stocks.items():
        symbol = quote_symbol(code)
        items.append(
            dict(
                code=code,
                name=name,
                industry=industries.get(symbol) if symbol else None,
                matched=selected.get(symbol, []) if symbol else None,
            )
        )
    return dict(items=items, dates=dates, published=published, version=snapshot['version'])
