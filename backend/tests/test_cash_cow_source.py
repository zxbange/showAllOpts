"""Offline tests; numeric samples captured from live Eastmoney responses."""
import httpx
import pytest
from app.services.cash_cow_source import EastmoneyCashCowSource, CashCowSourceError


def source(payload):
    s = EastmoneyCashCowSource(httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json=payload))))
    s.capital = {code: [dict(END_DATE='2000-01-01', TOTAL_SHARES=100)] for code in ['600900','600519']}
    return s


def report(rows):
    return dict(success=True, result=dict(count=len(rows), pages=1, data=rows))


def test_live_histogram_units_and_missing():
    s = source(report([dict(SECUCODE='600900.SH', SECURITY_CODE='600900',
        REPORT_DATE='2015-12-31', DIVIDEND_IMPLE=7853110000, PARENTNETPROFIT=18234662090.59,
        DIVIDEND_PAY_IMPLE=43.066934615984)]))
    row = s.dividends(2015, codes=['600900'])['600900']
    assert row['cash_dividend'] == 7853110000
    assert row['payout_ratio'] == 43.066934615984
    assert s.dividends(2015, codes=['000001']) == {}
    s = source(report([dict(SECUCODE='600900.SH', SECURITY_CODE='600900',
                           REPORT_DATE='2015-12-31', CURRENCY='CNY', REPORT_TYPE='年报', KCFJCXSYJLR=None, PARENTNETPROFIT=1, NETCASH_OPERATE_PK='-')]))
    assert s.financials(2015)['600900'] == dict(adjusted_profit=None, net_profit=1, operating_cashflow=None)


def test_pagination_complete():
    calls = []
    def handler(request):
        page = int(request.url.params['pageNumber'])
        assert request.url.params['pageSize'] == '500'
        calls.append(page)
        rows = [dict(SECUCODE=f'{i:06}.SH', SECURITY_CODE=f'{i:06}', REPORT_DATE='2024-12-31')
                for i in (range(500) if page == 1 else [500])]
        return httpx.Response(200, json=dict(success=True, result=dict(count=501, pages=2, data=rows)))
    s = EastmoneyCashCowSource(httpx.Client(transport=httpx.MockTransport(handler)))
    assert len(s.dividends(2024)) == 501
    assert calls == [1, 2]
    with pytest.raises(CashCowSourceError):
        source(dict(success=True, result=dict(count=501, pages=2, data=[]))).dividends(2024)


def test_duplicates_and_error_fail_closed():
    row = dict(SECUCODE='600900.SH', SECURITY_CODE='600900')
    with pytest.raises(CashCowSourceError): source(report([row,row])).dividends(2024)
    with pytest.raises(CashCowSourceError): source(dict(success=False)).financials(2024)


def test_universe_beijing():
    s = source(dict(rc=0,data=dict(total=1,diff=[dict(f12='920992',f13=0,f14='中科美菱',f26=20221018)])))
    assert s.universe() == [dict(code='920992',exchange='BJ',name='中科美菱')]
    assert s.secids['920992'] == '0.920992'


def event(year, paid, text, obj='全体股东'):
    return dict(REPORT_TIME=f'{year}-12-31',NOTICE_DATE=paid,INFO_CODE=paid,
        ASSIGN_PROGRESS='实施方案',PAY_CASH_DATE=paid,IMPL_PLAN_PROFILE=text,ASSIGN_OBJECT=obj)


def test_dps_sum_and_ambiguity():
    rows = [event(2024,'2024-12-20','10派238.82元'),event(2024,'2025-06-26','10派276.73元'),
        event(2015,'2016-07-18','10派4元','金沙江资产重组前公司老股东、配套融资的七家战略投资者')]
    dps = source(report(rows)).per_share_dividends('600519',2015,2024)
    assert dps[2024] == pytest.approx(51.555)
    assert dps[2015] is None
    assert 2017 not in dps


def test_daily_prices_reject_partial_year():
    p = dict(rc=0,data=dict(code='600900',dktotal=2,klines=[
        '2024-11-29,27.51,27.32,28.00,26.78,23260908,63898262094.00,4.42,-0.94,-0.26,9.69',
        '2024-12-31,27.39,29.55,29.93,27.30,22321354,64417336857.00,9.63,8.16,2.23,9.30']))
    assert source(p).prices('600900',2024,2024) == {2024:dict(year_average_close=None,price_date='2024-12-31',trading_days=2)}
    p['data']['klines'].append(p['data']['klines'][-1])
    with pytest.raises(CashCowSourceError): source(p).prices('600900',2024,2024)


def test_cancellation():
    class Cancelled(Exception): pass
    def cancel(): raise Cancelled()
    with pytest.raises(Cancelled): EastmoneyCashCowSource(None,check_cancel=cancel).universe()


def test_average_daily_and_current_static():
    from datetime import date, timedelta
    days = [date(2024,1,1) + timedelta(days=i) for i in range(366)]
    bars = [f"{d},1,{10 if i % 2 else 20},20,1,100,100,1,1,1,1" for i,d in enumerate(days)]
    s = source(dict(rc=0,data=dict(code='600900',dktotal=len(bars),klines=bars)))
    s.as_of = '2024-12-31'
    assert s.prices('600900',2024,2024)[2024]['year_average_close'] == 15
    s.events['600900'] = [event(2023,'2024-06-20','10派5元(含税,扣税后4元)')]
    result = s.current_dividend_yield('600900')
    assert result['dividend_annual_per_share'] == .5
    assert result['current_yield'] == 5


def test_future_fiscal_split_invalidates_prior_year_basis():
    r = event(2025,'2025-06-20','10转2派3元')
    s = source(report([event(2024,'2025-01-20','10派5元'),r]))
    assert s.per_share_dividends('600900',2024,2024)[2024] is None


def test_static_missing_payment_date_is_unavailable():
    s = source({})
    s.as_of = '2024-12-31'
    s.events['600900'] = [event(2023, '', '10派5元')]
    s.daily['600900'] = [('2024-12-31', 10)]
    assert s.current_dividend_yield('600900')['current_yield'] is None


def test_no_distribution_phrase_is_not_split():
    from app.services.cash_cow_source import corporate_action
    assert not corporate_action('不分配不转增')
    assert corporate_action('10转2派3元')


def test_independent_capital_change_blocks_raw_basis():
    s = source(report([event(2024,'2025-06-01','10派5元')]))
    s.capital['600900'] = [dict(END_DATE='2000-01-01',TOTAL_SHARES=100),
                           dict(END_DATE='2024-04-01',TOTAL_SHARES=120,CHANGE_REASON='转增股上市')]
    assert s.per_share_dividends('600900',2024,2024)[2024] is None


def test_daily_truncation_count_fails_closed():
    with pytest.raises(CashCowSourceError):
        source(dict(rc=0,data=dict(code='600900',dktotal=5156,klines=[]))).prices('600900',2016,2025)


def test_annual_date_must_match():
    for day in [None, '2023-12-31', 'invalid']:
        s = source(report([dict(SECUCODE='600900.SH',SECURITY_CODE='600900',REPORT_DATE=day)]))
        with pytest.raises(CashCowSourceError): s.dividends(2024)


def test_only_transient_failures_retry(monkeypatch):
    monkeypatch.setattr('app.services.cash_cow_source.time.sleep', lambda _: None)
    for status, attempts in [(503,2),(429,2),(403,1),(401,1)]:
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(status, json={})
        s = EastmoneyCashCowSource(httpx.Client(transport=httpx.MockTransport(handler)))
        with pytest.raises(CashCowSourceError): s.universe()
        # A 5xx exhausts two quote attempts, then two counted-selector attempts.
        # Denial/rate-limit responses must never switch to an alternate service.
        assert len(calls) == (4 if status == 503 else attempts)
        assert sum(r.url.host == '82.push2.eastmoney.com' for r in calls) == attempts
        assert sum(r.url.host == 'datacenter.eastmoney.com' for r in calls) == (2 if status == 503 else 0)


def test_malformed_json_not_retried():
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(200, content=b'not-json')
    s = EastmoneyCashCowSource(httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(CashCowSourceError): s.universe()
    assert len(calls) == 1


def test_verified_provider_empty_response_only(monkeypatch):
    monkeypatch.setattr('app.services.cash_cow_source.time.sleep', lambda _: None)
    assert source(dict(success=False,result=None,code=9201,message='返回数据为空')).dividends(2024) == {}
    for code, message in [(9701,'服务器繁忙'),(9201,'其他错误')]:
        with pytest.raises(CashCowSourceError):
            source(dict(success=False,result=None,code=code,message=message)).dividends(2024)


def test_complete_annual_cache_reused_across_instances(tmp_path):
    calls = []
    payload = report([dict(SECUCODE='600900.SH', SECURITY_CODE='600900',
                           REPORT_DATE='2024-12-31', DIVIDEND_IMPLE=100)])
    def handler(request):
        calls.append(request)
        return httpx.Response(200,json=payload)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    for _ in range(2):
        s = EastmoneyCashCowSource(client,cache_dir=tmp_path,as_of='2026-11-10')
        assert s.dividends(2024)['600900']['cash_dividend'] == 100
    assert len(calls) == 1
    assert not list(tmp_path.glob('.pending-*'))
    EastmoneyCashCowSource(client,cache_dir=tmp_path,as_of='2026-11-11').dividends(2024)
    assert len(calls) == 2


def test_partial_pages_never_cached(tmp_path):
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(200,json=dict(success=True,result=dict(count=501,pages=2,data=[])))
    s = EastmoneyCashCowSource(httpx.Client(transport=httpx.MockTransport(handler)),cache_dir=tmp_path)
    for _ in range(2):
        with pytest.raises(CashCowSourceError): s.dividends(2024)
    assert len(calls) == 2
    assert not list(tmp_path.glob('*.json'))


def test_wrong_year_never_cached(tmp_path):
    payload = report([dict(SECUCODE='600900.SH',SECURITY_CODE='600900',REPORT_DATE='2023-12-31')])
    s = EastmoneyCashCowSource(httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json=payload))),cache_dir=tmp_path)
    with pytest.raises(CashCowSourceError): s.dividends(2024)
    assert not list(tmp_path.glob('*.json'))


def test_rate_limit_cancellable_and_minimum(monkeypatch):
    clock = [1.0]
    sleeps = []
    monkeypatch.setattr('app.services.cash_cow_source.time.monotonic',lambda:clock[0])
    def sleep(seconds):
        sleeps.append(seconds);clock[0] += max(seconds, .000001)
    monkeypatch.setattr('app.services.cash_cow_source.time.sleep',sleep)
    s = source({})
    s._rate_limit();s._rate_limit()
    assert sum(sleeps) == pytest.approx(.2)


def test_current_quote_cache_expires_without_sliding_refresh(tmp_path, monkeypatch):
    s = EastmoneyCashCowSource(None,cache_dir=tmp_path,as_of='2026-11-10')
    clock = [1000.0]
    monkeypatch.setattr('app.services.cash_cow_source.time.time',lambda:clock[0])
    s._save_cache('daily',['600900'],{'data':{}})
    clock[0] += 299
    assert s._cached('daily',['600900']) == {'data':{}}
    clock[0] += 2
    assert s._cached('daily',['600900']) is None


def test_only_unambiguous_ordinary_issuance_preserves_share_unit():
    s = source({})
    for reason, expected in [('增发A股上市', True), ('增发A股上市,转增股上市', False),
                             ('未知变动', False), ('配股上市', False)]:
        s.capital['600900'] = [dict(END_DATE='2000-01-01', TOTAL_SHARES=100),
            dict(END_DATE='2024-06-01',TOTAL_SHARES=120,CHANGE_REASON=reason)]
        assert s._capital_stable('600900','2024-01-01') is expected


def test_universe_resume_does_not_request_network(tmp_path):
    payload = dict(rc=0,data=dict(total=1,diff=[dict(f12='920992',f13=0,f14='中科美菱')]))
    s = EastmoneyCashCowSource(httpx.Client(transport=httpx.MockTransport(
        lambda _:httpx.Response(200,json=payload))),cache_dir=tmp_path)
    expected = s.universe()
    resumed = EastmoneyCashCowSource(None,cache_dir=tmp_path)
    assert resumed.universe() == expected
    assert resumed.secids['920992'] == '0.920992'


def test_medium_universe_batches_use_disjoint_200_code_chunks():
    import re
    chunks = []
    def handler(request):
        codes = re.findall(r'"(\d{6})"',request.url.params['filter'])
        chunks.append(codes)
        return httpx.Response(200,json=report([dict(SECUCODE=code+'.SH',SECURITY_CODE=code,
            REPORT_DATE='2024-12-31',DIVIDEND_IMPLE=10) for code in codes]))
    s = EastmoneyCashCowSource(httpx.Client(transport=httpx.MockTransport(handler)))
    codes = [str(600000+i) for i in range(466)]
    assert len(s.dividends(2024,codes)) == 466
    assert list(map(len,chunks)) == [200,200,66]
    assert [code for chunk in chunks for code in chunk] == codes


def test_ancient_undated_noncash_does_not_poison_static():
    s = source({})
    s.as_of = '2026-11-10'
    s.events['600548'] = [event(2006,'','10送3.2','流通股股东'),
        event(2025,'2026-07-14','10派2.44元','A股股东'),
        event(2007,'','不分配不转增'),event(2008,'','10派0元')]
    s.capital['600548'] = [dict(END_DATE='2000-01-01',TOTAL_SHARES=100)]
    s.daily['600548'] = [('2026-11-10',8.69)]
    result = s.current_dividend_yield('600548')
    assert result['dividend_annual_per_share'] == pytest.approx(.244)
    assert result['current_yield'] == pytest.approx(100*.244/8.69)
    s.capital['600548'] = []
    assert s.current_dividend_yield('600548')['current_yield'] is None


def test_undated_unknown_cash_still_blocks_static():
    for text in ['', '未知方案', '10派2.44元']:
        s = source({})
        s.as_of = '2026-11-10'
        s.events['600900'] = [event(2025,'',text)]
        s.daily['600900'] = [('2026-11-10',10)]
        assert s.current_dividend_yield('600900')['current_yield'] is None


def test_static_history_uses_fiscal_years_and_one_current_price():
    s = source({})
    s.as_of = '2026-11-13'
    s.events['600900'] = [event(2025, '2026-01-01', '10派1.414元'),
        event(2025, '2026-07-01', '10派1.689元'), event(2026, '2026-10-21', '10派1.511元'),
        event(2024, '2025-07-01', '10派3元'), event(2023, '2024-07-01', '10派2元')]
    s.daily['600900'] = [('2026-11-13', 8.85)]
    result = s.current_dividend_yield('600900')
    assert result['dividend_annual_per_share'] == pytest.approx(.3103)
    assert result['current_yield'] == pytest.approx(100 * .3103 / 8.85)
    assert [r['fiscal_year'] for r in result['dividend_yield_history']] == [2025, 2024, 2023]
    assert [r['yield_pct'] for r in result['dividend_yield_history']] == pytest.approx(
        [100 * value / 8.85 for value in [.3103, .3, .2]])
    s.daily['600900'] = [('2026-10-01', 8.85)]
    assert all(r['yield_pct'] is None for r in s.current_dividend_yield('600900')['dividend_yield_history'])


@pytest.mark.parametrize('error', [httpx.ReadError, httpx.ConnectError, httpx.RemoteProtocolError])
def test_disconnected_request_retries_and_identifies_failed_stage(error, monkeypatch):
    monkeypatch.setattr(EastmoneyCashCowSource, '_rate_limit', lambda self: None)
    monkeypatch.setattr('app.services.cash_cow_source.time.sleep', lambda _: None)
    calls = []
    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            raise error('private response data')
        return httpx.Response(200,json=dict(rc=0,data=dict(total=1,diff=[dict(f12='600900',f13=1,f14='长江电力')])))
    s = EastmoneyCashCowSource(httpx.Client(transport=httpx.MockTransport(handler)))
    assert len(s.universe()) == 1 and len(calls) == 2
    def fail(request): raise error('private response data')
    s.client = httpx.Client(transport=httpx.MockTransport(fail))
    with pytest.raises(CashCowSourceError, match='股票列表连接被中断') as exc:
        s.universe()
    assert 'private' not in str(exc.value)

@pytest.mark.parametrize('name,host,path', [
    ('RPT_F10_DIVIDEND_MAIN','datacenter.eastmoney.com','/securities/api/data/v1/get'),
    ('RPT_F10_EH_EQUITY','datacenter.eastmoney.com','/securities/api/data/v1/get'),
    ('RPT_F10_DIVIDEND_HISTOGRAM','datacenter-web.eastmoney.com','/api/data/v1/get')])
def test_verified_report_endpoint_routing(name, host, path):
    calls=[]
    def handle(request):
        calls.append(request)
        return httpx.Response(200,json=dict(success=False,result=None,code=9201,message='返回数据为空'))
    s=EastmoneyCashCowSource(httpx.Client(transport=httpx.MockTransport(handle)))
    assert s._rows_uncached(name,'(SECURITY_CODE="600900")',lambda row:row['SECURITY_CODE'])==[]
    assert calls[0].url.host==host and calls[0].url.path==path
    assert calls[0].url.params['reportName']==name


@pytest.mark.parametrize('currency,report_type', [('USD', '年报'), (None, '年报'), ('CNY', '季报'), ('CNY', None)])
def test_financial_authoritative_currency_and_annual_basis_required(currency, report_type):
    row = dict(SECUCODE='000423.SZ', SECURITY_CODE='000423', REPORT_DATE='2024-12-31',
               CURRENCY=currency, REPORT_TYPE=report_type, PARENTNETPROFIT=100,
               KCFJCXSYJLR=90, NETCASH_OPERATE_PK=120)
    with pytest.raises(CashCowSourceError, match='币种或报表口径'):
        source(report([row])).financials(2024)


def test_financial_report_preserves_cny_units_and_revision_metadata():
    row = dict(SECUCODE='000423.SZ', SECURITY_CODE='000423', REPORT_DATE='2024-12-31',
               CURRENCY='CNY', REPORT_TYPE='年报', PARENTNETPROFIT=1557132327.91,
               KCFJCXSYJLR=1441714437.09, NETCASH_OPERATE_PK=2850716944.11,
               NOTICE_DATE='2025-03-18 00:00:00', UPDATE_DATE='2026-03-20 00:00:00')
    obj = source(report([row]))
    assert obj.financials(2024)['000423'] == dict(net_profit=1557132327.91,
        adjusted_profit=1441714437.09, operating_cashflow=2850716944.11)
    assert obj.financial_metadata[2024]['000423']['UPDATE_DATE'] == row['UPDATE_DATE']


def test_financial_duplicate_revisions_never_arbitrarily_select_one():
    row = dict(SECUCODE='000423.SZ', SECURITY_CODE='000423', REPORT_DATE='2024-12-31',
               CURRENCY='CNY', REPORT_TYPE='年报', PARENTNETPROFIT=1557132327.91,
               KCFJCXSYJLR=1441714437.09, NETCASH_OPERATE_PK=2850716944.11)
    with pytest.raises(CashCowSourceError, match='重复'):
        source(report([row, dict(row, PARENTNETPROFIT=1557000775.65)])).financials(2024)


def test_selector_prelisting_still_validated_but_not_in_current_pool(monkeypatch):
    from app.services import cash_cow_source as module
    monkeypatch.setattr(module,'SELECTOR_PAGE_SIZE',2)
    obj=module.EastmoneyCashCowSource(None,as_of='2026-11-16')
    rows=[dict(SECUCODE=s,SECURITY_CODE=s[:6],SECURITY_NAME_ABBR='Test',LISTING_DATE=listed,MAX_TRADE_DATE='2026-11-16') for s,listed in [('000001.SZ','1991-01-01'),('600900.SH','2003-01-01'),('920000.BJ','2020-01-01'),('920309.BJ','2026-11-17')]]
    pages=[]
    def get(url,params):
        page=params['p'];pages.append(page)
        return dict(success=True,code=0,result=dict(currentpage=page,nextpage=page==1,data=rows[(page-1)*2:page*2]))
    obj._get=get
    assert [s['code'] for s in obj._selector_universe()]==['000001','600900','920000']
    assert pages==[1,2]
    # A future listing never bypasses uniqueness or quote-date stability.
    rows[-1]=dict(rows[-2],LISTING_DATE='2026-11-17')
    with pytest.raises(module.CashCowSourceError):obj._selector_universe()
    rows[-1]=dict(SECUCODE='920309.BJ',SECURITY_CODE='920309',SECURITY_NAME_ABBR='Test',LISTING_DATE='2026-11-17',MAX_TRADE_DATE='2026-11-15')
    with pytest.raises(module.CashCowSourceError):obj._selector_universe()
    # It enters the current pool on its listing day, not the day before.
    rows[-1]['MAX_TRADE_DATE']='2026-11-16'
    obj.as_of='2026-11-17'
    assert len(obj._selector_universe())==4


def test_unverified_capital_logs_safe_specific_reason_without_relaxing_gate(caplog):
    s = source({})
    s.capital['600900'] = [dict(END_DATE='2000-01-01', TOTAL_SHARES=100),
                           dict(END_DATE='2024-06-01', TOTAL_SHARES=120,
                                CHANGE_REASON='untrusted provider text should not be logged')]
    assert not s._capital_stable('600900', '2023-01-01')
    assert 'reason=unrecognized_capital_change' in caplog.text
    assert 'untrusted provider' not in caplog.text


def test_absent_implemented_dividends_have_distinct_diagnostic(caplog):
    s = source({})
    assert s._annual_dividends('600900', 2023, 2024, []) == {}
    assert 'reason=no_implemented_payout' in caplog.text


def test_report_busy_retries_only_same_page_and_preserves_failure(monkeypatch):
    from app.services.cash_cow_source import CashCowReportBusy
    from app.services.collection_errors import safe_error
    monkeypatch.setattr('app.services.cash_cow_source.time.sleep', lambda _: None)
    busy = dict(success=False, result=None, code=9701, message='服务器繁忙')
    payload = report([dict(SECUCODE='600900.SH', SECURITY_CODE='600900',
                           REPORT_DATE='2025-12-31', CURRENCY='CNY', REPORT_TYPE='年报',
                           PARENTNETPROFIT=10, NETCASH_OPERATE_PK=20, KCFJCXSYJLR=9)])
    calls = []
    def handler(request):
        calls.append(request.url.params['pageNumber'])
        return httpx.Response(200, json=busy if len(calls) < 3 else payload)
    s = EastmoneyCashCowSource(httpx.Client(transport=httpx.MockTransport(handler)))
    assert s.financials(2025)['600900']['net_profit'] == 10
    assert calls == ['1', '1', '1']
    calls.clear()
    def always_busy(request):
        calls.append(request.url.params['pageNumber'])
        return httpx.Response(200, json=busy)
    s = EastmoneyCashCowSource(httpx.Client(transport=httpx.MockTransport(always_busy)))
    with pytest.raises(CashCowReportBusy) as exc:
        s.financials(2025)
    assert calls == ['1', '1', '1']
    assert '9701' in safe_error(exc.value, code='cash_cow_report_busy')['message']


@pytest.mark.parametrize('fault', [None, 'short', 'duplicate', 'count_change', 'wrong_pages'])
def test_financial_report_uses_50_rows_and_validates_every_page(fault, tmp_path, monkeypatch):
    monkeypatch.setattr('app.services.cash_cow_source.time.sleep', lambda _: None)
    calls = []
    rows = [dict(SECUCODE=f'{i:06}.SH', SECURITY_CODE=f'{i:06}',
                 REPORT_DATE='2025-12-31', CURRENCY='CNY', REPORT_TYPE='年报',
                 PARENTNETPROFIT=10, NETCASH_OPERATE_PK=20, KCFJCXSYJLR=9)
            for i in range(103)]

    def handler(request):
        assert request.url.params['pageSize'] == '50'
        page = int(request.url.params['pageNumber'])
        calls.append(page)
        batch = rows[(page - 1) * 50:page * 50]
        count, pages = 103, 3
        if page == 2:
            if fault == 'short':
                batch = batch[:-1]
            elif fault == 'duplicate':
                batch = [rows[0], *batch[1:]]
            elif fault == 'count_change':
                count = 104
            elif fault == 'wrong_pages':
                pages = 2
        return httpx.Response(200, json=dict(success=True,
            result=dict(count=count, pages=pages, data=batch)))

    s = EastmoneyCashCowSource(httpx.Client(transport=httpx.MockTransport(handler)),
                               cache_dir=tmp_path)
    if fault:
        with pytest.raises(CashCowSourceError):
            s.financials(2025)
        assert calls == ([1, 2, 1, 2] if fault == 'count_change' else [1, 2])
        assert not list(tmp_path.glob('*.json'))
    else:
        assert len(s.financials(2025)) == 103
        assert calls == [1, 2, 3]
        assert len(list(tmp_path.glob('*.json'))) == 1


def test_overnight_selector_requires_exact_target_quote_date(monkeypatch):
    from app.services import cash_cow_source as module
    monkeypatch.setattr(module, 'SELECTOR_PAGE_SIZE', 3)
    obj = module.EastmoneyCashCowSource(None, as_of='2026-11-23')
    obj.require_exact_quote_date = True
    rows = [dict(SECUCODE=s, SECURITY_CODE=s[:6], SECURITY_NAME_ABBR='Test',
                 LISTING_DATE='2020-01-01', MAX_TRADE_DATE='2026-11-23')
            for s in ('000001.SZ', '600900.SH', '920001.BJ')]
    obj._get = lambda *_: dict(success=True, code=0,
        result=dict(currentpage=1, nextpage=False, data=rows))
    assert len(obj._selector_universe()) == 3
    for stamp in ('2026-11-20', '2026-11-24'):
        rows[0]['MAX_TRADE_DATE'] = stamp
        with pytest.raises(CashCowSourceError, match='日期不一致'):
            obj._selector_universe()


def test_report_count_change_restarts_without_mixing_records(tmp_path, monkeypatch, caplog):
    from app.services.cash_cow_source import CashCowReportChanged
    from app.services.collection_errors import safe_error
    monkeypatch.setattr('app.services.cash_cow_source.time.sleep', lambda _: None)
    calls = []

    def handler(request):
        page = int(request.url.params['pageNumber'])
        calls.append(page)
        # First snapshot has 51 records, but the second page reports 52.
        # Restart gets an entirely different, stable 52-record snapshot.
        count = 51 if len(calls) == 1 else 52
        offset = 0 if len(calls) <= 2 else 100
        rows = [dict(SECUCODE=f'{i+offset:06}.SH', SECURITY_CODE=f'{i+offset:06}',
                     REPORT_DATE='2025-12-31', CURRENCY='CNY', REPORT_TYPE='年报',
                     PARENTNETPROFIT=10, NETCASH_OPERATE_PK=20, KCFJCXSYJLR=9)
                for i in range((page-1)*50, min(page*50, count))]
        return httpx.Response(200, json=dict(success=True,
            result=dict(count=count, pages=2, data=rows)))

    s = EastmoneyCashCowSource(httpx.Client(transport=httpx.MockTransport(handler)),
                               cache_dir=tmp_path)
    result = s.financials(2025)
    assert calls == [1, 2, 1, 2]
    assert set(result) == {f'{i:06}' for i in range(100, 152)}
    assert 'expected_count=51 actual_count=52' in caplog.text
    assert len(list(tmp_path.glob('*.json'))) == 1
    assert '分页总数变化' in safe_error(CashCowReportChanged('private'),
                                       code='cash_cow_report_changed')['message']
