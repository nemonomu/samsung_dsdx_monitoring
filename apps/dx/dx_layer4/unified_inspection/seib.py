"""Read the Carrefour TV checks for an inspection date."""

from datetime import date

from apps.common.seib_retail import (
    CARREFOUR, CARREFOUR_START, SEIB_MONITORING_SOURCES, carrefour_observation_day,
)
from apps.dx.dx_layer2.format_validation.services import get_format_stats
from apps.dx.dx_layer2.seib_duplicate_validation import duplicate_detail
from apps.dx.dx_layer2.seib_null_validation import append_null_stats
from apps.dx.dx_layer3.cross_field.seib_services import get_seib_cross_field_summary
from apps.dx.dx_layer3.field_missing.services import field_missing_detection
from apps.dx.dx_layer4.corrections.services import saved_review_counts


def review_snapshot(cursor, mapping):
    result = {**mapping, 'read_only': True, 'active_from': str(CARREFOUR_START),
              'observation_day': carrefour_observation_day(mapping['source_date']), 'retailers': []}
    if mapping['source_date'] < result['active_from']:
        return result

    inspection_day = date.fromisoformat(mapping['inspection_date'])
    source_day = date.fromisoformat(mapping['source_date'])
    source = SEIB_MONITORING_SOURCES['seib_tv']
    section = source['section_code']
    validation = {'tables': []}
    append_null_stats(cursor, inspection_day, validation, section,
                      review_filter=lambda _table, retailer=None: retailer in (None, CARREFOUR))
    null = next(row for table in validation['tables'] for row in table['retailers']
                if row['retailer'] == CARREFOUR)
    collected = null['total']
    labels = {'null_check': 'NULL 검증', 'format_check': '형식검증', 'duplicate_check': '중복검증',
              'cross_field': '크로스필드', 'field_missing': '필드 누락'}
    pending = dict.fromkeys(labels)
    format_reviews = None
    if collected:
        pending['null_check'] = null['total_null_count']
        format_stats, _ = get_format_stats(cursor, inspection_day, category=section)
        format_row = next((row for table in format_stats['tables'] if table['table'] == section
                           for row in table['retailers'] if row['retailer'] == CARREFOUR), {})
        format_reviews = format_row.get('format_review_counts')
        if format_row.get('total'):
            pending['format_check'] = max(0, format_row['issue_count'] - (format_reviews or {}).get('error', 0))
        duplicate = duplicate_detail(cursor, inspection_day, section, CARREFOUR, page_size=1)
        pending['duplicate_check'] = duplicate['results']['total_groups']
        summary = get_seib_cross_field_summary(cursor, inspection_day, 'seib_tv')
        cross = next((row for row in summary['retailers'] if row['retailer'] == CARREFOUR), {})
        if cross.get('total_checked'):
            pending['cross_field'] = cross['total_errors']
        missing = field_missing_detection(
            cursor, source_day, 'seib_tv', CARREFOUR, {}, inspection_date=inspection_day,
        )['summary']
        if missing['status'] != 'PENDING':
            pending['field_missing'] = missing['total_missing_cases']

    saved = saved_review_counts(cursor, mapping['inspection_date'], source['table_name'], (CARREFOUR,))
    normal = {check: saved.get((CARREFOUR.lower(), check, 'normal'), 0) for check in labels}
    normal['null_check'] = null.get('reviewed_null_count', normal['null_check'])
    if format_reviews is not None:
        normal['format_check'] = format_reviews.get('registered_normal', 0) + format_reviews.get('legacy_normal', 0)
    checks = [{
        'type': check, 'label': label, 'pending': pending[check],
        'normal': normal[check],
        'corrected': saved.get((CARREFOUR.lower(), check, 'corrected'), 0),
    } for check, label in labels.items()]
    result['retailers'].append({'name': CARREFOUR, 'collected': collected, 'checks': checks})
    return result
