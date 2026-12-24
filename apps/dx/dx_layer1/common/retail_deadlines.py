"""Layer 1 monitoring cutoffs in KST, independent of source-date and VM schedules."""
from datetime import datetime, time

from apps.common.sea_collection import KST


_SEA_AFTERNOON = frozenset({'bestbuy', 'lowes', 'walmart', 'costco', 'homedepot'})
_DDAY_WINDOWS = {
    **{('SEA', retailer): (time(13), time(18)) for retailer in _SEA_AFTERNOON},
    ('SEDA', 'casasbahia'): (time(9), time(18)),
}
_DAILY_WINDOWS = {
    **{('SEA', retailer): (None, time(0)) for retailer in _SEA_AFTERNOON},
    ('SEDA', 'casasbahia'): (None, time(0)),
    ('SEDA', 'magalu'): (None, time(9)),
    ('SIEL', 'flipkart'): (time(5), time(6, 30)),
    ('SEM', 'walmart'): (time(9), time(15, 30)),
    **{('SEM', retailer): (time(9), time(12))
       for retailer in ('liverpool', 'homedepot', 'coppel', 'samsclub')},
    ('TSE', 'homepro'): (time(9), time(11, 30)),
}


def daily_window(country, retailer_key):
    return _DAILY_WINDOWS.get((country, retailer_key))


def dday_window(country, retailer_key):
    return _DDAY_WINDOWS.get((country, retailer_key))


def window_phase(day, now, window):
    start, end = (datetime.combine(day, point, KST) for point in window)
    current = now.replace(tzinfo=KST) if now.tzinfo is None else now
    return 'pending' if current < start else 'collecting' if current < end else 'complete'


def apply_dday_zero_count(row, day, now, window):
    if not window or row.get('count') != 0 or row.get('status') == 'error':
        return
    phase = window_phase(day, now, window)
    if phase == 'complete':
        row.update(status='uncollected', collection_phase='complete')
    elif phase == 'pending':
        row.update(status='scheduled', collection_phase='pending')
    elif row.get('status') != 'collecting':
        row.update(status='waiting', collection_phase='collecting')
