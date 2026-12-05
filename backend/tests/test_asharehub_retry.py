"""Transient provider errors retry; authorization and bad payloads fail closed."""

from datetime import date

import httpx
import pytest

from app.services.cash_cow_combined import CombinedCashCowSource
from app.services.cash_cow_source import CashCowSourceError
from app.services.dividend_public_source import DividendPublicSource, DividendSourceError


@pytest.mark.parametrize('kind', ['cash', 'dividend'])
@pytest.mark.parametrize(
    'failure', ['timeout', '503', '401', '403', '429', '302', 'invalid', 'exhausted']
)
def test_asharehub_bounded_retry(monkeypatch, kind, failure):
    calls = []
    monkeypatch.setattr('time.sleep', lambda _: None)

    def handler(request):
        calls.append(request)
        assert request.headers['X-API-Key'] == 'test-key'
        if failure == 'exhausted' or (failure == 'timeout' and len(calls) < 3):
            raise httpx.ReadTimeout('private detail', request=request)
        if failure == '503' and len(calls) < 3:
            return httpx.Response(503)
        if failure in ('401', '403', '429', '302'):
            return httpx.Response(int(failure))
        if failure == 'invalid':
            return httpx.Response(200, json={'invalid': True})
        return httpx.Response(200, json=[{'symbol': '600000.SH'}])

    cls = CombinedCashCowSource if kind == 'cash' else DividendPublicSource
    error = CashCowSourceError if kind == 'cash' else DividendSourceError
    obj = object.__new__(cls)
    obj.last_request = 0.0
    obj.check_cancel = lambda: None
    obj.ash_key = obj.token = 'test-key'
    obj.day = date(2026, 12, 4)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        obj.client = client
        read = obj._ash if kind == 'cash' else obj.ash
        if failure in ('timeout', '503'):
            assert read('reference/stocks', {'list_status': 'L'}) == [{'symbol': '600000.SH'}]
            assert len(calls) == 3
        else:
            with pytest.raises(error) as caught:
                read('reference/stocks', {'list_status': 'L'})
            assert len(calls) == (3 if failure == 'exhausted' else 1)
            assert 'private detail' not in str(caught.value)
