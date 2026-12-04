from apps.common.dx_performance import phase2_enabled
"""Spain retail cross-field checks on the original collection date."""

from collections import OrderedDict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
import re

from apps.common.crossfield_history import build_detail_history
from apps.common.inspection_dates import resolve_monitoring_date
from apps.common.null_review_evidence import exclude_page_absent_records
from apps.common.seib_retail import (
    CARREFOUR, SEIB_MONITORING_SOURCES,
    ECI_APPLIANCE_PREVIEW_FROM, is_eci_appliance, is_eci_appliance_preview,
    RETAILER, get_seib_source,
    latest_scope, normalize_retailer, retailer_start_date,
)
from apps.common.source_dates import source_date_sql, source_date_value


EDITABLE_COLUMNS = (
    'star_rating', 'count_of_star_ratings', 'count_of_reviews',
    'final_sku_price', 'original_sku_price', 'savings',
)
RULES = OrderedDict((
    ('review_count_match', ('리뷰 수와 별점 수 일치', 'count_of_reviews',
                            'count_of_star_ratings',
                            '리뷰 수와 별점 수가 다릅니다.',
                            'count_of_reviews|count_of_star_ratings|star_rating')),
    ('rating_count_presence', ('별점과 건수의 0 여부 일치', 'star_rating',
                               'count_of_star_ratings|count_of_reviews',
                               '별점과 별점 수 또는 리뷰 수의 0 여부가 다릅니다.',
                               'star_rating|count_of_star_ratings|count_of_reviews')),
    ('final_original_price', ('판매가와 원가 순서', 'final_sku_price',
                              'original_sku_price',
                              '판매가가 원가보다 크거나 같습니다.',
                              'final_sku_price|original_sku_price|savings')),
    ('savings_missing', ('할인율 누락', 'savings',
                         'original_sku_price|final_sku_price',
                         '계산 할인율의 버림값이 1% 이상인데 savings가 없습니다.',
                         'final_sku_price|original_sku_price|savings')),
    ('original_missing', ('원가 누락', 'original_sku_price',
                          'final_sku_price|savings',
                          '판매가와 savings가 있는데 원가가 없습니다.',
                          'final_sku_price|original_sku_price|savings')),
    ('final_missing', ('판매가 누락', 'final_sku_price',
                       'original_sku_price|savings',
                       '원가 또는 savings가 있는데 판매가가 없습니다.',
                       'final_sku_price|original_sku_price|savings')),
    ('savings_rate_match', ('할인율 일치', 'savings',
                            'original_sku_price|final_sku_price',
                            '표시 할인율과 계산 할인율의 소수점 버림값이 다릅니다.',
                            'final_sku_price|original_sku_price|savings')),
))


def _present(value):
    return value is not None and str(value).strip().casefold() not in ('', 'null', 'none', '-')


def _number(value):
    if not _present(value):
        return None
    text = str(value).strip()
    if not re.fullmatch(r'[+-]?\d+(?:[.,]\d+)?', text):
        return None
    try:
        return Decimal(text.replace(',', '.'))
    except InvalidOperation:
        return None


def _money(value):
    if not _present(value):
        return None
    text = str(value).strip().replace('\u00a0', ' ').replace('\u20ac', '').strip().replace(' ', '')
    if not re.fullmatch(r'[+-]?(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d{2})?', text):
        return None
    try:
        return Decimal(text.replace('.', '').replace(',', '.'))
    except InvalidOperation:
        return None


def _percent(value):
    if not _present(value):
        return None
    match = re.fullmatch(r'\s*(\d{1,3})%\s*', str(value))
    return Decimal(match.group(1)) if match else None


def evaluate_seib_row(row, rule_key=None):
    """Invalid formats are left to Layer 2; dependent checks never cascade."""
    errors = set()
    if rule_key is None or rule_key in ('review_count_match', 'rating_count_presence'):
        reviews = _number(row.get('count_of_reviews'))
        stars = _number(row.get('count_of_star_ratings'))
        rating = _number(row.get('star_rating'))
        if reviews is not None and stars is not None and reviews != stars:
            errors.add('review_count_match')
        if rating is not None:
            if stars is not None and (rating == 0) != (stars == 0):
                errors.add('rating_count_presence')
            if reviews is not None and (rating == 0) != (reviews == 0):
                errors.add('rating_count_presence')

        if rule_key is not None:
            return errors & {rule_key}

    final_present = _present(row.get('final_sku_price'))
    original_present = _present(row.get('original_sku_price'))
    savings_present = _present(row.get('savings'))
    if not final_present and (original_present or savings_present):
        errors.add('final_missing')
        return errors
    if final_present and savings_present and not original_present:
        errors.add('original_missing')
        return errors

    final = _money(row.get('final_sku_price'))
    original = _money(row.get('original_sku_price'))
    if final is None or original is None or original <= 0:
        return errors
    if final >= original:
        errors.add('final_original_price')
        return errors
    expected = ((original - final) * 100 / original).to_integral_value(rounding=ROUND_FLOOR)
    if not savings_present:
        if expected >= 1:
            errors.add('savings_missing')
    else:
        displayed = _percent(row.get('savings'))
        if displayed is not None and displayed != expected:
            errors.add('savings_rate_match')
    return errors


def _rows(cursor):
    values = cursor.fetchall()
    if not values:
        return []
    if isinstance(values[0], dict):
        return [dict(value) for value in values]
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, value)) for value in values]


def rule_definitions(retailer):
    if str(retailer).strip().casefold() == CARREFOUR.casefold():
        return {
            'final_original_price': ('판매가와 원가 순서', 'final_sku_price', 'original_sku_price',
                                     '판매가가 원가보다 큽니다.', 'final_sku_price|original_sku_price'),
            'final_missing': RULES['final_missing'],
        }
    if str(retailer).strip().casefold() != 'eci':
        return RULES
    fields = 'final_sku_price|original_sku_price'
    result = OrderedDict((key, RULES[key]) for key in
                         ('review_count_match', 'rating_count_presence', 'final_original_price'))
    name, first, second, message, _ = result['final_original_price']
    result['final_original_price'] = (name, first, second, message, fields)
    result['final_missing'] = ('판매가 누락', 'final_sku_price', 'original_sku_price',
                               '원가가 있는데 판매가가 없습니다.', fields)
    return result


def editable_columns(retailer):
    if str(retailer).strip().casefold() == CARREFOUR.casefold():
        return ('final_sku_price', 'original_sku_price', 'savings')
    return tuple(c for c in EDITABLE_COLUMNS if c != 'savings') if str(retailer).strip().casefold() == 'eci' else EDITABLE_COLUMNS


def table_columns(source, retailer):
    return tuple(c for c in source['columns'] if c != 'savings') if str(retailer).strip().casefold() == 'eci' else source['columns']


def evaluate_eci_row(row, rule_key=None):
    # ECI does not collect savings; it must not affect either predicates or findings.
    candidate = {**row, 'savings': None}
    return evaluate_seib_row(candidate, rule_key) & set(rule_definitions('ECI'))


def get_seib_crossfield_source(value):
    return SEIB_MONITORING_SOURCES[get_seib_source(value)['source_key']]


def _carrefour_eligible(row, key):
    if key == 'final_missing':
        return _present(row.get('original_sku_price')) or _present(row.get('savings'))
    return all(_money(row.get(field)) is not None for field in ('final_sku_price', 'original_sku_price'))


def evaluate_carrefour_row(row):
    errors = set()
    if _carrefour_eligible(row, 'final_missing') and not _present(row.get('final_sku_price')):
        errors.add('final_missing')
    if (_carrefour_eligible(row, 'final_original_price')
            and _money(row['final_sku_price']) > _money(row['original_sku_price'])):
        errors.add('final_original_price')
    return errors


def load_active_rules(cursor, source):
    cursor.execute("""
        SELECT id, detail_code, validation_type, retailer
        FROM public.monitoring_validation_rules
        WHERE rule_type = 'crossfield' AND is_active IS TRUE
          AND section_code = %s AND table_name = %s
        ORDER BY sort_order, id
    """, (source['section_code'], source['table_name']))
    result = []
    for rule_id, detail_code, validation_type, retailer in cursor.fetchall():
        try:
            retailer = normalize_retailer(source, retailer)
        except ValueError:
            continue
        prefix = source['source_key'] + ('_' if retailer == RETAILER else '_' + retailer.lower() + '_')
        code = str(detail_code or '')
        key = code[len(prefix):] if code.startswith(prefix) else ''
        definitions = rule_definitions(retailer)
        if key not in definitions or validation_type != key:
            continue
        name, field1, field2, description, fields = definitions[key]
        result.append({
            'rule_id': rule_id, 'detail_code': code, 'rule_key': key,
            'validation_type': key, 'detail_name': name, 'guide_name': name,
            'guide_description': description, 'error_message': description,
            'field1': field1, 'field2': field2, 'select_fields': fields,
            'retailers': [retailer],
        })
    return result


def _load_rows(cursor, source, start, end, retailer=RETAILER, *, preview=False):
    if not preview and date.fromisoformat(str(end)) < retailer_start_date(source, retailer):
        return []
    cte, scope, params = latest_scope(source, start, end, retailer, include_preview=preview)
    cursor.execute(f"{cte} SELECT source.* {scope} ORDER BY source.item, source.id", params)
    return _rows(cursor)


def _literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def display_query(source, source_date, days=3, items=None, retailer=RETAILER, *, fields='', record_ids=()):
    retailer = normalize_retailer(source, retailer)
    end = date.fromisoformat(str(source_date))
    start = end - timedelta(days=min(30, max(1, int(days))) - 1)
    if retailer == CARREFOUR:
        cte, scope, params = latest_scope(source, start, end, retailer)
        requested = ('id', 'item', 'crawl_datetime', 'retailer_sku_name', *fields.split('|'), 'product_url')
        columns = ', '.join('source.' + field for field in dict.fromkeys(requested)
                            if field in table_columns(source, retailer))
        if items is not None:
            ids = ', '.join(str(int(value)) for value in sorted(set(record_ids)))
            scope += f' AND source.id IN ({ids})' if ids else ' AND FALSE'
        sql = f"{cte} SELECT {columns} {scope} ORDER BY source.item, source.crawl_datetime, source.id;"
        return sql % tuple(_literal(param) for param in params)
    first = (ECI_APPLIANCE_PREVIEW_FROM if is_eci_appliance_preview(source['source_key'], retailer, end)
             else retailer_start_date(source, retailer))
    day = source_date_sql('crawl_datetime')
    filters = [f"LOWER(BTRIM(account_name)) = {_literal(retailer.lower())}"]
    if items is not None:
        matches = []
        if items:
            matches.append('item IN (' + ', '.join(_literal(item) for item in sorted(set(items))) + ')')
        if record_ids:
            matches.append('id IN (' + ', '.join(str(int(value)) for value in record_ids) + ')')
        filters.append('(' + ' OR '.join(matches) + ')' if len(matches) > 1 else next(iter(matches), 'FALSE'))
    filters.extend((f"{day} >= {_literal(max(start, first))}", f"{day} < {_literal(end + timedelta(days=1))}"))
    requested = ('id', 'item', 'crawl_datetime', 'retailer_sku_name', *fields.split('|'), 'product_url')
    columns = ', '.join(field for field in dict.fromkeys(requested) if field in table_columns(source, retailer))
    where = '\n  AND '.join(filters)
    return (f"SELECT {columns}\nFROM {source['table_name']}\n"
            f"WHERE {where}\nORDER BY item, crawl_datetime, id;")


def _result(cursor, inspection_date, product_line, from_date=None, rule_id=None):
    source = get_seib_crossfield_source(product_line)
    mapping = resolve_monitoring_date(inspection_date, 'SEIB', source['source_key'])
    rules = load_active_rules(cursor, source)
    for rule in rules:
        retailer = rule['retailers'][0]
        if is_eci_appliance_preview(source['source_key'], retailer, mapping['source_date']):
            rule['preview_mode'] = True
    rules = [rule for rule in rules if rule.get('preview_mode')
             or (rule['retailers'][0] != CARREFOUR
                 and not is_eci_appliance(source['source_key'], rule['retailers'][0]))
             or mapping['source_date'] >= str(retailer_start_date(source, rule['retailers'][0]))]
    if rule_id is not None and phase2_enabled():
        rules = [rule for rule in rules if str(rule['rule_id']) == str(rule_id)]
    result = {
        **mapping, 'date': mapping['inspection_date'], 'source': source,
        'product_line': source['source_key'].upper(), 'label': source['display_name'],
        'table_name': source['table_name'], 'date_col': source['date_column'],
        'configured': bool(rules), 'rules': rules, 'rows': [],
        'corrections': [], 'page_exclusions': [],
    }
    if not rules:
        return result
    start = resolve_monitoring_date(from_date or inspection_date, 'SEIB', source['source_key'])['source_date']
    retailers = list(dict.fromkeys(r['retailers'][0] for r in rules))
    preview_retailers = {rule['retailers'][0] for rule in rules if rule.get('preview_mode')}
    rows = [row for retailer in retailers if retailer not in preview_retailers
            for row in _load_rows(cursor, source, start, mapping['source_date'], retailer)]
    rows, exclusions = exclude_page_absent_records(
        cursor, inspection_date, rows, table_name=source['table_name'],
        country='SEIB', product_line=source['category'],
    )
    preview_rows = [row for retailer in sorted(preview_retailers)
                    for row in _load_rows(cursor, source, start, mapping['source_date'], retailer, preview=True)]
    operating_rule_ids = [rule['rule_id'] for rule in rules if not rule.get('preview_mode')]
    correction_values = []
    if operating_rule_ids:
        cursor.execute("""
        SELECT record_id, rule_id, column_name, memo, reason, created_id, created_at
        FROM public.monitoring_corrections
        WHERE layer = 3 AND correction_type = 'cross_field' AND status = 'normal'
          AND table_name = %s AND crawl_date = %s AND rule_id = ANY(%s)
        """, (source['table_name'], str(inspection_date), operating_rule_ids))
        correction_values = cursor.fetchall()
    names = ('record_id', 'rule_id', 'column_name', 'memo', 'reason', 'created_id', 'created_at')
    corrections = [dict(value) if isinstance(value, dict) else dict(zip(names, value))
                   for value in correction_values]
    normal = {(str(value['record_id']), str(value['rule_id'])) for value in corrections}
    rows = [*rows, *preview_rows]
    for row in rows:
        row['account_name'] = normalize_retailer(source, row['account_name'])
    selected_key = rules[0]['rule_key'] if phase2_enabled() and rule_id is not None and rules else None
    evaluated = {}
    for row in rows:
        retailer = row['account_name']
        if retailer == CARREFOUR:
            evaluated[str(row['id'])] = evaluate_carrefour_row(row)
        elif retailer == 'ECI':
            evaluated[str(row['id'])] = evaluate_eci_row(row, selected_key)
        else:
            evaluated[str(row['id'])] = evaluate_seib_row(row, selected_key)
    for rule in rules:
        findings = []
        for row in rows:
            if row['account_name'] not in rule['retailers']:
                continue
            if source_date_value(row.get('crawl_datetime')) != mapping['source_date']:
                continue
            if (str(row['id']), str(rule['rule_id'])) in normal:
                continue
            if rule['rule_key'] in evaluated[str(row['id'])]:
                findings.append({
                    **row, 'finding_level': 'anomaly', 'rule_key': rule['rule_key'],
                    'validation_tag': rule['error_message'],
                })
        rule['findings'] = findings
        if rule['retailers'] == [CARREFOUR]:
            received = [row for row in rows if row['account_name'] == CARREFOUR
                        and source_date_value(row.get('crawl_datetime')) == mapping['source_date']]
            rule['total_checked'] = sum(_carrefour_eligible(row, rule['rule_key']) for row in received)
            rule['retailer_checks'] = {CARREFOUR: {'received': len(received), 'checked': rule['total_checked']}}
    result.update(rows=rows, corrections=corrections, page_exclusions=exclusions)
    return result


def get_seib_cross_field_summary(cursor, inspection_date, product_line):
    result = _result(cursor, inspection_date, product_line)
    rows, rules = result['rows'], result['rules']
    targets = [row for row in rows if source_date_value(row.get('crawl_datetime')) == result['source_date']]
    preview_retailers = {r['retailers'][0] for r in rules if r.get('preview_mode')}
    target_retailers = {row['account_name'] for row in targets}
    rules = [r for r in rules if not r.get('preview_mode') or r['retailers'][0] in target_retailers]
    carrefour_keys = [rule['rule_key'] for rule in rules if rule['retailers'] == [CARREFOUR]]
    targets = [row for row in targets if row['account_name'] != CARREFOUR
               or any(_carrefour_eligible(row, key) for key in carrefour_keys)]
    operating = [row for row in targets if row['account_name'] not in preview_retailers]
    failed = {str(row['id']) for rule in rules if not rule.get('preview_mode') for row in rule['findings']}
    summaries = [{
        **{key: value for key, value in rule.items() if key != 'findings'},
        'error_count': len(rule['findings']), 'review_count': 0,
        'query': display_query(result['source'], result['source_date'],
                               days=1 if rule['retailers'] == [CARREFOUR] else 3,
                               items=[row['item'] for row in rule['findings'] if _present(row.get('item'))]
                               if rule['findings'] or rule['retailers'] == [CARREFOUR] else None,
                               retailer=rule['retailers'][0],
                               fields=rule['select_fields'],
                               record_ids=[row['id'] for row in rule['findings']
                                           if rule['retailers'] == [CARREFOUR] or not _present(row.get('item'))]),
    } for rule in rules]
    return {
        **{key: value for key, value in result.items()
           if key not in ('source', 'rows', 'rules', 'corrections')},
        'total_checked': len(operating), 'failed_records': len(failed),
        'total_anomalies': sum(rule['error_count'] for rule in summaries if not rule.get('preview_mode')),
        'passed_records': len(operating) - len(failed),
        'rule_summary': summaries, 'no_review_texts': '',
        'retailers': [dict(
            retailer=retailer,
            total_checked=sum(row['account_name'] == retailer for row in targets),
            failed_records=len({str(row['id']) for rule in rules for row in rule['findings']
                                if row['account_name'] == retailer}),
            total_errors=sum(rule['error_count'] for rule in summaries if retailer in rule['retailers']),
        ) for retailer in dict.fromkeys(r['retailers'][0] for r in rules)],
    }


def get_seib_cross_field_rule_detail(cursor, inspection_date, product_line, rule_id, days=3):
    days = min(30, max(1, int(days)))
    result = _result(cursor, inspection_date, product_line,
                     from_date=inspection_date - timedelta(days=days - 1), rule_id=rule_id)
    rule = next((rule for rule in result['rules'] if str(rule['rule_id']) == str(rule_id)), None)
    if rule is None:
        return {'found': False}
    retailer = rule['retailers'][0]
    preview = rule.get('preview_mode', False)
    editable = [] if preview else (rule['select_fields'].split('|') if retailer == CARREFOUR
                                    else list(editable_columns(retailer)))
    targets = rule['findings']
    anomalies = build_detail_history(
        [row for row in result['rows'] if row['account_name'] == retailer],
        targets, result['source_date'], result['date_col'], days,
        date_of=lambda row, column: source_date_value(row.get(column)),
    )
    corrections = [row for row in result['corrections'] if str(row['rule_id']) == str(rule_id)]
    normal_reviews = {}
    for correction in corrections:
        payload = {key: str(correction.get(key) or '') for key in ('memo', 'reason', 'created_id', 'created_at')}
        for column in editable:
            normal_reviews[f"{correction['record_id']}_{column}"] = payload
    items = sorted({str(row['item']) for row in anomalies if _present(row.get('item'))})
    query = display_query(result['source'], result['source_date'], days, items, retailer,
                          fields=rule['select_fields'],
                          record_ids=[row['id'] for row in anomalies
                                      if retailer == CARREFOUR or not _present(row.get('item'))])
    return {
        **{key: result[key] for key in ('date', 'inspection_date', 'source_date',
                                       'offset_days', 'product_line', 'table_name', 'date_col')},
        **{key: value for key, value in rule.items() if key != 'findings'},
        'found': True, 'days': days, 'anomalies': anomalies,
        'total_anomalies': len(targets), 'total_findings': len(targets),
        'retailer_summary': {retailer: {'count': len(targets), 'review_count': 0, 'items': items}},
        'editable_columns': editable, 'readonly': preview,
        'retailer_columns': {retailer: list(table_columns(result['source'], retailer))},
        'retailer_editable_columns': {retailer: editable},
        'normal_reviews': normal_reviews, 'query': query, 'queries': {retailer: query},
        **({'record_id_query': True} if retailer == CARREFOUR else {}),
    }
