from fastapi import HTTPException
from app.services.momentum import china_today
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

def stock_item(stock):
    return {'code': stock.code, 'name': stock.name, 'industry': stock.industry}

def latest_quarter(today):
    return date(today.year, ((today.month - 1) // 3) * 3 + 1, 1) - timedelta(days=1)

def disclosed_member(member):
    """Hide legacy price estimates without changing the stored disclosure."""
    return {key: value for key, value in member.items() if key != 'market_value'}


def disclosed_social_entry(entry):
    result = {key: value for key, value in entry.items() if key != 'new_market_value'}
    members = [disclosed_member(member) for member in entry.get('new_combinations', [])]
    result['new_combinations'] = members
    # Old snapshots already contain the disclosed shares, even when their
    # aggregate field is absent. Never recover quantities from a price estimate.
    if 'new_shares' not in result and members:
        total = Decimal(0)
        for member in members:
            try:
                shares = Decimal(str(member.get('shares')))
            except InvalidOperation:
                total = None
                break
            if not shares.is_finite() or shares < 0:
                total = None
                break
            total += shares
        result['new_shares'] = float(total) if total is not None else None
    return result


def disclosed_report(payload):
    """Serve old and new snapshots with the same shares-based non-fund units."""
    result = dict(payload)
    result['categories'] = {
        key: dict(disclosed_member(holding), value_method='reported_shares')
        if holding is not None and key != 'public_fund' else holding
        for key, holding in payload.get('categories', {}).items()
    }
    if 'float_members' in payload:
        result['float_members'] = [disclosed_member(member) for member in payload['float_members']]
    if 'social_entry' in payload:
        result['social_entry'] = disclosed_social_entry(payload['social_entry'])
    return result


def social_total(payload, field="shares"):
    if not payload or not isinstance(payload.get('float_members'), list):
        return None
    # New snapshots separate social identification from full institution classes.
    # An explicit unknown/incomplete flag must never fall back to the old flag.
    complete = payload.get('social_complete', payload.get('float_complete'))
    if complete is not True:
        return None
    total = Decimal(0)
    for member in payload['float_members']:
        if not isinstance(member, dict):
            return None
        if 'is_social' in member:
            is_social = member['is_social']
            if is_social is not True and is_social is not False:
                return None
        else:
            if member.get('class_id') is None:
                return None
            is_social = member['class_id'] == 307004
        if not is_social:
            continue
        try:
            shares = Decimal(str(member.get(field)))
        except InvalidOperation:
            return None
        if not shares.is_finite() or shares < 0:
            return None
        total += shares
    return None if field == 'ratio' and total > 100 else total


def social_increase(current, previous):
    return compare_total(current, social_total(previous))


def compare_total(current, previous_total):
    current_total = social_total(current)
    if current_total is None or previous_total is None:
        return {'status': 'unknown'}
    current_ratio = social_total(current, 'ratio')
    change = current_total - previous_total
    return {'status': 'comparable', 'previous_shares': float(previous_total),
            'current_ratio': float(current_ratio) if current_ratio is not None else None,
            'current_shares': float(current_total), 'change_shares': float(change),
            'change_pct': float(change / previous_total * 100) if previous_total > 0 else None}


class OwnershipService:
    def __init__(self, repository):
        self.repository = repository

    def detail(self, code):
        stock = self.repository.stock(code)
        if stock is None:
            raise HTTPException(404, '未找到已采集的股票，请先完成采集并同步。')
        today = china_today()
        reports = self.repository.reports(stock.code, today)
        holders = self.repository.holders(stock.code, today)
        change = pct = None
        if len(holders) >= 2:
            previous, current = [h.payload.get('a_share_holders') for h in holders[-2:]]
            if current is not None and previous is not None:
                change = current - previous
                pct = change / previous * 100 if previous > 0 else None
        return {'stock': stock_item(stock),
                'updated_at': max((r.updated_at for r in [*reports, *holders] if r.updated_at), default=None),
                'reports': [{'date': r.report_date, 'payload': disclosed_report(r.payload)} for r in reports],
                'holders': [{'date': h.end_date, 'pub_date': h.pub_date, 'payload': h.payload} for h in holders],
                'holder_change': change, 'holder_change_pct': pct}

    def social(self, period, mode, q):
        today = china_today()
        period = period or latest_quarter(today)
        if period > latest_quarter(today) or (period.month, period.day) not in ((3,31),(6,30),(9,30),(12,31)):
            raise HTTPException(422, '请选择已结束的季度末日期。')
        rows = self.repository.period_rows(period)
        previous = {}
        updated = max((r.updated_at for r, _ in rows if r.updated_at), default=None)
        if mode == 'increase' and rows:
            codes = {r.code for r, _ in rows}
            for prior in self.repository.prior_reports(latest_quarter(period)):
                if prior.code in codes:
                    previous[prior.code] = social_total(prior.payload)
                    if prior.updated_at and (not updated or prior.updated_at > updated):
                        updated = prior.updated_at
        items, unknown, eligible = [], 0, 0
        for report, stock in rows:
            social = compare_total(report.payload, previous.get(report.code)) if mode == 'increase' else disclosed_social_entry(report.payload.get('social_entry', {}))
            if social.get('status') != 'comparable':
                unknown += 1
                continue
            eligible += 1
            if mode == 'increase':
                if social['change_shares'] <= 0:
                    continue
            elif not social.get('new_combinations') or (mode == 'first' and not social.get('first_appearance')):
                continue
            if q and q not in stock.code and q not in stock.name:
                continue
            items.append(dict(stock_item(stock), **social, report_date=period,
                              pub_date=report.payload.get('float_pub_date')))
        sort_key = 'change_shares' if mode == 'increase' else 'new_shares'
        items.sort(key=lambda r: (r.get(sort_key) is None, -(r.get(sort_key) or 0), r['code']))
        periods = sorted(set(self.repository.periods(today) + [latest_quarter(today)]), reverse=True)
        return {'period': period, 'periods': periods, 'items': items,
                'updated_at': updated,
                'comparable_count': eligible, 'unknown_count': unknown,
                'collected_count': len(rows)}
