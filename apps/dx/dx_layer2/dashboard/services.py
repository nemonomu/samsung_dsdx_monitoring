"""
Layer 2 Dashboard: 비즈니스 로직
- get_layer_stats: 각 메뉴 서비스의 stats 함수를 호출하는 오케스트레이터
- get_retailer_detail: 리테일러별 상세 오류 데이터
"""

from datetime import datetime
from apps.common.retail_columns import validate_field
from apps.common.retail_validation import get_tv_validation_condition
from apps.dx.dx_layer2.common.context import get_status
from apps.dx.dx_layer2.null_validation.services import (
    get_null_stats,
    get_non_product_exclusion_condition,
)
from apps.dx.dx_layer2.format_validation.services import (
    get_format_stats, get_tv_format_errors,
    validate_tv_field,
)
from apps.dx.dx_layer2.anomaly_validation.services import get_anomaly_stats


# ── 화이트리스트 상수 ──────────────────────────────────────────
VALID_TABLES_RETAILER = {'TV Retail'}
NULL_REVIEW_TABLES = {
    'TV Retail': 'tv_retail',
    'tv_retail': 'tv_retail',
    'sea_ref_retail': 'sea_ref_retail',
    'sea_ldy_retail': 'sea_ldy_retail',
    'sea_ldy_dryer_retail': 'sea_ldy_dryer_retail',
    'sem_ldy_dryer_retail': 'sem_ldy_dryer_retail',
    'seg_ldy_dryer_retail': 'seg_ldy_dryer_retail',
    'seib_ldy_dryer_retail': 'seib_ldy_dryer_retail',
    'seuk_ldy_dryer_retail': 'seuk_ldy_dryer_retail',
    **{
        f'{country}_{product}_retail': f'{country}_{product}_retail'
        for country in ('seda', 'sem', 'siel', 'tse', 'seg', 'seib', 'seuk')
        for product in ('tv', 'ref', 'ldy')
    },
}


def supports_null_auto_detail(validation_type, table_name, target_date):
    """Allow only configured retail sections under the new NULL policy."""
    if validation_type != 'null' or table_name not in NULL_REVIEW_TABLES:
        return False
    from apps.common.null_review_evidence import uses_new_policy

    table_code = NULL_REVIEW_TABLES[table_name]
    country = 'SEA' if table_code == 'tv_retail' else table_code.split('_')[0].upper()
    return uses_new_policy(target_date, country)


# ══════════════════════════════════════════════════════════════
# 메인 서비스 함수
# ══════════════════════════════════════════════════════════════

def get_layer_stats(cursor, target_date, section='', category=None):
    """
    Layer 2 통계 — 각 메뉴 서비스의 stats 함수를 호출하여 집계.
    cursor와 target_date만 받으며, HTTP 의존성 없음.
    """
    results = {
        'timestamp': datetime.now().isoformat(),
        'date': str(target_date),
        'layer': 2,
        'name': '형식/NULL 검수',
        'validation_types': [],
        'summary': {
            'total_issues': 0,
            'null_issues': 0,
            'format_issues': 0,
            'duplicate_issues': 0,
            'overall_status': 'OK'
        }
    }

    allowed_sections = {
        '', 'null_validation', 'format_validation', 'anomaly_validation',
    }
    if section not in allowed_sections:
        raise ValueError(f'허용되지 않은 Layer2 검증 영역: {section}')
    if category:
        results['scoped_table'] = category

    total_null_issues = 0
    total_format_issues = 0
    total_anomaly_issues = 0

    # 섹션 화면과 대시보드의 분할 요청은 필요한 검증만 실행한다. 하나의
    # 느린 검증이 나머지 두 검증까지 프록시 타임아웃으로 막지 않게 한다.
    if section in ('', 'null_validation'):
        null_validation, total_null_issues = get_null_stats(
            cursor,
            target_date,
            **({'category': category} if category else {}),
        )
        # Full automatic-review details belong to the report, not dashboard counts.
        null_validation = dict(null_validation)
        null_validation.pop('auto_null_reviews', None)
        results['validation_types'].append(null_validation)

    if section in ('', 'format_validation'):
        format_validation, total_format_issues = get_format_stats(
            cursor, target_date, **({'category': category} if category else {})
        )
        results['validation_types'].append(format_validation)

    if section in ('', 'anomaly_validation'):
        anomaly_validation, total_anomaly_issues = (
            get_anomaly_stats(
                cursor,
                target_date,
                **({'category': category} if category else {}),
            )
        )
        results['validation_types'].append(anomaly_validation)

    # Summary 계산
    total_issues = total_null_issues + total_format_issues + total_anomaly_issues
    results['summary'] = {
        'total_issues': total_issues,
        'null_issues': total_null_issues,
        'format_issues': total_format_issues,
        'duplicate_issues': total_anomaly_issues,
        'overall_status': ('ERROR' if any(item.get('status') == 'ERROR'
                                        for item in results['validation_types'])
                           else 'OK' if total_issues == 0 else 'CRITICAL')
    }

    if any(item.get('type') in ('null', 'duplicate') and item.get('status') == 'ERROR'
           for item in results['validation_types']):
        results['summary']['partial'] = True

    return results


def get_retailer_detail(cursor, validation_type, table_name, retailer, target_date):
    """
    리테일러별 상세 오류 데이터 조회. dict 반환 (HTTP 의존성 없음).
    """
    results = {
        'type': validation_type,
        'table': table_name,
        'retailer': retailer,
        'date': str(target_date),
        'records': [],
        'total': 0
    }

    if supports_null_auto_detail(validation_type, table_name, target_date):
        table_code = NULL_REVIEW_TABLES[table_name]
        validation, _total_issues = get_null_stats(
            cursor, target_date, include_youtube=False, category=table_code,
        )
        if validation.get('status') == 'ERROR':
            results['error'] = 'NULL 조회가 완료되지 않았습니다.'
            return results
        for table in validation.get('tables', []):
            if table.get('table') != table_code:
                continue
            for row in table.get('retailers', []):
                if str(row.get('retailer') or '').strip().casefold() != str(retailer).strip().casefold():
                    continue
                field_counts = dict(row.get('fields_detail') or {})
                results.update({
                    'field_counts': field_counts,
                    'raw_fields_detail': dict(row.get('raw_fields_detail') or {}),
                    'reviewed_fields_detail': dict(row.get('reviewed_fields_detail') or {}),
                    'manual_reviewed_fields_detail': dict(row.get('manual_reviewed_fields_detail') or {}),
                    'auto_reviewed_fields_detail': dict(row.get('auto_reviewed_fields_detail') or {}),
                    'raw_null_count': row.get('raw_null_count', 0),
                    'reviewed_null_count': row.get('reviewed_null_count', 0),
                    'manual_reviewed_count': row.get('manual_reviewed_count', 0),
                    'auto_reviewed_count': row.get('auto_reviewed_count', 0),
                    'supports_null_auto_review': row.get('supports_null_auto_review', False),
                    'total': row.get('total_null_count', sum(field_counts.values())),
                    'total_records': row.get('total', 0),
                })
                return results
        results['error'] = '조회 가능한 NULL 검수 리테일러를 찾을 수 없습니다.'
        return results

    # 테이블명 및 날짜 필드 결정
    if table_name == 'TV Retail':
        db_table = 'tv_retail_com'
        date_field = 'crawl_datetime'
        null_fields = ['item', 'screen_size', 'final_sku_price', 'retailer_sku_name',
                      'count_of_reviews', 'star_rating', 'count_of_star_ratings']
    elif False:
        db_table = 'hhp_retail_com'
        date_field = 'crawl_strdatetime'
        null_fields = ['item', 'final_sku_price', 'retailer_sku_name',
                      'count_of_reviews', 'star_rating', 'count_of_star_ratings']
    else:
        results['error'] = '잘못된 테이블 파라미터'
        return results

    if validation_type == 'null':
        # NULL 검증 상세 - 필수값 NULL인 레코드 조회
        null_conditions = ' OR '.join([f"({f} IS NULL OR {f} = '')" for f in null_fields])

        cursor.execute(f"""
            SELECT id, item, {date_field}, product_url,
                   {', '.join([f"CASE WHEN {f} IS NULL OR {f} = '' THEN 1 ELSE 0 END as null_{f}" for f in null_fields])}
            FROM {db_table}
            WHERE DATE({date_field}::timestamp) = %s
              AND account_name = %s
              AND {get_tv_validation_condition()}
              AND {get_non_product_exclusion_condition(db_table)}
              AND ({null_conditions})
            ORDER BY id
        """, (target_date, retailer))

        rows = cursor.fetchall()

        for row in rows:
            record_id = row[0]
            item = row[1]
            crawl_dt = row[2]
            product_url = row[3]

            # NULL인 필드들 찾기
            null_field_list = []
            for i, field in enumerate(null_fields):
                if row[4 + i] == 1:
                    null_field_list.append(field)

            results['records'].append({
                'id': record_id,
                'item': item,
                'product_url': product_url,
                'null_fields': null_field_list,
                'collected_at': str(crawl_dt) if crawl_dt else None
            })

        # 총 개수 조회
        cursor.execute(f"""
            SELECT COUNT(*)
            FROM {db_table}
            WHERE DATE({date_field}::timestamp) = %s
              AND account_name = %s
              AND {get_tv_validation_condition()}
              AND {get_non_product_exclusion_condition(db_table)}
              AND ({null_conditions})
        """, (target_date, retailer))
        results['total'] = cursor.fetchone()[0]

    elif validation_type == 'format':
        from apps.dx.dx_layer2.format_validation import review_service, services as format_service
        if table_name == 'TV Retail' and review_service.has_scope(
                review_service.load_scopes(), 'tv_retail', retailer, target_date):
            detail = format_service.get_format_detail(cursor, target_date, 'tv_retail', retailer, 1)
            results['records'] = [dict(row, collected_at=row.get('crawl_datetime'),
                errors=[{'field': field, 'value': row.get(field),
                         'error': row.get('error_details', {}).get(field, {}).get('reason', '')}
                        for field in row['error_fields']]) for row in detail['results']]
            results['total'] = len(results['records'])
            results['field_counts'] = detail['field_counts']
            return results
        # 형식 검증 상세 - TV와 HHP에 맞는 형식 오류 조회
        if table_name == 'TV Retail':
            format_errors = get_tv_format_errors(cursor, db_table, date_field, target_date, retailer)
        else:
            format_errors = get_hhp_format_errors(cursor, db_table, date_field, target_date, retailer)

        results['records'] = format_errors
        results['total'] = len(format_errors)

    elif validation_type == 'anomaly':
        # 이상치 검증 상세 - 중복 레코드 조회
        cursor.execute(f"""
            SELECT item, COUNT(*) as cnt
            FROM {db_table}
            WHERE DATE({date_field}::timestamp) = %s
              AND account_name = %s
              AND {get_tv_validation_condition()}
            GROUP BY item
            HAVING COUNT(*) > 1
            ORDER BY cnt DESC
        """, (target_date, retailer))

        rows = cursor.fetchall()
        for row in rows:
            results['records'].append({
                'id': '-',
                'item': row[0],
                'duplicate_type': f'중복 {row[1]}건',
                'collected_at': str(target_date)
            })

        results['total'] = len(rows)

    return results
