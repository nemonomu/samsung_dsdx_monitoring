"""Confirm live retail verdicts using collection timing and producer evidence."""
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from hashlib import sha256
import logging
import re
import json
from pathlib import Path

from django.core.cache import cache
from django.conf import settings
from psycopg2 import Error
from pytz import timezone
from pytz.exceptions import InvalidTimeError

from apps.common.sea_collection import KST
from apps.common.subsidiaries import INSPECTION_OFFSETS
from apps.dx.dx_layer1.dashboard.collection_receipts import read_receipt, receipt_state
from .progress_background import cached_progress
from .retail_deadlines import apply_dday_zero_count, daily_window, dday_window


logger = logging.getLogger(__name__)
PROVISIONAL = {'PENDING', 'COLLECTING', 'VERIFYING'}
PRIORITY = ('OK', 'UNASSESSED', 'PENDING', 'COLLECTING', 'VERIFYING', 'INSUFFICIENT',
            'REVIEW', 'WARNING', 'VOLUME_HIGH', 'VOLUME_LOW', 'CRITICAL', 'ERROR')

def _instance_stops():
    catalog = Path(__file__).resolve().parents[4] / 'local_dx_readonly' / 'catalog.json'
    stops = {}
    for country, retailer, _products, _provider, _server, window in json.loads(catalog.read_text(encoding='utf-8')):
        if window:
            end = window.split('~')[-1].strip()
            stops.setdefault(country, {})[re.sub(r'[^a-z0-9]', '', retailer.casefold())] = time.fromisoformat(end)
    return stops


INSTANCE_STOP = _instance_stops()

# These launch paths publish a complete product scope in a single transaction.
# Flipkart also has a per-item legacy path, so its mode needs producer evidence.
ATOMIC = {
    'SEA': {'bestbuy', 'lowes', 'costco', 'homedepot'},
    'SIEL': {'jiomart'},
    'SEDA': {'magalu', 'casasbahia'},
    'SEG': {'amazon', 'otto', 'mediamarkt', 'expert'},
    'SEM': {'coppel', 'liverpool', 'homedepot', 'walmart'},
    'SEUK': {'ao', 'argos', 'currys'},
    'SEIB': {'eci'},
    'TSE': {'homepro'},
}


def retailer_key(name):
    return re.sub(r'[^a-z0-9]', '', str(name).casefold())


def as_kst(now):
    return now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)


def live_day(country, now):
    return as_kst(now).date() + timedelta(days=INSPECTION_OFFSETS.get(country, 0))


def collection_deadline(day, observations):
    """Use the earliest daily last timestamp while preserving date rollover."""
    if not observations:
        return None
    delta = min(as_kst(stamp) - datetime.combine(source_day, time.min, KST)
                for source_day, stamp in observations.items())
    cutoff = datetime.combine(day, time.min, KST) + delta + timedelta(minutes=30)
    return cutoff.replace(minute=cutoff.minute // 10 * 10, second=0, microsecond=0)


def source_stamp(value, country):
    try:
        stamp = datetime.fromisoformat(str(value).strip().replace('Z', '+00:00'))
        if stamp.tzinfo:
            return as_kst(stamp)
        if country == 'SIEL':
            return stamp.replace(tzinfo=KST)
        if country == 'SEA':
            return as_kst(timezone('America/New_York').localize(stamp, is_dst=None))
    except (ValueError, InvalidTimeError):
        pass
    return None


def read_history(cursor, country, product, day, names):
    from apps.common.sem_retail import sem_account_key_sql
    from apps.dx.dx_layer1.column_statistics.dates import active_from, date_column, day_range_sql, day_sql
    from apps.dx.dx_layer1.column_statistics.services import _sources

    source = next((s for s in _sources() if (s['country'], s['product']) == (country, product)), None)
    if not source:
        return {}
    aliases = {retailer_key(alias): account['name'] for account in source['retailers']
               for alias in account['aliases']}
    targets = {retailer_key(name): retailer_key(name) for name in names}
    for alias, name in aliases.items():
        if retailer_key(name) in targets:
            targets[alias] = retailer_key(name)
    launch = {name: active_from(source, aliases.get(retailer_key(name), name)) for name in names}
    table = source['table_name']
    if country == 'SEA':
        from apps.common.db import dx_table

        table = 'public.' + dx_table(table.rsplit('.', 1)[-1])
    column = f"source.{date_column(source)}"
    stamp = (f"CAST({column} AT TIME ZONE 'Asia/Seoul' AS TEXT)" if country == 'SIEL'
             else f'BTRIM(CAST({column} AS TEXT))')
    account = sem_account_key_sql(source['key'], f"CAST(source.{source['account_column']} AS TEXT)")
    key = f"REGEXP_REPLACE({account}, '[^a-z0-9]', '', 'g')"
    day_expr = day_sql(source)
    # Aggregate clocks separately by offset before comparing the actual instants.
    offset_pattern = '(Z|[+-][0-9]{2}([:]?[0-9]{2})?)$'
    offset = f"SUBSTRING(stamp FROM '{offset_pattern}')"
    cursor.execute(f"""
        WITH dated AS (
            SELECT {key} AS account_key, {day_expr} AS source_day, {stamp} AS stamp
            FROM {table} source
            WHERE {day_range_sql(source)} AND {key} = ANY(%s)
        )
        SELECT account_key, source_day, COUNT(*) AS row_count,
               MAX(REGEXP_REPLACE(REPLACE(stamp, 'T', ' '), '{offset_pattern}', ''))
                   FILTER (WHERE stamp ~ %s) || COALESCE({offset}, '') AS last_stamp
        FROM dated GROUP BY account_key, source_day, {offset}
    """, (str(day - timedelta(days=7)), str(day), list(targets),
          r'^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}(:?\d{2})?)?$'))
    history = {retailer_key(name): {'past': {}, 'count': 0, 'launch': launch[name]} for name in names}
    for record in cursor.fetchall():
        key, recorded_day, count, stamp = (
            (record['account_key'], record['source_day'], record['row_count'], record['last_stamp'])
            if isinstance(record, Mapping) else record)
        recorded_day = date.fromisoformat(str(recorded_day))
        evidence = history[targets[key]]
        if recorded_day == day:
            evidence['count'] += count
        elif not evidence['launch'] or str(recorded_day) >= str(evidence['launch']):
            value = source_stamp(stamp, country)
            prior = evidence['past'].get(recorded_day)
            if value and (prior is None or value > prior):
                evidence['past'][recorded_day] = value
    return history


def read_evidence(cursor, country, product, day, names):
    cursor.execute('SAVEPOINT layer1_collection_progress')
    try:
        return read_history(cursor, country, product, day, names)
    except Error:
        cursor.execute('ROLLBACK TO SAVEPOINT layer1_collection_progress')
        logger.warning('Collection timing query failed for %s %s on %s', country, product, day)
        return {}
    finally:
        cursor.execute('RELEASE SAVEPOINT layer1_collection_progress')


def progress_records(country, product, day, names, now, *, defer):
    if not getattr(settings, 'DX_DDAY_RECEIPTS_DIR', None):
        return {}
    if not defer:
        return {name: read_receipt(country, product, name, day, now) for name in names}

    def fetch():
        observed_at = datetime.now(KST)
        return {name: read_receipt(country, product, name, day, observed_at) for name in names}

    token = sha256(repr((country, product, day, sorted(set(names)))).encode()).hexdigest()
    return cached_progress(f'files:{token}', fetch, ttl=10) or {}


def progress_history(country, product, day, names, records):
    from apps.common.db import dx_connection

    terminal_zero = [(name, records[name].get('completed_at')) for name in sorted(set(names))
                     if records.get(name) and records[name].get('outcome') == 'empty']
    token = sha256(repr((country, product, day, sorted(set(names)), terminal_zero)).encode()).hexdigest()

    def fetch():
        with dx_connection(connect_timeout=2, timeout=2) as (_, cursor):
            cursor.execute("SET LOCAL statement_timeout = '1500ms'")
            return read_history(cursor, country, product, day, names)

    return cached_progress(f'history:{token}', fetch, ttl=45) or {}


def receipt_counts(row):
    fields = ('raw_count', 'actual_count', 'actual', 'count', 'total')
    count = next((row[name] for name in fields if row.get(name) is not None), None)
    items = {part['name']: part['count'] for part in row.get('items', ())}
    return (count, None, row.get('batch_id') or None,
            row.get('main_count', items.get('Main Rank', 0)),
            row.get('bsr_count', items.get('BSR Rank', 0)))


def live_decision(day, now, count, evidence, receipt, *, awaiting_start=False):
    """Return a status override and whether volume verification may proceed."""
    if receipt == 'running':
        return 'COLLECTING', False
    if receipt == 'committed':
        if count:
            return None, True
        if evidence is not None and evidence['count'] == 0:
            return 'CRITICAL', True
        return 'VERIFYING', False
    if count:
        return None, False  # Retain the screen's existing count-based verdict.
    cutoff = collection_deadline(day, evidence['past']) if evidence else None
    if not count and (awaiting_start or (cutoff and now < cutoff)):
        return 'PENDING', False
    return 'VERIFYING', False


def observed_progress(country, product, retailer, day, now, counts, receipt, *, view='daily'):
    """A recent same-batch increase can only show progress, never prove completion."""
    count, _, batch, main, bsr = counts
    if receipt or not batch or not count or retailer_key(retailer) in ATOMIC.get(country, ()):
        return receipt
    key = f'retail-progress:{view}:{country}:{product}:{retailer_key(retailer)}:{day}:{batch}'
    current = (count, main or 0, bsr or 0)
    try:
        previous, seen_at, growing_at = cache.get(key, (current, now, None))
        if any(value > old for value, old in zip(current, previous)) and now > seen_at:
            growing_at = now
        peak = tuple(max(value, old) for value, old in zip(current, previous))
        cache.set(key, (peak, max(now, seen_at), growing_at), 600)
        if growing_at and timedelta(0) <= now - growing_at < timedelta(minutes=5):
            return 'running'
    except (OSError, ValueError, TypeError):
        logger.debug('Collection progress cache unavailable for %s %s %s', country, product, retailer)
    return None


def live_column_complete(country, product, retailer, day, count, now, *, previous_complete=False, defer=True):
    """Use the current raw rows to verify a terminal producer record for column checks."""
    now = as_kst(now)
    record = progress_records(country, product, day, [retailer], now, defer=defer).get(retailer)
    if record and receipt_state(country, product, retailer, day, now, (None,) * 5, record=record) == 'running':
        return False
    if count and previous_complete:
        return True
    if not record or record.get('state') != 'committed' or record.get('outcome') not in ('loaded', 'empty'):
        return False
    if defer:
        identity = (country, product, retailer, day, count, record.get('batch_id'), record.get('completed_at'))
        token = sha256(repr(identity).encode()).hexdigest()
        return bool(cached_progress(
            f'column:{token}', lambda: _verify_column_receipt(country, product, retailer, day, count, now, record),
        ))
    return _verify_column_receipt(country, product, retailer, day, count, now, record)


def _verify_column_receipt(country, product, retailer, day, count, now, record):
    from apps.common.db import dx_connection, dx_table
    from apps.dx.dx_layer1.column_statistics.dates import day_range_sql
    from apps.dx.dx_layer1.column_statistics.services import select_source
    from apps.dx.dx_layer4.collection_status.email_services import _retailer_condition, _retailer_params

    try:
        source = select_source(country, product, retailer)
        account = next(r for r in source['retailers'] if r['name'] == retailer)
        table = source['table_name']
        if country == 'SEA':
            table = 'public.' + dx_table(table.rsplit('.', 1)[-1])
        with dx_connection(connect_timeout=2, timeout=2) as (_, cursor):
            cursor.execute("SET LOCAL statement_timeout = '1500ms'")
            cursor.execute(f"""
                WITH dated AS (
                    SELECT source.id, source.batch_id, source.main_rank, source.bsr_rank
                    FROM {table} source
                    WHERE {_retailer_condition(source, account, include_unassigned=False)}
                      AND {day_range_sql(source)}
                ), latest AS (SELECT batch_id FROM dated ORDER BY id DESC LIMIT 1)
                SELECT COUNT(*), MAX(dated.batch_id), COUNT(main_rank), COUNT(bsr_rank)
                FROM dated JOIN latest ON dated.batch_id IS NOT DISTINCT FROM latest.batch_id
            """, (*_retailer_params(account), str(day), str(day)))
            total, batch, main, bsr = cursor.fetchone()
        # A cached zero or an older positive snapshot cannot verify the current receipt.
        return total == count and receipt_state(
            country, product, retailer, day, now, (total, None, batch, main, bsr), record=record,
        ) == 'committed'
    except (Error, ValueError):
        logger.warning('Live column completion unavailable for %s %s %s', country, product, retailer)
        return False


def highest(rows):
    statuses = (r['status'] for r in rows if r.get('status') and not r.get('exclude_from_total'))
    return max(statuses, key=lambda status: PRIORITY.index(status) if status in PRIORITY else 1,
               default='PENDING')


def _inspection_zero_status(count, window, inspection_day, now):
    if count != 0 or not window:
        return None
    start, end = window
    if now >= datetime.combine(inspection_day, end, KST):
        return 'CRITICAL'
    if now.date() < inspection_day or (start is not None and now < datetime.combine(inspection_day, start, KST)):
        return 'PENDING'
    return 'VERIFYING'


def apply_progress(cursor, country, result, inspection_date, now, *, defer=False):
    now = as_kst(now)
    inspection_day = date.fromisoformat(str(inspection_date))
    is_live = inspection_day == now.date()
    check = result['check']
    if check.get('status') == 'ERROR':
        return
    expected_source_day = inspection_day + timedelta(days=INSPECTION_OFFSETS.get(country, 0))
    decision_by_scope = {}
    missing = []
    for category in check.get('categories', ()):
        product = str(category.get('name') or category.get('category', '')).upper()
        source_day = category.get('source_date') or check.get('source_date')
        if not source_day and country == 'TSE':
            source_day = expected_source_day
        slots = category.get('time_slots') or (category,)
        for slot in slots:
            value = slot.get('source_date') or source_day
            if not value:
                continue
            day = date.fromisoformat(str(value))
            if day != expected_source_day:
                continue
            stops = INSTANCE_STOP.get(country, {})
            rows = [r for r in slot.get('retailers', ()) if r.get('status') != 'ERROR' and not r.get('refresh_error')
                    and (r.get('status') != 'UNASSESSED' or retailer_key(r['retailer']) in stops)
                    and not r.get('preview_mode') and not r.get('exclude_from_total')]
            if not rows:
                continue
            counts = [receipt_counts(row) for row in rows]
            receipts = [None] * len(rows)
            evidence = {}
            if is_live and country != 'TSE':
                records = progress_records(country, product, day, [row['retailer'] for row in rows], now,
                                           defer=defer) if defer else {}
                receipts = [
                    observed_progress(country, product, row['retailer'], day, now, count,
                                      receipt_state(country, product, row['retailer'], day, now, count,
                                                    record=(records.get(row['retailer']) or {}) if defer else None))
                    for row, count in zip(rows, counts)
                ]
                names = [r['retailer'] for r, count, state in zip(rows, counts, receipts)
                         if count[0] == 0 and state != 'running'
                         and not daily_window(country, retailer_key(r['retailer']))]
                if names:
                    evidence = (progress_history(country, product, day, names, records) if defer else
                                read_evidence(cursor, country, product, day, names))
            expected = [collection_deadline(day, entry['past']) for entry in evidence.values()]
            collecting = {r['retailer'] for r, state in zip(rows, receipts)
                          if state == 'running' or (state is None and r.get('status') == 'COLLECTING')}
            for row, count, receipt in zip(rows, counts, receipts):
                if count[0] is None:
                    continue
                retailer = row['retailer']
                key = retailer_key(retailer)
                window = daily_window(country, key)
                status = _inspection_zero_status(count[0], window, inspection_day, now)
                if status == 'VERIFYING' and receipt == 'running':
                    status = 'COLLECTING'
                if not status and (not is_live or country == 'TSE'):
                    continue
                row.pop('instance_overdue', None)
                stop = stops.get(key)
                if stop is not None:
                    stop_day = day if country == 'SEA' and key != 'amazon' and not window else inspection_day
                    stop = window[1] if window else stop
                    row['instance_deadline_passed'] = now >= datetime.combine(stop_day, stop, KST)
                complete = status == 'CRITICAL'
                if status is None:
                    entry = evidence.get(key)
                    launch = (row.get('active_from') or row.get('observation_start') or (entry and entry['launch']))
                    first_day = str(launch) == str(day)
                    cohort_wait = first_day and (bool(collecting - {retailer})
                                                 or any(cutoff and now < cutoff for cutoff in expected))
                    awaiting_start = (cohort_wait or (row.get('status') == 'PENDING'
                                                      and not row.get('collection_progress')))
                    status, complete = live_decision(day, now, count[0], entry,
                                                     receipt, awaiting_start=awaiting_start)
                    if row.get('instance_deadline_passed') and status in PROVISIONAL:
                        status, complete = 'CRITICAL', True
                        row['instance_overdue'] = True
                if status is None:
                    row.pop('collection_progress', None)
                    if complete:
                        if row.get('status') in PROVISIONAL:
                            row['status'] = 'OK'
                        row['collection_phase'] = 'complete'
                else:
                    phase = 'complete' if complete else 'pending' if status == 'PENDING' else 'collecting'
                    row.update(status=status, collection_phase=phase, collection_progress=status)
                decision_by_scope[(product, retailer_key(retailer))] = (row['status'], bool(count[0]))
                if status == 'CRITICAL':
                    missing.append(dict(source=f'{country} {product} ({retailer})', actual=count[0],
                                        error_type='인스턴스 종료 후 수집 미완료' if row.get('instance_overdue') else '수집 건수 없음',
                                        timestamp=str(day), expected=row.get('expected')))
            slot['status'] = highest(slot.get('retailers', ()))
        if category.get('time_slots'):
            category['status'] = highest(slots)
    if decision_by_scope:
        check['status'] = highest(check['categories'])
        def obsolete(item):
            source = str(item.get('source', ''))
            product = re.search(r'\b(TV|REF|LDY_DRYER|LDY)\b', source, re.IGNORECASE)
            if not product:
                return False
            full = retailer_key(source)
            return any(p == product[0].upper() and full.endswith(r) and (status != 'CRITICAL' or not has_rows)
                       for (p, r), (status, has_rows) in decision_by_scope.items())

        result['failed_items'] = [item for item in result.get('failed_items', ()) if not obsolete(item)] + missing


def apply_dday_progress(country, rows, day, now):
    """Use the same evidence on D-DAY without waiting for its refresh."""
    if day != now.date():
        return
    for row in rows:
        apply_dday_zero_count(row, day, now, dday_window(country, retailer_key(row['retailer'])))
    products = {r['product'] for r in rows}
    for product in products:
        selected = [r for r in rows if r['product'] == product and r.get('collection_phase')
                    and r.get('count') is not None
                    and not (r['count'] == 0 and dday_window(country, retailer_key(r['retailer'])))]
        if not selected:
            continue
        records = progress_records(country, product, day, [r['retailer'] for r in selected], now, defer=True)
        receipts = []
        for row in selected:
            retailer, counts = row['retailer'], receipt_counts(row)
            receipts.append(observed_progress(
                country, product, retailer, day, now, counts,
                receipt_state(country, product, retailer, day, now, counts, record=records.get(retailer) or {}),
                view='dday',
            ))
        targets = [r['retailer'] for r, state in zip(selected, receipts)
                   if r['count'] == 0 and state != 'running']
        evidence = progress_history(country, product, day, targets, records) if targets else {}
        cutoffs = [collection_deadline(day, entry['past']) for entry in evidence.values()]
        for row, receipt in zip(selected, receipts):
            retailer = row['retailer']
            entry = evidence.get(retailer_key(retailer))
            cohort_wait = (entry and str(entry['launch']) == str(day)
                           and ('running' in receipts or any(t and now < t for t in cutoffs)))
            status, complete = live_decision(day, now, row['count'], entry, receipt,
                                             awaiting_start=cohort_wait or row.get('status') == 'scheduled')
            window = dday_window(country, retailer_key(retailer))
            stop = window[1] if window else INSTANCE_STOP.get(country, {}).get(retailer_key(retailer))
            if stop is not None and now.time().replace(tzinfo=None) >= stop and status in PROVISIONAL:
                row.update(status='overdue', collection_phase='complete')
                continue
            if status is None and not complete:
                continue
            row.pop('status_reason', None)
            if not window:
                row.pop('scheduled_end_at', None)
            if status is None:
                main, bsr = row['main_count'], row['bsr_count']
                if country == 'SEA' and 0 <= main < bsr:
                    row.update(status='rank_mismatch', status_reason=f'MAIN {main}건 / BSR {bsr}건 / MAIN이 BSR보다 적음')
                elif country == 'SEA' and retailer == 'Costco' and product == 'REF' and bsr != 100:
                    row['status'] = 'abnormal'
                else:
                    row['status'] = 'received'
                row['collection_phase'] = 'complete'
                continue
            row['status'] = {'COLLECTING': 'collecting', 'PENDING': 'waiting',
                             'VERIFYING': 'unconfirmed', 'CRITICAL': 'uncollected'}[status]
            row['collection_phase'] = 'complete' if complete else row['status']
