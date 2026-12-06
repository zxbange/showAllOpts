"""Official CSI dividend valuation and ChinaBond 10-year government yield."""

import logging
import time
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser

import httpx
import xlrd

CSI_URL = (
    'https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/'
    'autofile/indicator/000922indicator.xls'
)
BOND_URL = 'https://yield.chinabond.com.cn/cbweb-pbc-web/pbc/historyQuery'
MAX_BYTES = 4 * 1024 * 1024
LOG = logging.getLogger(__name__)


class SpreadSourceError(ValueError):
    pass


def _number(value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise SpreadSourceError('收益率格式异常') from None
    if not number.is_finite() or not Decimal('0') <= number <= Decimal('100'):
        raise SpreadSourceError('收益率超出有效范围')
    return number


def parse_csi(content):
    if not content or len(content) > MAX_BYTES:
        raise SpreadSourceError('中证估值文件大小异常')
    try:
        workbook = xlrd.open_workbook(file_contents=content)
        sheet = workbook.sheet_by_index(0)
        fields = sheet.row_values(0)
        day_col = fields.index('日期Date')
        code_col = fields.index('指数代码Index Code')
        yield_col = fields.index('股息率2（计算用股本）D/P2')
        result = {}
        for i in range(1, sheet.nrows):
            row = sheet.row_values(i)
            if not any(row):
                continue
            if str(row[code_col]).removesuffix('.0').zfill(6) != '000922':
                raise SpreadSourceError('中证指数代码不匹配')
            day = datetime.strptime(str(row[day_col]).removesuffix('.0'), '%Y%m%d').date()
            if day in result:
                raise SpreadSourceError('中证估值日期重复')
            result[day] = _number(row[yield_col])
    except SpreadSourceError:
        raise
    except Exception:
        raise SpreadSourceError('中证估值文件格式异常') from None
    if not result:
        raise SpreadSourceError('中证估值文件未返回数据')
    return result


class _TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == 'tr':
            self.row = []
        elif tag in ('td', 'th') and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self.cell is not None and self.row is not None:
            self.row.append(''.join(self.cell).strip())
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            self.rows.append(self.row)
            self.row = None
            self.cell = None


def parse_bond(html, start: date, end: date):
    parser = _TableParser()
    parser.feed(html)
    result = {}
    yield_col = None
    for row in parser.rows:
        if row[:2] == ['曲线名称', '日期'] and '10年' in row:
            yield_col = row.index('10年')
        elif row and row[0] == '中债国债收益率曲线':
            if yield_col is None or len(row) <= yield_col:
                raise SpreadSourceError('中债国债收益率表结构异常')
            try:
                day = date.fromisoformat(row[1])
            except ValueError:
                raise SpreadSourceError('中债日期格式异常') from None
            if not start <= day <= end or day in result:
                raise SpreadSourceError('中债日期超出范围或重复')
            result[day] = _number(row[yield_col])
    return result


def _request(client, url, source, **kwargs):
    for attempt in range(1, 4):
        started = time.monotonic()
        try:
            response = client.get(url, **kwargs)
            response.raise_for_status()
            LOG.info(
                'Red bond source=%s attempt=%s status=%s seconds=%.3f',
                source,
                attempt,
                response.status_code,
                time.monotonic() - started,
            )
            return response
        except (
            httpx.TimeoutException,
            httpx.NetworkError,
            httpx.RemoteProtocolError,
            httpx.HTTPStatusError,
        ) as exc:
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            retry = attempt < 3 and (status is None or 500 <= status <= 599)
            LOG.warning(
                'Red bond source=%s attempt=%s type=%s status=%s retry=%s seconds=%.3f',
                source,
                attempt,
                type(exc).__name__,
                status,
                retry,
                time.monotonic() - started,
            )
            if not retry:
                raise
            time.sleep(2**attempt)


def fetch_csi(client):
    response = _request(client, CSI_URL, 'CSI')
    return parse_csi(response.content)


def fetch_bond(client, start, end):
    response = _request(
        client,
        BOND_URL,
        'ChinaBond',
        params={
            'startDate': str(start),
            'endDate': str(end),
            'gjqx': '0',
            'locale': 'cn_ZH',
            'qxId': 'ycqx',
        },
    )
    if len(response.content) > MAX_BYTES:
        raise SpreadSourceError('中债历史数据过大')
    return parse_bond(response.text, start, end)
