"""
Market Competitor / Event 공통 유틸리티
- 분기 계산
- 경쟁사 배치 조회
- 경쟁사 수집 현황 집계
"""


def get_quarter_info(target_date):
    """분기 시작/종료일, 분기명 반환"""
    target_month = target_date.month
    target_year = target_date.year

    if target_month <= 3:
        quarter_start = f"{target_year}-01-01"
        quarter_end = f"{target_year}-03-31"
        quarter_name = "Q1"
    elif target_month <= 6:
        quarter_start = f"{target_year}-04-01"
        quarter_end = f"{target_year}-06-30"
        quarter_name = "Q2"
    elif target_month <= 9:
        quarter_start = f"{target_year}-07-01"
        quarter_end = f"{target_year}-09-30"
        quarter_name = "Q3"
    else:
        quarter_start = f"{target_year}-10-01"
        quarter_end = f"{target_year}-12-31"
        quarter_name = "Q4"

    return {
        'quarter_start': quarter_start,
        'quarter_end': quarter_end,
        'quarter_name': quarter_name,
    }


def get_competitor_batch(cursor, quarter_start, quarter_end):
    """해당 분기 최신 batch_id 조회 → (batch_id, last_run)"""
    cursor.execute("""
        SELECT batch_id, MAX(created_at) as last_run
        FROM market_comp_product
        WHERE batch_id IS NOT NULL
          AND created_at >= %s AND created_at < %s::date + INTERVAL '1 day'
        GROUP BY batch_id
        ORDER BY last_run DESC
        LIMIT 1
    """, (quarter_start, quarter_end))
    row = cursor.fetchone()
    if row:
        return row[0], row[1]
    return None, None


def _coverage_status(is_target_date, expected, combo_rate):
    if not is_target_date or expected == 0:
        return 'PENDING'
    if combo_rate >= 100:
        return 'OK'
    if combo_rate >= 90:
        return 'WARNING'
    return 'CRITICAL'


def _collection_rate(collected, expected):
    if expected > 0:
        return round(collected / expected * 100, 1)
    return 0 if collected == 0 else 100


def summarize_competitor_coverage(
        collected_counts, expected_counts, coverage, is_target_date,
        check_type, source_name, *, missing_count_key):
    categories = []
    failed_items = []
    for category in ('TV', 'HHP'):
        collected = collected_counts.get(category, 0)
        expected = expected_counts.get(category, 0)
        keyword_coverage = coverage.get(category, {})
        combo_rate = keyword_coverage.get('combo_rate', 100)
        status = _coverage_status(is_target_date, expected, combo_rate)
        categories.append({
            'category': category,
            'collected': collected,
            'expected': expected,
            'rate': _collection_rate(collected, expected),
            'status': status,
            'keyword_coverage': keyword_coverage,
        })
        if status in ('WARNING', 'CRITICAL'):
            failed_items.append({
                'source': f'{source_name} - {category}',
                'error_type': '커버리지 미달' if status == 'CRITICAL' else '주의',
                'expected': expected,
                'actual': collected,
                'timestamp': f'커버리지 {combo_rate}%',
                'status': status,
                'combo_rate': combo_rate,
            })

    collected = sum(category['collected'] for category in categories)
    expected = sum(category['expected'] for category in categories)
    combo_expected = sum(entry.get('combo_expected', 0) for entry in coverage.values())
    combo_collected = sum(entry.get('combo_collected', 0) for entry in coverage.values())
    combo_rate = round(combo_collected / combo_expected * 100, 1) if combo_expected > 0 else 100
    ok_count = sum(category['status'] == 'OK' for category in categories)
    return {
        'description': f'{ok_count}/{len(categories)} 카테고리 정상' if is_target_date else '분석대상일 아님',
        'actual': collected,
        'expected': expected,
        'rate': _collection_rate(collected, expected),
        'status': _coverage_status(is_target_date, combo_expected, combo_rate),
        'check_type': check_type,
        'categories': categories,
    }, {
        'total_combo_expected': combo_expected,
        'total_combo_collected': combo_collected,
        'total_combo_rate': combo_rate,
        'total_missing': sum(entry.get(missing_count_key, 0) for entry in coverage.values()),
    }, failed_items
