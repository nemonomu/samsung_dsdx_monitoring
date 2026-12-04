"""SEIB receipt checks, with independent retailer batches and deadlines."""
from apps.common.inspection_dates import resolve_monitoring_date
from apps.common.dryer_onboarding import decorate_row
from apps.common.seib_retail import (
    CARREFOUR, CARREFOUR_START, CARREFOUR_OBSERVATION_START, CARREFOUR_OBSERVATION_END,
    SEIB_MONITORING_SOURCES, active_retailers, carrefour_observation_day,
    collection_phase, collection_window, is_eci_appliance_preview, latest_scope,
)

_PRIORITY = {'OK': 0, 'PENDING': 1, 'COLLECTING': 2, 'CRITICAL': 3}


def _status(rows, fallback):
    return max((r['status'] for r in rows), key=_PRIORITY.get, default=fallback)


def get_layer1_stats(cursor, target_date, now=None):
    phase = collection_phase(target_date, now)
    fallback = 'PENDING' if phase == 'pending' else 'COLLECTING' if phase == 'collecting' else 'OK'
    categories, failed = [], []
    for key, source in SEIB_MONITORING_SOURCES.items():
        mapping = resolve_monitoring_date(target_date, 'SEIB', key)
        retailers = []
        for name in active_retailers(source, mapping['source_date'], include_preview=True):
            preview = is_eci_appliance_preview(key, name, mapping['source_date'])
            cte, scope, params = latest_scope(source, mapping['source_date'], mapping['source_date'],
                                              name, include_preview=preview)
            cursor.execute(f'{cte} SELECT COUNT(*), COUNT(source.main_rank), COUNT(source.bsr_rank), MAX(source.batch_id) {scope}', params)
            total, main, bsr, batch = cursor.fetchone()
            if name == CARREFOUR:
                row_phase = 'complete' if total else 'pending'
            else:
                row_phase = collection_phase(target_date, now, source=source, retailer=name)
            if preview and not total:
                continue
            status = ('PENDING' if row_phase == 'pending' else 'COLLECTING' if row_phase == 'collecting'
                      else 'OK' if total else 'CRITICAL')
            row = decorate_row(dict(retailer=name, actual=total, count=total, raw_count=total,
                       main_count=main, bsr_count=bsr, batch_id=batch, expected=None,
                       collection_phase=row_phase, status=status, status_basis='historical_volume'),
                       'SEIB', key, mapping['source_date'])
            if name == 'ECI':
                start, end = collection_window(source, name)
                row['collection_window'] = f'KST {start:%H:%M}~{end:%H:%M}'
            if name == CARREFOUR:
                observation_day = carrefour_observation_day(mapping['source_date'])
                row.update(collection_window='운영 수집 일정 미확정',
                           active_from=str(CARREFOUR_START), bsr_applicable=True)
                if observation_day:
                    row.update(observation_start=str(CARREFOUR_OBSERVATION_START),
                               observation_end=str(CARREFOUR_OBSERVATION_END),
                               fixed_observation_day=observation_day)
            if preview:
                row.update(preview_mode=True, exclude_from_total=True, status='OK',
                           collection_window='테스트 적재 · 운영 집계 제외')
            retailers.append(row)
            if row['status'] == 'CRITICAL':
                failed.append(dict(source=source['display_name'] + f' ({name})',
                                   error_type='수집 데이터 없음', expected=None, actual=0,
                                   timestamp=mapping['source_date']))
        operating = [r for r in retailers if not r.get('exclude_from_total')]
        total = sum(r['raw_count'] for r in operating)
        categories.append(dict(name=source['category'], category=source['category'], product_line=key,
                               table_name=source['table_name'], actual=total, total=total,
                               main_count=sum(r['main_count'] for r in operating),
                               bsr_count=sum(r['bsr_count'] for r in operating), expected=None,
                               status=_status([r for r in operating if r['retailer'] != CARREFOUR
                                               or r['actual']], fallback),
                               retailers=retailers, **mapping))
    return {'check': dict(name='SEIB Retail', description='스페인 Retail TV/REF/LDY/LDY_DRYER 당일 수집',
                          check_type='seib_retail', country='SEIB', status=_status(categories, fallback), phase=phase,
                          collection_window='KST 01:00~04:00 (MediaMarkt)', expected=None,
                          actual=sum(c['actual'] for c in categories), total=sum(c['total'] for c in categories),
                          categories=categories, inspection_date=str(target_date), source_date=str(target_date),
                          offset_days=0, source_keys=list(SEIB_MONITORING_SOURCES)), 'failed_items': failed}
