from app.api.routes.collection_outcomes import router as collection_outcomes_router
from app.api.routes.system_configuration import router as system_configuration_router
from app.api.routes.cash_cow import router as cash_cow_router
from app.api.routes.commodities import router as commodities_router
from app.api.routes.sentiment import router as sentiment_router
from app.api.routes.margin_guarantee import router as margin_guarantee_router
from app.api.routes.growth_dividend import router as growth_dividend_router
from app.api.routes.red_bond_spread import router as red_bond_spread_router
from app.api.routes.valuation_ruler import router as valuation_ruler_router
from app.api.routes.social import router as social_router
from app.api.routes.social_browser import router as social_browser_router
from app.api.routes.ownership import router as ownership_router
from fastapi import APIRouter
from app.api.routes.etf_heat import router as etf_heat_router
from app.api.routes.cache import router as cache_router
from app.api.routes.dividend import router as dividend_router
from app.api.routes.personal_holdings import router as personal_holdings_router

from app.api.routes.breadth import router as breadth_router
from app.api.routes.etf import router as etf_router
from app.api.routes.crowding import router as crowding_router
from app.api.routes.market_collection import router as market_collection_router
from app.api.routes.microcap import router as microcap_router
from app.api.routes.momentum import router as momentum_router

from app.api.routes.research import router as research_router

router = APIRouter(prefix='/api/v1')
router.include_router(research_router)
router.include_router(collection_outcomes_router)
router.include_router(system_configuration_router)
router.include_router(commodities_router)
router.include_router(cash_cow_router)
router.include_router(personal_holdings_router)
router.include_router(social_router)
router.include_router(social_browser_router)
router.include_router(ownership_router)
router.include_router(momentum_router)
router.include_router(crowding_router)
router.include_router(sentiment_router)
router.include_router(market_collection_router)
router.include_router(margin_guarantee_router)
router.include_router(growth_dividend_router)
router.include_router(red_bond_spread_router)
router.include_router(valuation_ruler_router)
router.include_router(microcap_router)
router.include_router(etf_router)
router.include_router(breadth_router)
router.include_router(dividend_router)
router.include_router(cache_router)
router.include_router(etf_heat_router)


@router.get('/modules', tags=['模块'])
def modules():
    catalogue = {'modules': [{
        'id': 'industry-momentum', 'name': '行业动量',
        'description': '从行业热力分布到长期动量趋势，捕捉市场的集体方向。',
        'path': '/industry-momentum', 'status': 'available',
    }, {
        'id': 'market-crowding', 'name': '市场情绪',
        'description': '抱团拥挤度、全市场站上 MA20 比例、两融担保比例、创红比、红利股债利差与估值标尺。',
        'path': '/market-crowding', 'status': 'available',
    }, {
        'id': 'market-sentiment', 'name': '市场热度',
        'description': '站上20日均线股票比例，低于20%为冰点，高于80%为过热。',
        'path': '/market-sentiment', 'status': 'available',
    }, {
        'id': 'margin-guarantee', 'name': '两融担保比例',
        'description': '东方财富接口提供的平均维持担保比例及近六年历史趋势。',
        'path': '/margin-guarantee', 'status': 'available',
    }, {
        'id': 'red-bond-spread', 'name': '红利股债利差',
        'description': '中证红利股息率和十年期国债收益率及同日利差历史分位。',
        'path': '/red-bond-spread', 'status': 'available',
    }, {
        'id': 'growth-dividend', 'name': '创红比',
        'description': '创业板指、中证红利、科创50点位及创红比、科创红利比。',
        'path': '/growth-dividend', 'status': 'available',
    }, {
        'id': 'valuation-ruler', 'name': '估值标尺',
        'description': '沪深300、上证50、中证1000的静态及滚动估值与历史分位。',
        'path': '/valuation-ruler', 'status': 'available',
    }, {
        'id': 'microcap-temperature', 'name': '微盘温度计',
        'description': '从估值与交易拥挤度，观察微盘 1000 的温度与等权指数。',
        'path': '/microcap-temperature', 'status': 'available',
    }, {
        'id': 'etf-shares', 'name': 'ETF份额仪表盘',
        'description': '跟踪七类指数 ETF 份额、增减与合计流通市值。',
        'path': '/etf-shares', 'status': 'available',
    }, {
        'id': 'commodities', 'name': '大宗商品',
        'description': 'A00铝报价区间及CCI动力煤三档价格走势。',
        'path': '/commodities', 'status': 'available',
    }, {
        'id': 'microcap-breadth', 'name': '微盘新高新低',
        'description': '观察微盘400的新高新低数量、市场宽度与强度趋势。',
        'path': '/microcap-breadth', 'status': 'available',
    }, {
        'id': 'dividend-selection', 'name': '高股息选股',
        'description': '静态股息率大于3%、PE小于12；非银行前50只、银行前20只。',
        'path': '/dividend-selection', 'status': 'available',
    }, {
        'id': 'cash-cow', 'name': '奶牛股',
        'description': '近3/5/10年持续分红、现金流覆盖、合理支付率与长期股息率。',
        'path': '/cash-cow', 'status': 'available',
    }, {
        'id': 'etf-momentum', 'name': 'ETF动量热度',
        'description': '收盘动量热力排名与基金历史走势。',
        'path': '/etf-momentum', 'status': 'available',
    }, {'id': 'institution-ownership', 'name': '个股机构持仓', 'description': '机构披露持仓、股东户数与社保新进。', 'path': '/institution-ownership', 'status': 'available'}]}


    catalogue['modules'].append({
        'id': 'social-monitor', 'name': '博主动态监控',
        'description': '管理微博、雪球监控用户，通过 Telegram 或飞书接收动态。',
        'path': '/social-monitor', 'status': 'available',
    })
    return catalogue
