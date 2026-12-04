"""Read current NULL and cross-field correction rows for the monitoring runner."""
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from apps.common.db import dx_connection
from apps.common.params import parse_date
from apps.common.response import safe_error
from .detail import _dicts, enrich_list


CAPABILITY = 'null-crossfield-history-v1'
CORRECTION_TYPES = {'null_check', 'cross_field'}
STATUSES = {'all', 'normal', 'corrected'}
QUERY_KEYS = {'date', 'type', 'status', 'days', 'page', 'page_size'}

_LIST_SQL = """
    WITH ranked AS (
        SELECT c.id, c.correction_type, c.table_name, c.record_id, c.column_name,
               c.old_value, c.new_value, c.crawl_date, c.status, c.retailer, c.item,
               c.rule_id, c.created_at,
               ROW_NUMBER() OVER (
                   PARTITION BY
                       CASE WHEN SUBSTR(c.table_name, 1, 7) = 'public.'
                            THEN SUBSTR(c.table_name, 8) ELSE c.table_name END,
                       c.record_id,
                       CASE WHEN c.record_id IS NULL THEN c.id END,
                       c.column_name,
                       CASE WHEN c.correction_type = 'cross_field' THEN c.rule_id END
                   ORDER BY c.created_at DESC NULLS LAST, c.id DESC
               ) AS current_rank
        FROM monitoring_corrections c
        WHERE c.crawl_date = %s AND c.correction_type = %s AND c.status IS NOT NULL
          AND c.table_name <> 'hhp_retail_com'
    ), selected AS (
        SELECT id, correction_type, table_name, record_id, column_name, old_value,
               new_value, crawl_date, status, retailer, item, rule_id, created_at
        FROM ranked
        WHERE current_rank = 1 AND (%s = 'all' OR status = %s)
    ), paged AS (
        SELECT * FROM selected
        ORDER BY created_at DESC NULLS LAST, id DESC
        LIMIT %s OFFSET %s
    )
    SELECT totals.total, paged.*
    FROM (SELECT COUNT(*) AS total FROM selected) totals
    LEFT JOIN paged ON TRUE
    ORDER BY paged.created_at DESC NULLS LAST, paged.id DESC
"""


@never_cache
@require_GET
def corrections_null_crossfield(request):
    user = request.user
    if not user.is_authenticated:
        return JsonResponse({'error':'authentication_required'}, status=401)
    if not (user.is_staff or user.is_superuser or getattr(getattr(user, 'profile', None), 'can_access_dx', False)):
        return JsonResponse({'error':'dx_access_required'}, status=403)

    params = request.GET
    raw_date = params.get('date')
    target_date = parse_date(raw_date, default=None)
    kind, status = params.get('type'), params.get('status', 'all')
    try:
        page = int(params.get('page', 1))
        page_size = int(params.get('page_size', 200))
        if (not target_date or target_date.isoformat() != raw_date or kind not in CORRECTION_TYPES
                or status not in STATUSES or params.get('days', '1') != '1'
                or page < 1 or not 1 <= page_size <= 200
                or (page - 1) * page_size > 2**63 - 1
                or set(params) - QUERY_KEYS or any(len(params.getlist(key)) != 1 for key in params)):
            raise ValueError('query_scope_invalid')
    except (TypeError, ValueError):
        return JsonResponse({'error':'query_scope_invalid'}, status=400)

    try:
        with dx_connection() as (_, cursor):
            cursor.execute(_LIST_SQL, (target_date, kind, status, status, page_size, (page - 1) * page_size))
            rows = _dicts(cursor)
            total = rows[0]['total']
            items = []
            for row in rows:
                if row['id'] is None:
                    continue
                del row['created_at']
                del row['total']
                row.update(crawl_date=str(row['crawl_date']), source_available=False)
                items.append(row)
            if items:
                enrich_list(cursor, items, with_source_date=True)
        return JsonResponse({
            'success':True, 'capability':CAPABILITY, 'date':raw_date, 'type':kind, 'status':status, 'days':1,
            'page':page, 'page_size':page_size, 'total':total, 'total_pages':(total + page_size - 1) // page_size,
            'items':items,
        })
    except Exception as error:
        return safe_error(error)
