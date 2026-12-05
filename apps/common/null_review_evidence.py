"""Immutable evidence for manually accepted retail NULL findings.

Only evidence captured at confirmation time can be reused.  Legacy
monitoring_corrections rows are deliberately never converted into evidence.
This module owns no database connection and never commits its caller's work.
"""
from apps.common.subsidiaries import COUNTRY_CODES

import hashlib
import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unicodedata import normalize
from zoneinfo import ZoneInfo


POLICY_START = date(2026, 9, 12)
POLICY_VERSION = 1
PAGE_ABSENT_REASON = '상품페이지 없음'
NON_TARGET_REASON = '수집 대상 제품 아님'
RECORD_REVIEW_REASONS = (PAGE_ABSENT_REASON, NON_TARGET_REASON)
# These NULL cells require a fresh decision for every collection. Same-record
# page-absence links are handled separately and remain valid.
NO_CARRY_FORWARD_COLUMNS = frozenset({'final_sku_price', 'star_rating'})
NON_TARGET_REQUIRED_METRICS = frozenset({
    'final_sku_price', 'original_sku_price', 'savings',
    'star_rating', 'count_of_star_ratings', 'count_of_reviews',
})
COUNTRIES = frozenset(COUNTRY_CODES)
ADJACENT_REVIEW_COUNTRIES = frozenset({'SEUK', 'SIEL'})
PRODUCT_LINES = frozenset({'TV', 'REF', 'LDY', 'LDY_DRYER'})
KOREA = ZoneInfo('Asia/Seoul')
EVIDENCE_TABLE = 'public.monitoring_null_review_evidence'
ELIGIBLE_REASONS = frozenset({
    '수집 대상 제품 아님',
    '상품페이지 내 항목 부재',
    '해당값 정상 확인',
})
_NORMAL_REASON_ALIASES = frozenset({
    '해당값정상 확인', '해당 값 정상 확인', '해당값 정상 확인',
})
_EVIDENCE_COLUMNS = (
    'id', 'correction_id', 'policy_version', 'table_name', 'country',
    'product_line', 'retailer', 'record_id', 'item', 'product_name',
    'column_name', 'subject_key', 'value_snapshot', 'inspection_date',
    'reviewed_at', 'auto_apply_from', 'reason', 'reviewer', 'memo',
    'revoked_at', 'revoked_by', 'revoke_memo',
)


class _EvidenceCollection(list):
    """Keep per-cell lookup linear in the candidate set, not its square."""

    def __init__(self, rows):
        super().__init__(rows)
        self.by_subject = {}
        self.by_record = {}
        self.by_page = {}
        self.by_product = {}
        for row in self:
            self.by_subject.setdefault(row.get('subject_key'), []).append(row)
            key = (str(row.get('record_id')), row.get('column_name'),
                   str(row.get('inspection_date')))
            self.by_record.setdefault(key, []).append(row)
            self.by_page.setdefault(str(row.get('record_id')), []).append(row)
            self.by_product.setdefault((row.get('item'), row.get('product_name')), []).append(row)


def _date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _korean_time(value=None):
    if value is None:
        return datetime.now(KOREA)
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime):
        raise ValueError('확인 시각이 올바르지 않습니다.')
    # Explicit naive inputs are defined as Korean local time. Production
    # callers omit this argument so the operating system timezone is irrelevant.
    if value.tzinfo is None:
        return value.replace(tzinfo=KOREA)
    return value.astimezone(KOREA)


def _text(value):
    return '' if value is None else ' '.join(normalize('NFC', str(value)).split())


def _table_name(value):
    name = _text(value).lower()
    return name[7:] if name.startswith('public.') else name


def canonical_reason(value):
    reason = _text(value)
    return '해당값 정상 확인' if reason in _NORMAL_REASON_ALIASES else reason


def is_non_target_metric(column, reason):
    return reason == NON_TARGET_REASON and column in NON_TARGET_REQUIRED_METRICS


def uses_new_policy(inspection_date, country):
    day = _date(inspection_date)
    return bool(day and day >= POLICY_START and _text(country).upper() in COUNTRIES)


def value_snapshot(value):
    """Treat blank text and SQL NULL alike, preserving other values exactly."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return {'type': 'null', 'value': None}
    if isinstance(value, bool):
        return {'type': 'boolean', 'value': value}
    if isinstance(value, str):
        return {'type': 'string', 'value': value}
    if isinstance(value, (int, float, Decimal)):
        return {'type': 'number', 'value': str(value)}
    if isinstance(value, (date, datetime)):
        return {'type': 'datetime', 'value': value.isoformat()}
    raise ValueError('자동확인 근거로 저장할 수 없는 값입니다.')


def _subject_key(record, column, *, table_name, country, product_line, retailer):
    item = _text(record.get('item'))
    product_name = _text(record.get('retailer_sku_name'))
    table = _table_name(table_name)
    country = _text(country).upper()
    product_line = _text(product_line).upper()
    account = _text(retailer).casefold()
    # Neither a missing item nor a missing product name can identify a product
    # safely.  Such findings can still be manually accepted for that record.
    if not all((item, product_name, table, account, _text(column))):
        return None
    if country not in COUNTRIES or product_line not in PRODUCT_LINES:
        return None
    payload = [POLICY_VERSION, table, country, product_line, account,
               item, product_name, _text(column)]
    encoded = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(encoded.encode('utf-8')).hexdigest()


def _as_dict(row):
    evidence = dict(row) if isinstance(row, dict) else dict(zip(_EVIDENCE_COLUMNS, row))
    snapshot = evidence.get('value_snapshot')
    if isinstance(snapshot, str):
        try:
            snapshot = json.loads(snapshot)
        except (TypeError, ValueError):
            snapshot = None
    if isinstance(snapshot, dict) and snapshot.get('type') == 'string':
        value = snapshot.get('value')
        if isinstance(value, str) and not value.strip():
            snapshot = value_snapshot(value)
    evidence['value_snapshot'] = snapshot
    item, name = evidence.get('item'), evidence.get('product_name')
    normalized = (_text(item), _text(name))
    if (item, name) != normalized:
        evidence['item'], evidence['product_name'] = normalized
        if evidence.get('subject_key'):
            evidence['subject_key'] = _subject_key(
                dict(item=item, retailer_sku_name=name), evidence.get('column_name'),
                table_name=evidence.get('table_name'), country=evidence.get('country'),
                product_line=evidence.get('product_line'), retailer=evidence.get('retailer'),
            )
    return evidence


def _auto_exclusion_reason(evidence):
    if evidence.get('column_name') in NO_CARRY_FORWARD_COLUMNS:
        return '판매가·별점은 수집마다 확인'
    if (_text(evidence.get('retailer')).casefold() == 'costco'
            and evidence.get('column_name') in NON_TARGET_REQUIRED_METRICS):
        return '금액·평가 지표는 수집마다 확인'
    if is_non_target_metric(evidence.get('column_name'), evidence.get('reason')):
        return '수집 대상과 무관하게 검증하는 필수 지표'
    missing_identity = []
    if not _text(evidence.get('item')):
        missing_identity.append('item')
    if not _text(evidence.get('product_name')):
        missing_identity.append('제품명')
    if missing_identity:
        return '·'.join(missing_identity) + ' 정보 부족'
    if not _text(evidence.get('retailer')):
        return '리테일러 정보 부족'
    if not evidence.get('subject_key'):
        return '상품 식별정보 부족'
    if canonical_reason(evidence.get('reason')) not in ELIGIBLE_REASONS:
        return '자동확인 대상 사유 아님'
    return ''


def _metadata(evidence, *, automatic):
    reviewed_at = _korean_time(evidence['reviewed_at'])
    revoked_at = evidence.get('revoked_at')
    exclusion_reason = _auto_exclusion_reason(evidence)
    return {
        'reason': canonical_reason(evidence.get('reason')),
        'memo': evidence.get('memo') or '',
        'created_id': evidence.get('reviewer') or '',
        'created_at': reviewed_at.isoformat(),
        'auto_applied': automatic,
        'original_crawl_date': str(evidence['inspection_date']),
        'original_created_at': reviewed_at.isoformat(),
        'evidence_id': evidence['id'],
        'correction_id': evidence['correction_id'],
        'auto_apply_from': str(evidence['auto_apply_from']),
        'auto_eligible': not exclusion_reason,
        'auto_exclusion_reason': exclusion_reason,
        'revoked_at': _korean_time(revoked_at).isoformat() if revoked_at else None,
        'revoked_by': evidence.get('revoked_by') or '',
        'revoke_memo': evidence.get('revoke_memo') or '',
    }


def _is_adjacent_review(country, day, reviewed_on):
    return country in ADJACENT_REVIEW_COUNTRIES and abs((reviewed_on - day).days) == 1


def _review_in_scope(evidence, day, *, exact_product_review=False):
    reviewed_on = _date(evidence.get('inspection_date'))
    if not reviewed_on or reviewed_on < POLICY_START:
        return False
    if _is_adjacent_review(evidence['country'], day, reviewed_on):
        return _korean_time(evidence['reviewed_at']).date() >= POLICY_START
    return reviewed_on <= day and (
        exact_product_review or POLICY_START <= _korean_time(evidence['reviewed_at']).date() <= day
    )


def _forward_review_applies(evidence, day):
    start = _date(evidence.get('auto_apply_from'))
    return start is not None and start <= day and _date(evidence['inspection_date']) < day


def _auto_review_applies(evidence, day):
    return _is_adjacent_review(evidence['country'], day, _date(evidence['inspection_date'])) or (
        _forward_review_applies(evidence, day)
    )


def _revoked_for_day(evidence, day, *, exact_product_review=False):
    revoked_at = evidence.get('revoked_at')
    if not revoked_at:
        return False
    # A revoked decision cannot newly confirm an adjacent date. A historical
    # confirmation based on the original forward rule keeps its provenance.
    adjacent = _is_adjacent_review(evidence['country'], day, _date(evidence['inspection_date']))
    return (exact_product_review or _korean_time(revoked_at).date() <= day
            or (adjacent and not _forward_review_applies(evidence, day)))


def save_manual_evidence(
        cursor, *, correction_id, inspection_date, record, column_name,
        reason, reviewer, memo='', now=None,
        table_name, country, product_line, retailer):
    """Insert one immutable snapshot in the correction's transaction."""
    day = _date(inspection_date)
    if not uses_new_policy(day, country):
        return None
    reviewed_at = _korean_time(now)
    if reviewed_at.date() < POLICY_START:
        return None
    if day > reviewed_at.date():
        raise ValueError('미래 검수일의 확인은 저장할 수 없습니다.')
    if _text(product_line).upper() not in PRODUCT_LINES:
        return None
    if column_name not in record:
        raise ValueError('확인할 항목의 원본 값이 없습니다.')
    if record.get('id') is None:
        raise ValueError('확인할 레코드 ID가 없습니다.')
    context = dict(table_name=table_name, country=country,
                   product_line=product_line, retailer=retailer)
    subject_key = _subject_key(record, column_name, **context)
    snapshot = value_snapshot(record[column_name])
    evidence = {
        'correction_id': correction_id,
        'policy_version': POLICY_VERSION,
        'table_name': _table_name(table_name),
        'country': _text(country).upper(),
        'product_line': _text(product_line).upper(),
        'retailer': _text(retailer),
        'record_id': record['id'],
        'item': _text(record.get('item')),
        'product_name': _text(record.get('retailer_sku_name')),
        'column_name': column_name,
        'subject_key': subject_key,
        'value_snapshot': snapshot,
        'inspection_date': day,
        'reviewed_at': reviewed_at,
        'auto_apply_from': max(day, reviewed_at.date()) + timedelta(days=1),
        'reason': canonical_reason(reason),
        'reviewer': reviewer,
        'memo': memo or '',
        'revoked_at': None,
        'revoked_by': None,
        'revoke_memo': None,
    }
    columns = _EVIDENCE_COLUMNS[1:]
    values = [evidence[name] for name in columns]
    values[columns.index('value_snapshot')] = json.dumps(snapshot, ensure_ascii=False)
    placeholders = ['%s::jsonb' if name == 'value_snapshot' else '%s' for name in columns]
    cursor.execute(
        f"INSERT INTO {EVIDENCE_TABLE} ({', '.join(columns)}) "
        f"VALUES ({', '.join(placeholders)}) RETURNING id",
        tuple(values),
    )
    inserted = cursor.fetchone()
    if not inserted:
        raise ValueError('NULL 확인 근거를 저장하지 못했습니다.')
    evidence['id'] = inserted['id'] if isinstance(inserted, dict) else inserted[0]
    return _metadata(evidence, automatic=False)


def load_evidence(
        cursor, *, inspection_date, records, columns,
        table_name, country, product_line, retailer):
    """Load current subjects and product decisions, without a time expiry.

    Do not filter revoked or non-eligible approvals here: a newer revoked or
    differently justified manual review must prevent fallback to an older one.
    Product decisions must also be available when their original field is not
    part of the current detail query (for example, SKU versus capacity).
    """
    if not uses_new_policy(inspection_date, country):
        return []
    context = dict(table_name=table_name, country=country,
                   product_line=product_line, retailer=retailer)
    records = list(records)
    columns = list(columns)
    subjects = sorted({
        key for record in records for column in columns
        if (key := _subject_key(record, column, **context)) is not None
    })
    record_ids = sorted({int(record['id']) for record in records if record.get('id') is not None})
    products = sorted({(_text(row.get('item')), _text(row.get('retailer_sku_name')))
                       for row in records
                       if _text(row.get('item')) and _text(row.get('retailer_sku_name'))})
    if not columns or not (subjects or record_ids):
        return []
    day = _date(inspection_date)
    end_time = datetime.combine(day + timedelta(days=1), time.min, KOREA)
    date_filter = """(inspection_date <= %s AND (reviewed_at < %s OR
                     (inspection_date = %s AND record_id = ANY(%s) AND reason = ANY(%s))))"""
    date_params = [day, end_time, day, record_ids, list(RECORD_REVIEW_REASONS)]
    if _text(country).upper() in ADJACENT_REVIEW_COUNTRIES:
        date_filter += ' OR inspection_date IN (%s, %s)'
        date_params.extend((day - timedelta(days=1), day + timedelta(days=1)))
    cursor.execute(f"""
        WITH scoped AS (
            SELECT {', '.join(_EVIDENCE_COLUMNS)}
            FROM {EVIDENCE_TABLE}
            WHERE policy_version = %s
              AND table_name = %s AND country = %s AND product_line = %s
              AND LOWER(TRIM(retailer)) = %s
              AND ({date_filter})
              AND (
                  subject_key = ANY(%s)
                  OR (inspection_date = %s AND record_id = ANY(%s)
                      AND (column_name = ANY(%s) OR reason = ANY(%s)))
                  OR (
                      BTRIM(regexp_replace(replace(normalize(item), chr(160), ' '), '[[:space:]]+', ' ', 'g')),
                      BTRIM(regexp_replace(replace(normalize(product_name), chr(160), ' '), '[[:space:]]+', ' ', 'g'))
                  ) IN (
                      SELECT * FROM UNNEST(%s::text[], %s::text[])
                  )
              )
        ), latest AS (
            SELECT DISTINCT ON (subject_key) {', '.join(_EVIDENCE_COLUMNS)}
            FROM scoped WHERE subject_key IS NOT NULL
            ORDER BY subject_key, reviewed_at DESC, id DESC
        )
        SELECT {', '.join(_EVIDENCE_COLUMNS)} FROM latest
        UNION
        SELECT {', '.join(_EVIDENCE_COLUMNS)} FROM scoped
        WHERE inspection_date = %s AND record_id = ANY(%s)
          AND (column_name = ANY(%s) OR reason = ANY(%s))
    """, (POLICY_VERSION, _table_name(table_name), _text(country).upper(),
          _text(product_line).upper(), _text(retailer).lower(), *date_params,
          subjects, day, record_ids, columns, list(RECORD_REVIEW_REASONS),
          [item for item, _ in products], [name for _, name in products],
          day, record_ids, columns, list(RECORD_REVIEW_REASONS)))
    return _EvidenceCollection(_as_dict(row) for row in cursor.fetchall())


def _same_record_review(record, inspection_date, evidence, *, reason, table_name,
                        country, product_line, retailer=None):
    """A product decision applies only to its exact collection row and day."""
    day = _date(inspection_date)
    if not uses_new_policy(day, country) or record.get('id') is None:
        return None
    entries = (evidence.by_page.get(str(record['id']), ())
               if isinstance(evidence, _EvidenceCollection) else evidence)
    latest_by_column = {}
    for raw in entries:
        entry = _as_dict(raw)
        if (entry.get('policy_version') != POLICY_VERSION
                or str(entry.get('record_id')) != str(record['id'])
                or _date(entry.get('inspection_date')) != day
                or _table_name(entry.get('table_name')) != _table_name(table_name)
                or entry.get('country') != _text(country).upper()
                or entry.get('product_line') != _text(product_line).upper()):
            continue
        account = retailer if retailer is not None else record.get('account_name')
        if account is not None and _text(entry.get('retailer')).casefold() != _text(account).casefold():
            continue
        column = entry.get('column_name')
        previous = latest_by_column.get(column)
        order = lambda value: (_korean_time(value['reviewed_at']), int(value['id']))
        if previous is None or order(entry) > order(previous):
            latest_by_column[column] = entry
    active = [entry for entry in latest_by_column.values()
              if entry.get('reason') == reason and not entry.get('revoked_at')]
    if not active:
        return None
    original = min(active, key=lambda entry: (_korean_time(entry['reviewed_at']), int(entry['id'])))
    return {
        **_metadata(original, automatic=True),
        'same_record_applied': True,
        'source_column': original['column_name'],
        'application_type': '연동 자동확인',
    }


def page_absence_review(record, inspection_date, evidence, **context):
    return _same_record_review(
        record, inspection_date, evidence, reason=PAGE_ABSENT_REASON, **context,
    )


def linked_null_review(record, column, inspection_date, evidence, **context):
    for reason in RECORD_REVIEW_REASONS:
        if is_non_target_metric(column, reason):
            continue
        review = _same_record_review(
            record, inspection_date, evidence, reason=reason, **context,
        )
        if review and review['source_column'] != column:
            return review
    return _carried_non_target_review(record, column, inspection_date, evidence, **context)


def _carried_non_target_review(record, column, inspection_date, evidence, **context):
    """Reuse a product exclusion for other NULL specs in eligible collections."""
    day = _date(inspection_date)
    if (not uses_new_policy(day, context['country']) or column not in record
            or is_non_target_metric(column, NON_TARGET_REASON)
            or not _subject_key(record, column, **context)):
        return None
    product = (_text(record.get('item')), _text(record.get('retailer_sku_name')))
    entries = evidence.by_product.get(product, ()) if isinstance(evidence, _EvidenceCollection) else evidence
    latest_by_column = {}
    order = lambda entry: (_korean_time(entry['reviewed_at']), int(entry['id']))
    for raw in entries:
        entry = _as_dict(raw)
        source_column = entry.get('column_name')
        if (entry.get('policy_version') != POLICY_VERSION
                or (entry.get('item'), entry.get('product_name')) != product
                or _table_name(entry.get('table_name')) != _table_name(context['table_name'])
                or entry.get('country') != _text(context['country']).upper()
                or entry.get('product_line') != _text(context['product_line']).upper()
                or _text(entry.get('retailer')).casefold() != _text(context['retailer']).casefold()
                or entry.get('subject_key') != _subject_key(record, source_column, **context)
                or not _review_in_scope(entry, day)):
            continue
        previous = latest_by_column.get(source_column)
        if previous is None or order(entry) > order(previous):
            latest_by_column[source_column] = entry
    # A direct decision on the target cell must not be bypassed by another field.
    target = latest_by_column.get(column)
    if target and (target.get('reason') != NON_TARGET_REASON or _revoked_for_day(target, day)):
        return None
    candidates = [entry for source_column, entry in latest_by_column.items()
                  if source_column != column and entry.get('reason') == NON_TARGET_REASON
                  and not is_non_target_metric(source_column, NON_TARGET_REASON)
                  and _auto_review_applies(entry, day)
                  and not _revoked_for_day(entry, day)]
    if not candidates:
        return None
    original = max(candidates, key=order)
    return {**_metadata(original, automatic=True),
            'source_column': original['column_name'],
            'application_type': '수집 대상 제외 자동확인'}


def exclude_page_absent_records(cursor, inspection_date, records, *,
                                table_name, country, product_line):
    """Partition cross-field inputs before evaluating any rule."""
    records = list(records)
    ids = sorted({int(row['id']) for row in records if row.get('id') is not None})
    if not ids or not uses_new_policy(inspection_date, country):
        return records, []
    cursor.execute(f"""
        SELECT {', '.join(_EVIDENCE_COLUMNS)}
        FROM {EVIDENCE_TABLE}
        WHERE policy_version = %s AND table_name = %s
          AND country = %s AND product_line = %s AND inspection_date = %s
          AND record_id = ANY(%s)
    """, (POLICY_VERSION, _table_name(table_name), _text(country).upper(),
          _text(product_line).upper(), _date(inspection_date), ids))
    evidence = _EvidenceCollection(_as_dict(row) for row in cursor.fetchall())
    included, excluded = [], []
    for record in records:
        review = page_absence_review(
            record, inspection_date, evidence, table_name=table_name,
            country=country, product_line=product_line,
        )
        if review:
            excluded.append({
                'record_id': record['id'], 'item': record.get('item'),
                'retailer': record.get('account_name'),
                'retailer_sku_name': record.get('retailer_sku_name'),
                **review,
            })
        else:
            included.append(record)
    return included, excluded


def load_page_exclusions(cursor, inspection_date, *, table_name, country, product_line):
    """Load exact-row exclusions for SQL rules whose SELECT may omit IDs."""
    if not uses_new_policy(inspection_date, country):
        return []
    cursor.execute(f"""
        SELECT {', '.join(_EVIDENCE_COLUMNS)}
        FROM {EVIDENCE_TABLE}
        WHERE policy_version = %s AND table_name = %s AND country = %s
          AND product_line = %s AND inspection_date = %s
    """, (POLICY_VERSION, _table_name(table_name), _text(country).upper(),
          _text(product_line).upper(), _date(inspection_date)))
    evidence = _EvidenceCollection(_as_dict(row) for row in cursor.fetchall())
    excluded = []
    for record_id, entries in evidence.by_page.items():
        review = page_absence_review(
            {'id': record_id}, inspection_date, evidence, table_name=table_name,
            country=country, product_line=product_line,
        )
        if review:
            original = next(entry for entry in entries if entry['id'] == review['evidence_id'])
            excluded.append({
                'record_id': int(record_id), 'item': original['item'],
                'retailer': original['retailer'],
                'retailer_sku_name': original['product_name'], **review,
            })
    return excluded


def match_review(
        record, column, inspection_date, evidence, *,
        table_name, country, product_line, retailer):
    """Return the latest matching human decision; never chain auto decisions."""
    day = _date(inspection_date)
    if not uses_new_policy(day, country) or column not in record:
        return None
    context = dict(table_name=table_name, country=country,
                   product_line=product_line, retailer=retailer)
    subject = _subject_key(record, column, **context)
    candidates = []
    if isinstance(evidence, _EvidenceCollection):
        record_key = (str(record.get('id')), column, str(day))
        relevant = list(evidence.by_subject.get(subject, ())) if subject else []
        relevant.extend(evidence.by_record.get(record_key, ()))
    else:
        relevant = evidence
    for raw in relevant:
        decision = _as_dict(raw)
        reviewed_on = _date(decision.get('inspection_date'))
        same_record = (
            str(decision.get('record_id')) == str(record.get('id'))
            and reviewed_on == day
            and decision.get('column_name') == column
            and decision.get('item') == _text(record.get('item'))
            and decision.get('product_name') == _text(record.get('retailer_sku_name'))
        )
        if (
            decision.get('policy_version') == POLICY_VERSION
            and ((subject and decision.get('subject_key') == subject) or same_record)
            and _table_name(decision.get('table_name')) == _table_name(table_name)
            and decision.get('country') == _text(country).upper()
            and decision.get('product_line') == _text(product_line).upper()
            and _text(decision.get('retailer')).casefold() == _text(retailer).casefold()
            and _review_in_scope(
                decision, day,
                exact_product_review=same_record and decision.get('reason') in RECORD_REVIEW_REASONS,
            )
        ):
            candidates.append(decision)
    if not candidates:
        return None
    manual_candidates = [
        row for row in candidates
        if str(row.get('record_id')) == str(record.get('id'))
        and _date(row['inspection_date']) == day
    ]
    latest = max(manual_candidates or candidates,
                 key=lambda row: (_korean_time(row['reviewed_at']), int(row['id'])))
    if is_non_target_metric(column, latest.get('reason')):
        return None
    if _revoked_for_day(
        latest, day,
        exact_product_review=bool(manual_candidates) and latest.get('reason') in RECORD_REVIEW_REASONS,
    ):
        return None
    if latest.get('value_snapshot') != value_snapshot(record[column]):
        return None
    if manual_candidates:
        return _metadata(latest, automatic=False)
    if column in NO_CARRY_FORWARD_COLUMNS:
        return None
    if _text(retailer).casefold() == 'costco' and column in NON_TARGET_REQUIRED_METRICS:
        return None
    if (
        not subject
        or canonical_reason(latest.get('reason')) not in ELIGIBLE_REASONS
        or not _auto_review_applies(latest, day)
    ):
        return None
    return _metadata(latest, automatic=True)


def revoke_evidence(cursor, correction_ids, reviewer, memo='', now=None):
    """Stop future reuse while retaining the immutable approval and its date."""
    ids = sorted({int(value) for value in correction_ids})
    if not ids:
        return 0
    cursor.execute(f"""
        UPDATE {EVIDENCE_TABLE}
        SET revoked_at = %s, revoked_by = %s, revoke_memo = %s
        WHERE correction_id = ANY(%s) AND revoked_at IS NULL
    """, (_korean_time(now), reviewer, memo or '', ids))
    return cursor.rowcount
