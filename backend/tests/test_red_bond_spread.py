from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from app.services import red_bond_spread as service
from app.services.red_bond_metrics import percentile, summarize
from app.services.red_bond_source import parse_bond


def test_bond_requires_exact_curve_and_ten_year_column():
    html = """
      <table><tr><td>曲线名称</td><td>日期</td><td>7年</td><td>10年</td></tr>
      <tr><td>中债商业银行普通债收益率曲线(AAA)</td><td>2026-12-04</td>
      <td>2.0</td><td>3.0</td></tr>
      <tr><td>中债国债收益率曲线</td><td>2026-12-04</td>
      <td>1.38</td><td>1.5580</td></tr></table>
    """
    day = date(2026, 12, 4)
    assert parse_bond(html, day, day) == {day: Decimal('1.5580')}


def test_percentile_uses_spreads_and_does_not_invent_long_history():
    assert percentile([Decimal('1'), Decimal('2'), Decimal('2')], Decimal('2')) == 200 / 3
    result = summarize(
        [
            {'trade_date': '2026-12-03', 'dividend_yield': 4.31, 'bond_yield': 1.56},
            {'trade_date': '2026-12-04', 'dividend_yield': 4.33, 'bond_yield': 1.558},
        ]
    )
    assert result['spread'] == 2.772
    assert result['sample_percentile'] == 75
    assert result['percentile_5y'] is None
    assert result['percentile_10y'] is None


def test_target_date_weekend_manual_and_failed_publication(tmp_path, monkeypatch):
    from contextlib import nullcontext

    friday = date(2026, 12, 4)
    monday = date(2026, 12, 7)
    data = {friday: Decimal('4.33')}
    yields = {friday: Decimal('1.5580')}
    messages = []
    monkeypatch.setattr(service, 'task_config', lambda *_: {'enabled': True, 'times': ['21:10']})
    monkeypatch.setattr(service, 'fetch_csi', lambda _: data)
    monkeypatch.setattr(service, 'fetch_bond', lambda *_: yields)
    monkeypatch.setattr(service, 'emit_collection_result', lambda *_, **kw: messages.append(kw))
    monitor = service.RedBondSpread(
        SimpleNamespace(log_path=tmp_path), client_factory=lambda: nullcontext(None)
    )
    weekend = datetime(2026, 12, 6, 13, 20, tzinfo=timezone.utc)
    assert monitor.tick(weekend) is False
    assert monitor.refresh(background=False, moment=weekend)
    old = monitor.history()['latest']
    assert old['trade_date'] == str(friday)
    assert old['spread'] == 2.772
    data[monday] = Decimal('4.4')
    after_cutoff = datetime(2026, 12, 7, 13, 20, tzinfo=timezone.utc)
    assert monitor.refresh(background=False, moment=after_cutoff)
    assert monitor.history()['latest'] == old
    assert messages[-1]['outcome'] == 'failed'


def test_csi_selects_calculated_share_basis_not_total_share_basis(monkeypatch):
    from app.services import red_bond_source

    rows = [
        ['日期Date', '指数代码Index Code', '股息率1（总股本）D/P1', '股息率2（计算用股本）D/P2'],
        [20261204.0, 922.0, 4.42, 4.33],
    ]
    sheet = SimpleNamespace(nrows=len(rows), row_values=lambda index: rows[index])
    monkeypatch.setattr(
        red_bond_source.xlrd,
        'open_workbook',
        lambda **_: SimpleNamespace(sheet_by_index=lambda _: sheet),
    )
    assert red_bond_source.parse_csi(b'fake') == {date(2026, 12, 4): Decimal('4.33')}


def test_scheduled_retry_only_on_open_day_missing_target(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from datetime import timedelta

    monday = date(2026, 12, 7)
    equity = {}
    monkeypatch.setattr(service, 'task_config', lambda *_: {'enabled': True, 'times': ['21:10']})
    monkeypatch.setattr(service, 'fetch_csi', lambda _: equity)
    monkeypatch.setattr(service, 'fetch_bond', lambda *_: {monday: Decimal('1.55')})
    monkeypatch.setattr(service, 'emit_collection_result', lambda *_, **kw: None)
    monitor = service.RedBondSpread(
        SimpleNamespace(log_path=tmp_path), client_factory=lambda: nullcontext(None)
    )
    slot = datetime(2026, 12, 7, 13, 10, tzinfo=timezone.utc)
    assert monitor.refresh(background=False, moment=slot, scheduled=True)
    assert monitor.status()['scheduled_attempts'] == 1
    assert (
        monitor.refresh(background=False, moment=slot + timedelta(minutes=29), scheduled=True)
        is False
    )
    equity[monday] = Decimal('4.33')
    assert monitor.refresh(background=False, moment=slot + timedelta(minutes=30), scheduled=True)
    assert monitor.history()['latest']['trade_date'] == str(monday)
    assert monitor.status()['scheduled_attempts'] == 2
    assert (
        monitor.refresh(background=False, moment=slot + timedelta(minutes=60), scheduled=True)
        is False
    )


def test_source_retries_only_transient_errors(monkeypatch):
    import httpx
    import pytest

    from app.services import red_bond_source

    monkeypatch.setattr(red_bond_source.time, 'sleep', lambda _: None)
    calls = []

    def handle(request):
        calls.append(request)
        if len(calls) < 3:
            raise httpx.ReadTimeout('temporary', request=request)
        return httpx.Response(200)

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        assert red_bond_source._request(client, red_bond_source.CSI_URL, 'CSI').status_code == 200
    assert len(calls) == 3
    calls.clear()

    def reject(request):
        calls.append(request)
        return httpx.Response(429)

    with httpx.Client(transport=httpx.MockTransport(reject)) as client:
        with pytest.raises(httpx.HTTPStatusError):
            red_bond_source._request(client, red_bond_source.CSI_URL, 'CSI')
    assert len(calls) == 1
