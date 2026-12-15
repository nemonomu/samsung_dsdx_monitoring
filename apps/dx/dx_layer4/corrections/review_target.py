"""Exact-row API for DX review automation, using the same writers as the dashboard."""
from datetime import date, datetime, timedelta, timezone
import json

from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods

from apps.common.db import dx_connection
from apps.common.response import safe_error
from apps.dx.dx_layer1.column_statistics.dates import day_sql
from apps.dx.dx_layer2.data_edit import services as layer2
from apps.dx.dx_layer2.null_validation import services as null_review
from apps.dx.dx_layer3.data_edit import services as layer3
from .detail import IDENTIFIER, _dicts, _sources

KINDS = {'null': 'null_check', 'format': 'format_check', 'crossfield': 'cross_field'}
HISTORY_LIMIT = 200
NULL_REASONS = {'normal': '해당값정상 확인', 'exclude': '수집 대상 제품 아님',
                'absent': '상품페이지 내 항목 부재', 'page_missing': '상품페이지 없음'}
IDENTITY = ('data_date', 'retailer', 'item', 'product_url', 'title', 'value')


def _error(code, status):
    return JsonResponse({'success': False, 'error': code}, status=status)


def _date(value):
    return date.fromisoformat(value).isoformat() == value


def _target(data):
    kind, table, field = (data[key] for key in ('kind', 'table_name', 'field'))
    if kind not in KINDS or not IDENTIFIER.fullmatch(field):
        raise ValueError
    source = _sources()[table.removeprefix('public.')]
    canonical = source['table_name']
    allowlist = layer3.VALID_TABLES_UPDATE if kind == 'crossfield' else layer2.VALID_TABLES_UPDATE
    if (table not in allowlist and canonical not in allowlist
            or not all(IDENTIFIER.fullmatch(part) for part in canonical.split('.'))):
        raise ValueError
    row_id = int(data['record_id'])
    if isinstance(data['record_id'], bool) or str(row_id) != str(data['record_id']) or row_id < 1:
        raise ValueError
    return kind, table, field, source, row_id


def _row(cursor, source, row_id, field, *, lock=False):
    # The table comes from the retail registry and the field must be an actual
    # source column; the latter is read through JSON to keep it a parameter.
    query = f"""SELECT {day_sql(source)}, source.account_name,
                  source.item, source.product_url, source.retailer_sku_name,
                  to_jsonb(source) ->> %s, jsonb_exists(to_jsonb(source), %s)
                FROM {source['table_name']} source WHERE source.id = %s"""
    if lock:
        query += ' FOR UPDATE OF source'
    cursor.execute(query, (field, field, row_id))
    row = cursor.fetchone()
    return dict(zip(IDENTITY, row[:-1])) if row and row[-1] else None


def _changes(data, kind):
    action, memo = data['action'], data['memo']
    if kind == 'null' and data['expected']['value'] not in (None, '', 'NULL'):
        raise ValueError
    if not isinstance(memo, str) or not memo.strip():
        raise ValueError
    if action == 'correct':
        value = data['new_value']
        if not isinstance(value, str) or not value.strip():
            raise ValueError
        reason = ''
    elif kind == 'null' and action in NULL_REASONS:
        value, reason = None, NULL_REASONS[action]
    elif kind in ('format', 'crossfield') and action == 'match':
        value, reason = None, data.get('reason', '')
        services = layer3 if kind == 'crossfield' else layer2
        if not isinstance(reason, str) or (kind == 'crossfield' and not reason.strip()):
            raise ValueError
        if reason and reason not in {item['text'] for item in services.get_review_reasons(KINDS[kind])['reasons']}:
            raise ValueError
    else:
        raise ValueError
    rule_id = data.get('rule_id')
    if kind == 'crossfield' and (type(rule_id) is not int or rule_id < 1):
        raise ValueError
    return action, memo, value, reason, rule_id



def _history(cursor, kind, source, row_id, field, day):
    table = source['table_name']
    variants = (table, table.removeprefix('public.'), 'public.' + table) if '.' not in table else (
        table, table.removeprefix('public.'),
    )
    cursor.execute("""SELECT id, old_value, new_value, status, reason, memo, created_id, rule_id
                      FROM monitoring_corrections
                      WHERE table_name IN %s AND record_id = %s AND column_name = %s
                        AND correction_type = %s AND crawl_date = %s
                      ORDER BY id DESC LIMIT %s""",
                   (variants, row_id, field, KINDS[kind], day, HISTORY_LIMIT + 1))
    return _dicts(cursor)

@never_cache
@ensure_csrf_cookie
@require_http_methods(['GET', 'POST'])
def review_target(request):
    if not request.user.is_authenticated:
        return _error('authentication_required', 403)
    write = request.method == 'POST'
    try:
        data = json.loads(request.body) if write else request.GET
        if not write and not data:
            return JsonResponse({'success': True, 'actor': request.user.username, 'version': 1})
        kind, table, field, source, row_id = _target(data)
        day = data['inspection_date']
        if not _date(day):
            raise ValueError
        if write:
            expected = data['expected']
            if (not isinstance(expected, dict) or set(expected) != set(IDENTITY)
                    or any(v is not None and not isinstance(v, str) for v in expected.values())
                    or not expected['product_url'] or not expected['title'] or not _date(expected['data_date'])
                    or day != datetime.now(timezone(timedelta(hours=9))).date().isoformat()
                    or expected['data_date'] > day):
                raise ValueError
            action, memo, value, reason, rule_id = _changes(data, kind)
    except (AttributeError, KeyError, TypeError, ValueError):
        return _error('invalid_review_target', 400)

    try:
        with dx_connection() as (conn, cursor):
            row = _row(cursor, source, row_id, field, lock=write)
            if row is None:
                return _error('review_target_unavailable', 404)
            if not write:
                history = _history(cursor, kind, source, row_id, field, day)
                if len(history) > HISTORY_LIMIT:
                    return _error('review_history_incomplete', 409)
                return JsonResponse({'success': True, 'record_id': row_id, 'row': row, 'history': history})
            if row != expected:
                return _error('review_target_changed', 409)

            username = request.user.username
            correction = KINDS[kind]
            if kind == 'crossfield':
                if action == 'correct':
                    result = layer3.update_cell_value(cursor, conn, table, row_id, field, value,
                                                      day, correction, username, memo, rule_id, commit=False)
                else:
                    result = layer3.save_review(cursor, conn, table, row_id, field, 'normal',
                                                memo, reason, day, correction, username, rule_id, commit=False)
            elif action == 'correct':
                result = layer2.update_cell_value(cursor, conn, table, row_id, field, value,
                                                  day, kind, username, memo, rollback_on_error=False)
            else:
                result = null_review.save_null_review(cursor, conn, table, row_id, field, 'normal',
                                                      memo, reason, day, kind, username, commit=False)
            if result.get('success') is not True:
                conn.rollback()
                status = result.get('status_code', result.get('status'))
                return JsonResponse(result, status=status if type(status) is int else 400)
            conn.commit()
            return JsonResponse(result)
    except Exception as error:
        return safe_error(error)
