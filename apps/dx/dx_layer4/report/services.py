"""
Layer 4 보고서 Services — 보고서 데이터 조회
"""

import logging
from collections import Counter, defaultdict

from apps.common.db import dx_connection
from apps.common.inspection_dates import resolve_monitoring_date
from apps.common.seib_retail import CARREFOUR_START
from apps.common.sem_retail import SEM_TV_OBSERVATION_RETAILERS, SEM_TV_OBSERVATION_START
from apps.dx.dx_layer4.corrections.services import _current_source

logger = logging.getLogger(__name__)


_SEA_REPORT_SOURCE_TABLES = {
    'tv_retail_com': 'public.tv_retail_com',
    'public.tv_retail_com': 'public.tv_retail_com',
    'ref_retail_com': 'public.ref_retail_com',
    'public.ref_retail_com': 'public.ref_retail_com',
    'ldy_retail_com': 'public.ldy_retail_com',
    'public.ldy_retail_com': 'public.ldy_retail_com',
    'ldy_dryer_retail': 'public.ldy_dryer_retail',
    'public.ldy_dryer_retail': 'public.ldy_dryer_retail',
}
_GENERIC_RETAILER_NAMES = frozenset({'', '-', 'retail', 'unknown'})


def _needs_retailer_lookup(value):
    return str(value or '').strip().casefold() in _GENERIC_RETAILER_NAMES


def _fill_sea_retailer_names(cursor, details):
    """Backfill legacy SEA correction rows that lack a retailer name."""
    pending_by_table = {}
    for detail in details:
        table_name = str(detail.get('table_name') or '').strip().lower()
        source_table = _SEA_REPORT_SOURCE_TABLES.get(table_name)
        record_id = detail.get('record_id')
        if (
            source_table
            and record_id is not None
            and _needs_retailer_lookup(detail.get('retailer'))
        ):
            pending_by_table.setdefault(source_table, set()).add(record_id)

    for source_table, record_ids in pending_by_table.items():
        ordered_ids = sorted(record_ids, key=lambda value: str(value))
        placeholders = ', '.join(['%s'] * len(ordered_ids))
        cursor.execute(f"""
            SELECT id, account_name
            FROM {source_table}
            WHERE id IN ({placeholders})
        """, tuple(ordered_ids))
        retailer_by_id = {
            str(row[0]): str(row[1] or '').strip()
            for row in cursor.fetchall()
        }
        for detail in details:
            detail_table = str(
                detail.get('table_name') or ''
            ).strip().lower()
            if _SEA_REPORT_SOURCE_TABLES.get(detail_table) != source_table:
                continue
            if not _needs_retailer_lookup(detail.get('retailer')):
                continue
            retailer = retailer_by_id.get(str(detail.get('record_id')), '')
            detail['retailer'] = retailer


def _null_review_cell(review):
    table_name = str(review.get('table_name') or '').strip().lower()
    table_name = _SEA_REPORT_SOURCE_TABLES.get(table_name, table_name)
    return (
        table_name,
        str(review.get('record_id')),
        review.get('column_name'),
    )


def _merge_auto_null_reviews(
        auto_reviews, type_summary, reason_summary, table_summary, details,
        *, legacy=False):
    """Merge virtual daily carry-forward records into the report payload."""
    if not auto_reviews:
        return

    seen = {
        _null_review_cell(detail)
        for detail in details
        if detail.get('correction_type') == 'null_check'
        and detail.get('status') in ('normal', 'corrected')
    }
    for review in auto_reviews:
        cell = _null_review_cell(review)
        if not legacy and cell in seen:
            continue
        seen.add(cell)

        null_summary = type_summary.setdefault('null_check', {})
        null_summary['normal'] = null_summary.get('normal', 0) + 1
        original_reason = (
            '해당값정상 확인' if legacy
            else review.get('reason') or '해당값정상 확인'
        )
        auto_reason = f'{original_reason} (자동 적용)'
        reason_row = next((
            row for row in reason_summary
            if row['reason'] == auto_reason
            and row['correction_type'] == 'null_check'
        ), None)
        if reason_row is None:
            reason_row = {
                'reason': auto_reason,
                'correction_type': 'null_check',
                'count': 0,
            }
            reason_summary.append(reason_row)
        reason_row['count'] += 1

        table_name = review['table_name']
        table_null = table_summary.setdefault(
            table_name, {}
        ).setdefault('null_check', {})
        table_null['normal'] = table_null.get('normal', 0) + 1
        details.append({
            **review,
            'correction_type': 'null_check',
            'table_name': table_name,
            'column_name': review['column_name'],
            'record_id': review['record_id'],
            'old_value': None,
            'new_value': None,
            'status': 'normal',
            'memo': review.get('memo', ''),
            'reason': auto_reason,
            'original_reason': original_reason,
            'created_id': review.get('created_id', ''),
            'retailer': review.get('retailer', ''),
            'item': review.get('item', ''),
            'rule_id': None,
            'rule_name': '',
            'detail_code': '',
            'auto_applied': True,
            'original_crawl_date': review.get('original_crawl_date', ''),
            'original_created_at': review.get('original_created_at', ''),
        })


def _merge_tse_auto_null_reviews(
        auto_reviews, type_summary, reason_summary, table_summary, details):
    """Preserve the historical TSE report's count and reason semantics."""
    _merge_auto_null_reviews(
        auto_reviews, type_summary, reason_summary, table_summary, details,
        legacy=True,
    )


def _uses_new_null_review_policy(target_date):
    from apps.common.null_review_evidence import POLICY_START

    return str(target_date)[:10] >= POLICY_START.isoformat()


def _load_auto_null_reviews(cursor, target_date):
    if _uses_new_null_review_policy(target_date):
        from apps.dx.dx_layer2.null_validation.services import (
            get_auto_applied_null_reviews,
        )
        return get_auto_applied_null_reviews(cursor, target_date, review_only=True, strict=True)

    from apps.dx.dx_layer2.null_validation.services import (
        get_tse_auto_applied_null_reviews,
    )
    return get_tse_auto_applied_null_reviews(cursor, target_date)


def _sem_tv_observation_summary(target_date):
    if str(target_date)[:10] < str(SEM_TV_OBSERVATION_START):
        return None

    from apps.dx.dx_layer3.cross_field.sem_services import get_sem_cross_field_summary

    try:
        with dx_connection() as (connection, cursor):
            connection.set_session(readonly=True)
            cursor.execute("SET LOCAL statement_timeout = '8s'")
            summary = get_sem_cross_field_summary(cursor, target_date, 'sem_tv')
        checks = summary['retailer_checks']
        return {
            'source_date': summary['source_date'],
            'rule_count': sum(bool(rule.get('retailer_checks')) for rule in summary['rule_summary']),
            'retailers': [{'retailer': seller, **checks[seller]} for seller in SEM_TV_OBSERVATION_RETAILERS],
        }
    except Exception:
        logger.exception('SEM TV observation summary unavailable')
        return {'error': 'SEM TV 신규 판매처 검증 현황을 조회하지 못했습니다.'}


def _carrefour_tv_summary(target_date):
    mapping = resolve_monitoring_date(target_date, 'SEIB', 'seib_tv')
    if mapping['source_date'] < str(CARREFOUR_START):
        return None

    try:
        from apps.dx.dx_layer4.unified_inspection.seib import review_snapshot

        with dx_connection() as (connection, cursor):
            connection.set_session(isolation_level='REPEATABLE READ', readonly=True)
            cursor.execute("SET LOCAL statement_timeout = '8s'")
            return review_snapshot(cursor, mapping)
    except Exception:
        logger.exception('Carrefour TV summary unavailable')
        return {'error': 'Carrefour TV 검수 현황을 조회하지 못했습니다.'}


def _load_report_totals(cursor, target_date):
    cursor.execute("""
        SELECT correction_type, status, COUNT(*) as cnt
        FROM monitoring_corrections
        WHERE crawl_date = %s AND status IS NOT NULL AND table_name <> 'hhp_retail_com'
          AND correction_type <> 'format_check'
        GROUP BY correction_type, status
        ORDER BY correction_type, status
    """, (str(target_date),))
    type_summary = {}
    for row in cursor.fetchall():
        ct = row[0]
        if ct not in type_summary:
            type_summary[ct] = {}
        type_summary[ct][row[1]] = row[2]

    cursor.execute("""
        SELECT reason, correction_type, COUNT(*) as cnt
        FROM monitoring_corrections
        WHERE crawl_date = %s AND status = 'normal' AND table_name <> 'hhp_retail_com'
          AND correction_type <> 'format_check'
        GROUP BY reason, correction_type
        ORDER BY cnt DESC
    """, (str(target_date),))
    reason_summary = []
    for row in cursor.fetchall():
        reason_summary.append({
            'reason': row[0] or '미지정',
            'correction_type': row[1],
            'count': row[2],
        })

    cursor.execute("""
        SELECT table_name, correction_type, status, COUNT(*) as cnt
        FROM monitoring_corrections
        WHERE crawl_date = %s AND status IS NOT NULL AND table_name <> 'hhp_retail_com'
          AND correction_type <> 'format_check'
        GROUP BY table_name, correction_type, status
        ORDER BY table_name, correction_type
    """, (str(target_date),))
    table_summary = {}
    for row in cursor.fetchall():
        tn = row[0]
        if tn not in table_summary:
            table_summary[tn] = {}
        ct = row[1]
        if ct not in table_summary[tn]:
            table_summary[tn][ct] = {}
        table_summary[tn][ct][row[2]] = row[3]
    return type_summary, reason_summary, table_summary


def _group_for_daily_report(details):
    """Summarize corrections and their exact value pairs from the same report records."""
    counts = Counter()
    changes = defaultdict(Counter)
    for detail in details:
        status = detail['status']
        reason = '' if status == 'corrected' else detail.get('original_reason') or detail.get('reason') or ''
        key = (detail['correction_type'], detail['table_name'], detail['retailer'], detail['column_name'],
               status, bool(detail.get('auto_applied')), detail.get('rule_name') or detail.get('detail_code') or '',
               reason)
        counts[key] += 1
        if status == 'corrected':
            changes[key][(detail['old_value'], detail['new_value'])] += 1
    grouped = {}
    for key, count in counts.items():
        kind, table, shop, column, status, auto, rule, reason = key
        row = {
            'retailer': shop, 'column_name': column, 'status': status, 'auto_applied': auto,
            'rule_name': rule, 'reason': reason, 'count': count,
        }
        if status == 'corrected':
            row['changes'] = [
                {'old_value': old, 'new_value': new, 'count': quantity}
                for (old, new), quantity in changes[key].most_common()
            ]
        grouped.setdefault(kind, {}).setdefault(table, []).append(row)
    return grouped


def _add_format_review_totals(details, type_summary, reason_summary, table_summary):
    statuses = Counter()
    reasons = Counter()
    for row in details:
        if row['correction_type'] != 'format_check':
            continue
        status = row['status']
        statuses[status] += 1
        table_counts = table_summary.setdefault(row['table_name'], {}).setdefault('format_check', {})
        table_counts[status] = table_counts.get(status, 0) + 1
        if status == 'normal':
            reasons[row['reason'] or '미지정'] += 1
    if statuses:
        type_summary['format_check'] = dict(statuses)
        reason_summary.extend(
            {'reason': reason, 'correction_type': 'format_check', 'count': count}
            for reason, count in reasons.most_common()
        )


def get_report_data(target_date, *, compact=False):
    """보고서 데이터 조회"""
    with dx_connection() as (conn, cursor):
        cursor.execute("""
            SELECT section, expected_count, actual_count, rate, status, memo
            FROM monitoring_check_log
            WHERE crawl_date = %s AND layer = 1 AND is_del = 0 AND confirm_step = 2
            ORDER BY id
        """, (str(target_date),))
        collection_status = []
        for row in cursor.fetchall():
            if (row[0] or '').lower() in {'retail_hhp', 'hhp_retail'}:
                continue
            collection_status.append({
                'section': row[0],
                'expected': row[1] or 0,
                'actual': row[2] or 0,
                'rate': float(row[3]) if row[3] else 0,
                'status': row[4] or '',
                'memo': row[5] or '',
            })

        cursor.execute("""
            SELECT id, section, title, issue_date, symptom, cause, action,
                   resolution_status, resolution_memo
            FROM monitoring_check_log_issues
            WHERE crawl_date = %s AND is_del = 0
            ORDER BY section, id
        """, (str(target_date),))
        collection_issues = []
        for row in cursor.fetchall():
            collection_issues.append({
                'id': row[0],
                'section': row[1],
                'title': row[2],
                'issue_date': row[3] or '',
                'symptom': row[4] or '',
                'cause': row[5] or '',
                'action': row[6] or '',
                'resolution_status': row[7] or 'open',
                'resolution_memo': row[8] or '',
            })

        if compact:
            # _merge_auto_null_reviews still needs scratch totals.
            type_summary, reason_summary, table_summary = {}, [], {}
        else:
            type_summary, reason_summary, table_summary = _load_report_totals(cursor, target_date)

        # Format results come from the current day's saved decisions, including legacy
        # corrections. Reapplying an approved value does not create a review record.
        format_source, format_params, _ = _current_source(target_date)
        audit_values = 'c.old_value, c.new_value'
        if compact:
            audit_values = """CASE WHEN c.status = 'corrected' THEN c.old_value END AS old_value,
                              CASE WHEN c.status = 'corrected' THEN c.new_value END AS new_value"""
        columns = f"""c.correction_type, c.table_name, c.column_name,
                      c.record_id, {audit_values}, c.status, c.memo, c.reason,
                      c.created_id, c.retailer, c.item, c.rule_id, c.created_at"""
        cursor.execute(f"""
            WITH report_rows AS (
                SELECT {columns}
                FROM monitoring_corrections c
                WHERE c.crawl_date = %s AND c.status IN ('corrected', 'normal')
                  AND c.table_name <> 'hhp_retail_com' AND c.correction_type <> 'format_check'
                UNION ALL
                SELECT {columns}
                FROM {format_source}
                WHERE c.correction_type = 'format_check'
                  AND c.status IN ('corrected', 'normal', 'error')
            )
            SELECT c.correction_type, c.table_name, c.column_name,
                   c.record_id, c.old_value, c.new_value, c.status, c.memo,
                   c.reason, c.created_id, c.retailer, c.item,
                   c.rule_id, r.detail_name, r.detail_code
            FROM report_rows c
            LEFT JOIN monitoring_validation_rules r ON c.rule_id = r.id
            ORDER BY c.correction_type, c.table_name, c.created_at
        """, [str(target_date), *format_params])
        details = []
        for row in cursor.fetchall():
            details.append({
                'correction_type': row[0],
                'table_name': row[1],
                'column_name': row[2],
                'record_id': row[3],
                'old_value': row[4],
                'new_value': row[5],
                'status': row[6],
                'memo': row[7] or '',
                'reason': row[8] or '',
                'created_id': row[9] or '',
                'retailer': row[10] or '',
                'item': row[11] or '',
                'rule_id': row[12],
                'rule_name': row[13] or '',
                'detail_code': row[14] or '',
            })

        _fill_sea_retailer_names(cursor, details)
        if not compact:
            _add_format_review_totals(details, type_summary, reason_summary, table_summary)

        auto_null_reviews = _load_auto_null_reviews(cursor, target_date)
        _merge_auto_null_reviews(
            auto_null_reviews,
            type_summary,
            reason_summary,
            table_summary,
            details,
            legacy=not _uses_new_null_review_policy(target_date),
        )

        cursor.execute("""
            SELECT h.table_name, h.item_id,
                   m_tv.account_name as account_name,
                   m_tv.item as item
            FROM item_mst_history h
            LEFT JOIN tv_item_mst m_tv ON h.table_name = 'tv_item_mst' AND h.item_id = m_tv.id
            WHERE h.field_name = 'is_product'
              AND h.table_name = 'tv_item_mst'
              AND h.old_value = 'True' AND h.new_value = 'False'
              AND DATE(h.changed_at) = DATE(%s) + INTERVAL '1 day'
            ORDER BY h.table_name, h.changed_at
        """, (str(target_date),))
        excluded_items = []
        for row in cursor.fetchall():
            excluded_items.append({
                'category': 'TV',
                'account_name': row[2] or '',
                'item': row[3] or '',
            })

        cursor.execute("""
            SELECT k.event_name, k.category, k.product_name, k.event_date
            FROM monitoring_check_log_keywords k
            JOIN monitoring_check_log cl ON k.check_log_id = cl.id
            WHERE cl.crawl_date = %s AND cl.section = 'market_demand' AND cl.is_del = 0
            ORDER BY k.event_name, k.category, k.product_name
        """, (str(target_date),))
        missing_keywords = []
        for row in cursor.fetchall():
            missing_keywords.append({
                'event_name': row[0],
                'category': row[1],
                'product_name': row[2],
                'event_date': str(row[3]) if row[3] else '',
            })

    report = {
        'success': True,
        'date': str(target_date),
        'collection_status': collection_status,
        'collection_issues': collection_issues,
        'sem_tv_observation': _sem_tv_observation_summary(target_date),
        'carrefour_tv': _carrefour_tv_summary(target_date),
        'missing_keywords': missing_keywords,
    }
    if compact:
        from apps.common.inspection_dates import SOURCE_COUNTRY_BY_KEY
        excluded = Counter((row['category'], row['account_name']) for row in excluded_items)
        return {
            **report,
            'source_dates': {
                code: resolve_monitoring_date(target_date, code, key)['source_date']
                for key, code in SOURCE_COUNTRY_BY_KEY.items() if key.endswith('_tv')
            },
            'grouped_details': _group_for_daily_report(details),
            'excluded_items': [{'category': cat, 'account_name': shop, 'count': count}
                               for (cat, shop), count in excluded.items()],
        }

    grouped_details = {}
    for d in details:
        ct = d['correction_type']
        tn = d['table_name']
        if ct not in grouped_details:
            grouped_details[ct] = {}
        if tn not in grouped_details[ct]:
            grouped_details[ct][tn] = []
        grouped_details[ct][tn].append(d)

    return {
        **report,
        'type_summary': type_summary,
        'reason_summary': reason_summary,
        'table_summary': table_summary,
        'details': details,
        'grouped_details': grouped_details,
        'excluded_items': excluded_items,
    }
