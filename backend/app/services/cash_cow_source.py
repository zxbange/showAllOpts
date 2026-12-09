"""Read-only Eastmoney adapter. Amounts CNY; percentages in percentage points.

Free public website endpoints are not contractual APIs. Missing or inconsistent
responses fail closed. No credential, local-file or paid-service dependency.
"""
from datetime import date
from contextlib import nullcontext
import json
import math
import re
import time
import logging

from app.core.diagnostics import diagnostic_details

LOG = logging.getLogger(__name__)

import httpx
import hashlib
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

DATACENTER = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
UNIVERSE = 'https://82.push2.eastmoney.com/api/qt/clist/get'
SELECTOR = 'https://datacenter.eastmoney.com/stock/selection/api/data/get'
SELECTOR_PAGE_SIZE = 5000
PRICES = 'https://push2his.eastmoney.com/api/qt/stock/kline/get'
MAX_BYTES = 12 * 1024 * 1024
MAX_REDIRECTS = 3
# Only known public API origins, never arbitrary eastmoney.com subdomains.
# The quote service redirects some server networks to its delayed-data host.
REDIRECT_HOSTS = {
    '82.push2.eastmoney.com': {'82.push2.eastmoney.com', '82.push2delay.eastmoney.com'},
    'push2his.eastmoney.com': {'push2his.eastmoney.com', 'push2hisdelay.eastmoney.com'},
    'datacenter-web.eastmoney.com': {'datacenter-web.eastmoney.com'},
    'datacenter.eastmoney.com': {'datacenter.eastmoney.com'},
}
REDIRECT_STATUSES = {301, 302, 303, 307, 308}


class CashCowSourceError(RuntimeError):
    pass


class CashCowReportBusy(CashCowSourceError):
    """The provider explicitly returned business code 9701."""


class CashCowReportChanged(CashCowSourceError):
    """Provider count changed during pagination; discard the incomplete report."""


def cash_rate(text):
    # Only a cash distribution, optionally followed by a tax description.
    match = re.fullmatch(r'\s*10派([0-9]+(?:\.[0-9]+)?)元(?:[（(]含税[^()（）]*[)）])?\s*', text)
    return float(match.group(1)) / 10 if match else None


def corporate_action(text):
    if text in ('不分配不转增', '不分配', '不转增'):
        return False
    return bool(re.search(r'送[0-9]|转[0-9]|配股|拆股|合股', text))


def number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


class EastmoneyCashCowSource:
    def __init__(self, client, check_cancel=lambda: None, progress=None, as_of=None, cache_dir=None):
        self.client = client
        self.check_cancel = check_cancel
        self.progress = progress
        self.as_of = str(as_of or date.today())[:10]
        self.secids = {}
        self.events = {}
        self.daily = {}
        self.capital = {}
        self.financial_metadata = {}
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        self.last_request = 0.0
        self.require_exact_quote_date = False

    def _cache_path(self, kind, parameters):
        if self.cache_dir is None:
            return None
        key = json.dumps([2, self.as_of, kind, parameters], sort_keys=True, ensure_ascii=True)
        return self.cache_dir / (hashlib.sha256(key.encode()).hexdigest() + '.json')

    def _cached(self, kind, parameters):
        self.check_cancel()
        path = self._cache_path(kind, parameters)
        if path is None:
            return None
        try:
            if path.stat().st_size > MAX_BYTES:
                return None
            with path.open('rb') as handle:
                raw = handle.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                return None
            wrapper = json.loads(raw)
            if wrapper.get('as_of') != self.as_of or wrapper.get('complete') is not True:
                return None
            if kind in ('daily', 'tushare_raw_v1') or (kind == 'rows' and parameters[0] == 'RPT_F10_DIVIDEND_MAIN'):
                saved = number(wrapper.get('saved_at'))
                if saved is None or not 0 <= time.time() - saved <= 300:
                    return None
            return wrapper.get('data')
        except (OSError, ValueError, TypeError, AttributeError):
            return None

    def _save_cache(self, kind, parameters, data):
        self.check_cancel()
        path = self._cache_path(kind, parameters)
        if path is None:
            return
        encoded = json.dumps(dict(as_of=self.as_of, complete=True, saved_at=time.time(), data=data),
                             ensure_ascii=False, allow_nan=False).encode()
        if len(encoded) > MAX_BYTES:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.pending-', delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            self.check_cancel()
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _rate_limit(self):
        remaining = .2 - (time.monotonic() - self.last_request)
        while remaining > 0:
            self.check_cancel()
            time.sleep(min(.05, remaining))
            remaining = .2 - (time.monotonic() - self.last_request)
        self.check_cancel()
        self.last_request = time.monotonic()

    def _get(self, url, params):
        # At most two total attempts; never retry auth denials or bad JSON.
        for attempt in range(2):
            try:
                return self._get_once(url, params)
            except CashCowSourceError as exc:
                cause = exc.__cause__
                retryable = isinstance(cause, (httpx.TimeoutException, httpx.NetworkError,
                                               httpx.RemoteProtocolError)) or (
                    isinstance(cause, httpx.HTTPStatusError)
                    and (cause.response.status_code == 429 or cause.response.status_code >= 500))
                if attempt or not retryable:
                    raise
                LOG.warning('Cash cow source retry source=eastmoney attempt=%s/2 delay_seconds=0.5 %s',
                            attempt + 1, diagnostic_details(exc))
                for _ in range(5):
                    self.check_cancel()
                    time.sleep(.1)
        raise CashCowSourceError('数据源重试失败')

    def _get_once(self, url, params):
        started = time.monotonic()
        current = httpx.URL(url)
        status = None
        received = 0
        stage = 'connect_or_headers'
        try:
            original = httpx.URL(url, params=params)
            current, visited = original, {str(original)}
            for redirects in range(MAX_REDIRECTS + 1):
                # Bound/cancel every hop and override an injected client's own
                # automatic redirect setting before any destination is visited.
                self._rate_limit()
                status, received, stage = None, 0, 'connect_or_headers'
                streaming = hasattr(self.client, 'stream')
                context = (self.client.stream('GET', current, timeout=25, follow_redirects=False)
                           if streaming else nullcontext(self.client.get(
                               current, timeout=25, follow_redirects=False)))
                with context as response:
                    status = response.status_code
                    stage = 'response_status'
                    if response.status_code in REDIRECT_STATUSES:
                        if redirects >= MAX_REDIRECTS:
                            raise CashCowSourceError('东方财富数据源重定向次数过多，已停止采集')
                        current = self._redirect_target(original, current, response.headers.get('location'))
                        if str(current) in visited:
                            raise CashCowSourceError('东方财富数据源重定向循环，已停止采集')
                        visited.add(str(current))
                        # Close without downloading the redirect response body.
                        continue
                    response.raise_for_status()
                    # Streaming bounds decompressed bytes as well as JSON size,
                    # including the final response after a permitted redirect.
                    stage = 'response_body'
                    chunks, size = [], 0
                    for chunk in response.iter_bytes() if streaming else [response.content]:
                        self.check_cancel()
                        size += len(chunk)
                        received = size
                        if size > MAX_BYTES:
                            raise CashCowSourceError('数据源响应过大，已停止采集')
                        chunks.append(chunk)
                    stage = 'decode_json'
                    data = json.loads(b''.join(chunks))
                    break
        except CashCowSourceError:
            raise
        except Exception as exc:
            # Cancellation raised by caller must not be turned into a retry/error.
            self.check_cancel()
            label = ('股票列表' if url in (UNIVERSE, SELECTOR) else '历史行情' if url == PRICES else '分红与财报')
            reason = ('请求超时' if isinstance(exc, httpx.TimeoutException) else
                      '连接被中断' if isinstance(exc, (httpx.NetworkError, httpx.RemoteProtocolError)) else
                      'HTTP {}'.format(exc.response.status_code) if isinstance(exc, httpx.HTTPStatusError) else
                      '返回内容不是有效JSON' if isinstance(exc, (ValueError, UnicodeError)) else '读取异常')
            # Log only fixed API coordinates and paging counters. Never log
            # raw URLs, query filters, headers, credentials or response bodies.
            page = params.get('pn', params.get('p', params.get('pageNumber', '-')))
            LOG.warning('Cash cow source failed endpoint=%s host=%s path=%s stage=%s '
                        'page=%s http_status=%s received_bytes=%s elapsed_seconds=%.3f details=%s',
                        label, current.host, current.path, stage, page, status or '-', received,
                        time.monotonic() - started, diagnostic_details(exc))
            raise CashCowSourceError('东方财富{}{}，请稍后重试。'.format(label, reason)) from exc
        if not isinstance(data, dict):
            raise CashCowSourceError('数据源响应格式异常')
        return data

    @staticmethod
    def _redirect_target(original, current, location):
        if not location:
            raise CashCowSourceError('东方财富数据源重定向地址缺失')
        try:
            target = current.join(location)
            allowed = REDIRECT_HOSTS.get(original.host, set())
            # Same API path and complete query: a redirect must not silently
            # remove the market scope, report year, page number or price basis.
            valid = (target.scheme == 'https' and target.host in allowed
                     and target.port in (None, 443)
                     and urlsplit(location).username is None
                     and urlsplit(str(target)).username is None
                     and not target.fragment
                     and target.raw_path.split(b'?')[0] == original.raw_path.split(b'?')[0]
                     and sorted(target.params.multi_items()) == sorted(original.params.multi_items()))
        except (ValueError, httpx.InvalidURL):
            valid = False
        if not valid:
            raise CashCowSourceError('东方财富数据源重定向地址不受信任或请求参数改变，已停止采集')
        return target

    def _rows(self, report, filter_text, key, sort='SECURITY_CODE', columns='ALL'):
        parameters = [report, filter_text, sort, columns]
        cached = self._cached('rows', parameters)
        if isinstance(cached, list) and all(isinstance(r, dict) for r in cached):
            keys = [key(r) for r in cached]
            expected = re.search(r"REPORT_DATE='(\d{4}-12-31)'", filter_text)
            if (all(keys) and len(set(keys)) == len(keys) and
                    (not expected or all(str(r.get('REPORT_DATE') or '')[:10] == expected.group(1) for r in cached))):
                return cached
        expected = re.search(r"REPORT_DATE='(\d{4}-12-31)'", filter_text)
        for attempt in range(1, 3):
            self.check_cancel()
            try:
                rows = self._rows_uncached(report, filter_text, key, sort, columns)
                break
            except CashCowReportChanged:
                if attempt == 2:
                    raise
                LOG.warning('Cash cow report restarting report=%s year=%s attempt=2/2',
                            report, expected.group(1) if expected else '-')
                for _ in range(20):
                    self.check_cancel()
                    time.sleep(.1)
        if expected and any(str(r.get('REPORT_DATE') or '')[:10] != expected.group(1) for r in rows):
            raise CashCowSourceError('年度报表日期缺失或与请求年份不符')
        self._save_cache('rows', parameters, rows)
        return rows

    def _rows_uncached(self, report, filter_text, key, sort='SECURITY_CODE', columns='ALL'):
        rows, seen, total, pages = [], set(), None, None
        page = 1
        # Production probe: the annual financial report returned 9701 at
        # page sizes 500 and 100, but returned data at 50. Other reports retain
        # their existing page size. Keep one size throughout a complete query.
        page_size = 50 if report == 'RPT_F10_FINANCE_MAINFINADATA' else 500
        while True:
            endpoint = ('https://datacenter.eastmoney.com/securities/api/data/v1/get'
                        if report in ('RPT_F10_DIVIDEND_MAIN', 'RPT_F10_EH_EQUITY') else DATACENTER)
            params = dict(reportName=report, columns=columns,
                filter=filter_text, pageNumber=page, pageSize=page_size,
                sortColumns=sort, sortTypes='1', source='WEB', client='WEB')
            for attempt in range(1, 4):
                self.check_cancel()
                data = self._get(endpoint, params)
                if not (data.get('success') is False and data.get('code') == 9701
                        and data.get('message') == '服务器繁忙' and data.get('result') is None):
                    break
                LOG.warning('Cash cow report busy report=%s page=%s provider_code=9701 attempt=%s/3',
                            report, page, attempt)
                if attempt == 3:
                    raise CashCowReportBusy('东方财富财报服务繁忙（9701），三次尝试未成功。')
                for _ in range(10 * (2 ** attempt)):
                    self.check_cancel()
                    time.sleep(.1)
            result = data.get('result')
            # Live-verified no-record response, only valid before any pages.
            if (page == 1 and data.get('success') is False and result is None
                    and data.get('code') == 9201 and data.get('message') == '返回数据为空'):
                return []
            if data.get('success') is not True or not isinstance(result, dict):
                raise CashCowSourceError('数据源报表不可用或未返回完整结果')
            count, page_count, batch = result.get('count'), result.get('pages'), result.get('data')
            if (type(count) is not int or type(page_count) is not int or count < 0
                    or not 0 <= page_count <= 1000 or not isinstance(batch, list)):
                raise CashCowSourceError('数据源分页元数据异常')
            expected_pages = (count + page_size - 1) // page_size
            if page_count != expected_pages and not (count == 0 and page_count == 1):
                raise CashCowSourceError('数据源分页总数不一致')
            if total is None:
                total, pages = count, page_count
            if (total, pages) != (count, page_count):
                LOG.warning('Cash cow report count changed report=%s page=%s expected_count=%s '
                            'actual_count=%s expected_pages=%s actual_pages=%s',
                            report, page, total, count, pages, page_count)
                raise CashCowReportChanged('采集期间数据总数变化，未发布不完整报表。')
            if len(batch) != min(page_size, max(0, count - (page - 1) * page_size)):
                raise CashCowSourceError('数据源分页不完整')
            for row in batch:
                if not isinstance(row, dict):
                    raise CashCowSourceError('数据源记录格式异常')
                identity = key(row)
                if not identity or identity in seen:
                    raise CashCowSourceError('数据源存在重复或缺少标识的记录')
                seen.add(identity)
                rows.append(row)
            if page >= max(1, pages):
                break
            page += 1
            if self.progress:
                self.progress(f'正在读取数据源第 {page}/{pages} 页')
        if len(rows) != total:
            raise CashCowSourceError('数据源记录数量校验失败')
        return rows

    def universe(self):
        cached = self._cached('universe', [])
        if isinstance(cached, list) and cached and all(isinstance(r, dict) and
                re.fullmatch(r'\d{6}', str(r.get('code', ''))) and r.get('exchange') in ('SH', 'SZ', 'BJ')
                and isinstance(r.get('name'), str) for r in cached):
            if len({r['code'] for r in cached}) == len(cached):
                self.secids.update({r['code']: f"{1 if r['exchange'] == 'SH' else 0}.{r['code']}" for r in cached})
                return cached
        try:
            stocks = self._universe_uncached()
        except CashCowSourceError as exc:
            cause = exc.__cause__
            # Alternate current-list service, not a fallback after access denial,
            # malformed JSON, pagination errors, or cancellation.
            if not (isinstance(cause, (httpx.TimeoutException, httpx.NetworkError,
                                      httpx.RemoteProtocolError)) or
                    isinstance(cause, httpx.HTTPStatusError) and cause.response.status_code >= 500):
                raise
            LOG.warning('Cash cow universe fallback source=eastmoney_selector reason=%s',
                        type(cause).__name__)
            stocks = self._selector_universe()
        self._save_cache('universe', [], stocks)
        return stocks

    def _universe_uncached(self):
        stocks, seen, total = [], set(), None
        page = 1
        while True:
            payload = self._get(UNIVERSE, dict(pn=page, pz=100, po=1, np=1,
                fltt=2, invt=2, fid='f12',
                fs='m:0 t:6,m:0 t:80,m:1 t:2,m:1 t:23,m:0 t:81 s:2048',
                fields='f12,f13,f14,f26'))
            data = payload.get('data')
            if payload.get('rc') != 0 or not isinstance(data, dict):
                raise CashCowSourceError('沪深京股票列表不可用')
            count, batch = data.get('total'), data.get('diff')
            if type(count) is not int or not 1 <= count <= 20000 or not isinstance(batch, list):
                raise CashCowSourceError('股票列表分页格式异常')
            if total is None:
                total = count
            if total != count or len(batch) != min(100, total - (page - 1) * 100):
                raise CashCowSourceError('股票列表分页不完整或采集期间发生变化')
            for row in batch:
                code, market, name = row.get('f12'), row.get('f13'), row.get('f14')
                if (not isinstance(code, str) or not re.fullmatch(r'\d{6}', code)
                        or market not in (0, 1) or not isinstance(name, str) or code in seen):
                    raise CashCowSourceError('股票列表含重复或无效记录')
                seen.add(code)
                self.secids[code] = f'{market}.{code}'
                exchange = 'SH' if market == 1 else ('BJ' if code.startswith(('4', '8', '92')) else 'SZ')
                stocks.append(dict(code=code, name=name, exchange=exchange))
            if len(stocks) == total:
                return stocks
            page += 1
            if self.progress:
                self.progress(f'正在读取沪深京股票列表第 {page} 页')

    def _selector_universe(self):
        # This service exposes nextpage/currentpage, NOT a total count. Validate
        # its entire pagination contract; do not claim an independent census.
        stocks, seen, markets = [], set(), set()
        quote_date, previous = None, None
        today = date.fromisoformat(self.as_of)
        for page in range(1, 6):
            self.check_cancel()
            payload = self._get(SELECTOR, dict(type='RPTA_APP_STOCKSELECT',
                sty='SECUCODE,SECURITY_CODE,SECURITY_NAME_ABBR,LISTING_DATE',
                p=page, ps=SELECTOR_PAGE_SIZE, sr=1, st='SECURITY_CODE',
                source='SELECT_SECURITIES', client='APP'))
            result = payload.get('result')
            if (payload.get('success') is not True or payload.get('code') != 0
                    or not isinstance(result, dict) or type(result.get('currentpage')) is not int
                    or result['currentpage'] != page or type(result.get('nextpage')) is not bool):
                raise CashCowSourceError('备用股票列表分页信息异常')
            batch, more = result.get('data'), result['nextpage']
            if (not isinstance(batch, list) or not 1 <= len(batch) <= SELECTOR_PAGE_SIZE
                    or more and len(batch) != SELECTOR_PAGE_SIZE):
                raise CashCowSourceError('备用股票列表分页不完整')
            for row in batch:
                if not isinstance(row, dict):
                    raise CashCowSourceError('备用股票列表记录异常')
                code, identity, name = row.get('SECURITY_CODE'), row.get('SECUCODE'), row.get('SECURITY_NAME_ABBR')
                match = re.fullmatch(r'([0-9]{6})\.(SH|SZ|BJ)', str(identity))
                if (not match or code != match[1] or code in seen
                        or previous is not None and code <= previous
                        or not isinstance(name, str) or not name.strip()):
                    raise CashCowSourceError('备用股票列表含重复或无效证券')
                exchange = match[2]
                prefixes = {'SH': ('60', '68'), 'SZ': ('00', '30'), 'BJ': ('4', '8', '92')}
                if not code.startswith(prefixes[exchange]):
                    raise CashCowSourceError('备用股票列表包含非A股证券')
                try:
                    listed = date.fromisoformat(row['LISTING_DATE'])
                    stamp = date.fromisoformat(row['MAX_TRADE_DATE'])
                except (KeyError, TypeError, ValueError):
                    raise CashCowSourceError('备用股票列表日期缺失或无效') from None
                # Deliberately conservative during long holidays: do not use a
                # week-old response as proof of a current list. These dates are
                # quote freshness, not a historical membership guarantee.
                if (self.require_exact_quote_date and stamp != today
                        or not 0 <= (today - stamp).days <= 7
                        or quote_date is not None and stamp != quote_date):
                    raise CashCowSourceError('备用股票列表已过期或日期不一致')
                quote_date, previous = stamp, code
                seen.add(code)
                if listed > today:
                    LOG.info('Cash cow universe prelisting excluded symbol=%s listed=%s as_of=%s', identity, listed, today)
                    continue
                markets.add(exchange)
                stocks.append(dict(code=code, name=name.strip(), exchange=exchange, list_date=listed.isoformat()))
            LOG.info('Cash cow universe page source=eastmoney_selector page=%s rows=%s '
                     'collected=%s has_more=%s quote_date=%s', page, len(batch), len(stocks), more, quote_date)
            if not more:
                if markets != {'SH', 'SZ', 'BJ'}:
                    raise CashCowSourceError('备用股票列表缺少沪深京市场')
                # Replace, not merge with any partially fetched primary pages.
                self.secids = {r['code']: f"{1 if r['exchange'] == 'SH' else 0}.{r['code']}" for r in stocks}
                return stocks
        raise CashCowSourceError('备用股票列表超过分页上限')

    def _annual(self, report, year, codes):
        # Annual batches use report-specific bounded pages and contain delisted and
        # non-A-share issuers. Caller intersects the current quote universe.
        if codes is not None and 200 < len(codes) <= 2000:
            unique_codes = list(dict.fromkeys(codes))
            rows = []
            for offset in range(0, len(unique_codes), 200):
                self.check_cancel()
                rows.extend(self._annual(report, year, unique_codes[offset:offset + 200]))
            return rows
        filter_text = f"(REPORT_DATE='{int(year)}-12-31')"
        if report == 'RPT_F10_FINANCE_MAINFINADATA':
            filter_text += '(CURRENCY="CNY")(REPORT_TYPE="年报")'
        if codes is not None and not codes:
            return []
        if codes is not None and len(codes) <= 200:
            if any(not re.fullmatch(r'\d{6}', code) for code in codes):
                raise CashCowSourceError('证券代码格式无效')
            filter_text += '(SECURITY_CODE in (' + ','.join('\"' + code + '\"' for code in codes) + '))'
        columns = ('SECUCODE,SECURITY_CODE,REPORT_DATE,DIVIDEND_IMPLE,PARENTNETPROFIT,DIVIDEND_PAY_IMPLE'
                   if report == 'RPT_F10_DIVIDEND_HISTOGRAM' else
                   'SECUCODE,SECURITY_CODE,REPORT_DATE,KCFJCXSYJLR,PARENTNETPROFIT,NETCASH_OPERATE_PK,NOTICE_DATE,UPDATE_DATE,CURRENCY,REPORT_TYPE')
        rows = self._rows(report, filter_text,
                          lambda r: r.get('SECUCODE'), columns=columns)
        if any(str(r.get('REPORT_DATE') or '')[:10] != f'{int(year)}-12-31' for r in rows):
            raise CashCowSourceError('年度报表日期缺失或与请求年份不符')
        allowed = set(codes) if codes is not None else None
        selected = [r for r in rows if str(r.get('SECUCODE', '')).endswith(('.SH', '.SZ', '.BJ'))
                    and (allowed is None or r.get('SECURITY_CODE') in allowed)]
        if len({r.get('SECURITY_CODE') for r in selected}) != len(selected):
            raise CashCowSourceError('年度报表证券代码存在歧义')
        return selected

    def dividends(self, year, codes=None):
        return {r['SECURITY_CODE']: dict(cash_dividend=number(r.get('DIVIDEND_IMPLE')),
                net_profit=number(r.get('PARENTNETPROFIT')),
                payout_ratio=number(r.get('DIVIDEND_PAY_IMPLE')))
                for r in self._annual('RPT_F10_DIVIDEND_HISTOGRAM', year, codes)}

    def financials(self, year, codes=None):
        rows = self._annual('RPT_F10_FINANCE_MAINFINADATA', year, codes)
        if any(r.get('CURRENCY') != 'CNY' or r.get('REPORT_TYPE') != '年报' for r in rows):
            raise CashCowSourceError('年度财报币种或报表口径不一致，保留原结果。')
        self.financial_metadata[year] = {r['SECURITY_CODE']: {key: r.get(key)
            for key in ('NOTICE_DATE', 'UPDATE_DATE')} for r in rows}
        return {r['SECURITY_CODE']: dict(adjusted_profit=number(r.get('KCFJCXSYJLR')),
                net_profit=number(r.get('PARENTNETPROFIT')),
                operating_cashflow=number(r.get('NETCASH_OPERATE_PK')))
                for r in rows}

    def _capital_stable(self, code, start_date):
        if code not in self.capital:
            exchange = 'SH' if code.startswith('6') else ('BJ' if code.startswith(('4', '8', '92')) else 'SZ')
            self.capital[code] = self._rows('RPT_F10_EH_EQUITY', f'(SECUCODE="{code}.{exchange}")',
                lambda r: r.get('END_DATE'), sort='END_DATE',
                columns='SECUCODE,SECURITY_CODE,END_DATE,TOTAL_SHARES,CHANGE_REASON')
        def unavailable(reason):
            LOG.warning('Cash cow share basis unavailable code=%s start=%s reason=%s',
                        code, start_date, reason)
            return False
        baseline = None
        for row in self.capital[code]:
            day = str(row.get('END_DATE') or '')[:10]
            shares = number(row.get('TOTAL_SHARES'))
            if not day or shares is None or shares <= 0:
                return unavailable('invalid_capital_row')
            if day <= start_date:
                baseline = shares
            elif day <= self.as_of:
                if baseline is None:
                    return unavailable('missing_capital_baseline')
                reason = str(row.get('CHANGE_REASON') or '')
                # Verified ordinary issuance does not multiply an existing
                # holder's units. Mixed or unfamiliar reasons remain uncertain.
                unchanged_unit = reason in {
                    '增发A股上市', '增发上市', '超额配售', '回购注销',
                    '股份回购注销', '股权激励股份回购注销',
                }
                if shares != baseline and not unchanged_unit:
                    return unavailable('unrecognized_capital_change')
                # Share-count neutral reorganizations can still change a holder's basis.
                if re.search(r'拆|合股|缩股|配股|送股|转增', str(row.get('CHANGE_REASON') or '')):
                    return unavailable('share_unit_action_requires_normalization')
                baseline = shares
        return True if baseline is not None else unavailable('missing_capital_baseline')

    def _dividend_events(self, code):
        if code not in self.events:
            self.events[code] = self._rows('RPT_F10_DIVIDEND_MAIN', f'(SECURITY_CODE="{code}")',
                lambda r: (r.get('REPORT_TIME'), r.get('NOTICE_DATE'), r.get('INFO_CODE'),
                           r.get('ASSIGN_PROGRESS'), r.get('ASSIGN_OBJECT')),
                sort='NOTICE_DATE')
        return self.events[code]

    def per_share_dividends_by_period(self, code, end_year, periods):
        # Raw events and capital history are fetched once. Share-basis validity
        # depends on each window's start, so a historical split must not poison
        # an otherwise valid shorter period.
        rows = self._dividend_events(code)
        return {period: self._annual_dividends(code, end_year - period + 1, end_year, rows)
                for period in periods}

    def per_share_dividends(self, code, start_year, end_year):
        return self._annual_dividends(code, start_year, end_year, self._dividend_events(code))

    def _annual_dividends(self, code, start_year, end_year, rows):
        annual, invalid, events = {}, set(), set()
        reasons = set()
        # Unnormalised corporate actions change the share basis across fiscal
        # and payment dates. Never compare their raw DPS with raw daily prices.
        ambiguous_action = any(corporate_action(str(r.get('IMPL_PLAN_PROFILE') or ''))
            and str(r.get('EX_DIVIDEND_DATE') or r.get('PAY_CASH_DATE') or '')[:4].isdigit()
            and start_year <= int(str(r.get('EX_DIVIDEND_DATE') or r.get('PAY_CASH_DATE'))[:4]) <= int(self.as_of[:4])
            and r.get('ASSIGN_PROGRESS') == '实施方案' for r in rows)
        for row in rows:
            fiscal = str(row.get('REPORT_TIME') or '')[:10]
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', fiscal):
                continue
            year = int(fiscal[:4])
            if not start_year <= year <= end_year or row.get('ASSIGN_PROGRESS') != '实施方案':
                continue
            paid = str(row.get('PAY_CASH_DATE') or row.get('EX_DIVIDEND_DATE') or '')[:10]
            if not paid or paid > self.as_of:
                invalid.add(year)
                reasons.add('missing_or_future_payment_date')
                continue
            text = str(row.get('IMPL_PLAN_PROFILE') or '')
            obj = row.get('ASSIGN_OBJECT')
            event = (fiscal, paid)
            # Multiple conflicting revisions/shareholder classes on one payout
            # date are not additive. Bonus/splits need share-basis adjustment.
            if event in events or obj not in ('全体股东', '全体A股股东', 'A股股东') or corporate_action(text):
                invalid.add(year)
                reasons.add('duplicate_payout_or_unverified_class_or_share_action')
            events.add(event)
            rate = cash_rate(text)
            if rate is None:
                invalid.add(year)
                reasons.add('unrecognized_cash_plan')
                continue
            annual[year] = annual.get(year, 0.0) + rate
        for year in invalid:
            annual[year] = None
        if reasons:
            LOG.warning('Cash cow annual dividends unavailable code=%s years=%s reasons=%s',
                        code, ','.join(map(str, sorted(invalid))), ','.join(sorted(reasons)))
        if ambiguous_action:
            LOG.warning('Cash cow share basis unavailable code=%s start=%s reason=implemented_share_action_requires_normalization',
                        code, f'{start_year}-01-01')
            return {year: None for year in range(start_year, end_year + 1)}
        if not self._capital_stable(code, f'{start_year}-01-01'):
            return {year: None for year in range(start_year, end_year + 1)}
        if not annual:
            LOG.warning('Cash cow annual dividends unavailable code=%s start_year=%s end_year=%s reason=no_implemented_payout',
                        code, start_year, end_year)
        return annual

    def prices(self, code, start_year, end_year):
        secid = self.secids.get(code, f'{1 if code.startswith("6") else 0}.{code}')
        payload = self._cached('daily', [code])
        from_cache = isinstance(payload, dict)
        if not from_cache:
            payload = self._get(PRICES, dict(secid=secid, klt=101, fqt=0,
            beg='0', end=self.as_of.replace('-', ''), lmt=10000,
            fields1='f1,f2,f3,f4,f5,f6',
            fields2='f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61'))
        result = payload.get('data')
        if payload.get('rc') != 0 or not isinstance(result, dict) or result.get('code') != code:
            raise CashCowSourceError('股票历史价格不可用')
        bars = result.get('klines')
        if (not isinstance(bars, list) or len(bars) >= 10000
                or type(result.get('dktotal')) is not int or len(bars) != result['dktotal']):
            raise CashCowSourceError('股票历史价格格式异常或可能被截断')
        annual, previous, daily = {}, '', []
        for bar in bars:
            fields = bar.split(',') if isinstance(bar, str) else []
            if len(fields) != 11 or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', fields[0]) or fields[0] <= previous:
                raise CashCowSourceError('股票历史价格存在重复或无效日期')
            day, close = fields[0], number(fields[2])
            previous = day
            year = int(day[:4])
            if day > self.as_of:
                raise CashCowSourceError('股票历史价格超出请求范围')
            daily.append((day, close))
            if start_year <= year <= end_year:
                annual.setdefault(year, []).append((day, close))
        if not from_cache:
            self._save_cache('daily', [code], payload)
        self.daily[code] = daily
        output = {}
        for year, observations in annual.items():
            # A short first/last year cannot stand in for a complete fiscal year.
            # A suspended year with no January/December observation is withheld.
            valid = (observations[0][0].startswith(f'{year}-01-')
                     and observations[-1][0].startswith(f'{year}-12-')
                     and all(v is not None and v > 0 for _, v in observations))
            output[year] = dict(year_average_close=(sum(v for _, v in observations) / len(observations)) if valid else None,
                                price_date=observations[-1][0], trading_days=len(observations))
        return output

    def current_dividend_yield(self, code):
        end_year = int(self.as_of[:4]) - 1
        annual = self.per_share_dividends(code, end_year - 2, end_year)
        if code not in self.daily:
            self.prices(code, end_year - 2, end_year)
        daily = self.daily[code]
        day, close = daily[-1] if daily else (None, None)
        # A long-suspended quote is not described as a current quote.
        fresh = day and (date.fromisoformat(self.as_of) - date.fromisoformat(day)).days <= 10
        history = [dict(fiscal_year=year, yield_pct=100 * annual[year] / close
                        if annual.get(year) is not None and fresh and close and close > 0 else None)
                   for year in range(end_year, end_year - 3, -1)]
        return dict(current_yield=history[0]['yield_pct'], dividend_yield_history=history,
                    latest_price=close, latest_price_date=day,
                    dividend_annual_per_share=annual.get(end_year), dividend_fiscal_year=end_year)
