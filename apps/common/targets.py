"""
모니터링 대상 설정 로드
DB에서 모니터링 타겟 목록을 읽어옴
"""

from datetime import timedelta
from apps.common.db import get_ds_connection

# 캐시된 데이터
_targets_cache = None


def format_time(time_value):
    """TIME 값을 HH:MM 형식 문자열로 변환"""
    if time_value is None:
        return '00:00'

    # timedelta인 경우 (MySQL TIME 타입)
    if isinstance(time_value, timedelta):
        total_seconds = int(time_value.total_seconds())
        hours = total_seconds // 3600
        minutes = (total_seconds % 3600) // 60
        return f'{hours:02d}:{minutes:02d}'

    # datetime.time인 경우
    if hasattr(time_value, 'strftime'):
        return time_value.strftime('%H:%M')

    # 문자열인 경우
    time_str = str(time_value)
    # HH:MM:SS 형식에서 HH:MM만 추출
    parts = time_str.split(':')
    if len(parts) >= 2:
        return f'{int(parts[0]):02d}:{int(parts[1]):02d}'

    return time_str


def _load_targets(columns, time_columns):
    targets = []
    try:
        conn = get_ds_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            SELECT {columns}
            FROM ssd_crawl_db.ds_monitoring_targets
            WHERE is_active = TRUE
            ORDER BY sort_order
        """)
        for row in cursor.fetchall():
            targets.append(tuple(
                format_time(value) if index in time_columns else value
                for index, value in enumerate(row)
            ))
        cursor.close()
        conn.close()
    except Exception as e:
        print(f"Error loading monitoring targets from DB: {e}")
    return targets


def load_monitoring_targets():
    """활성 모니터링 대상과 한국 시각을 조회한다."""
    return _load_targets(
        'table_name, retailer, region, korea_time, country, mall_name', (3,),
    )


def load_monitoring_targets_with_local_time():
    """한국 시각과 현지 시각을 함께 조회한다."""
    return _load_targets(
        'table_name, retailer, region, korea_time, local_time, country, mall_name', (3, 4),
    )


def load_monitoring_targets_with_instance():
    """활성 모니터링 대상의 인스턴스와 스케줄을 함께 조회한다."""
    return _load_targets(
        'table_name, retailer, region, korea_time, country, mall_name, instance_id, schedule_name', (3,),
    )


def get_retailer_map():
    """
    country_mall_name -> retailer 매핑 딕셔너리 반환
    파일서버 조회용 (파일명에서 리테일러 찾기)

    예: 'de_amazon' -> 'Amazon_DE', 'de_mediamarkt' -> 'MediaMarkt'
    """
    targets = load_monitoring_targets()
    retailer_map = {}

    for table_name, retailer, region, korea_time, country, mall_name in targets:
        key = f"{country}_{mall_name}"
        retailer_map[key] = retailer

    return retailer_map


def reload_targets():
    """캐시 초기화 후 다시 로드"""
    global _targets_cache
    _targets_cache = None
    return load_monitoring_targets()


def get_report_targets():
    """
    Report용 모니터링 대상 목록 반환

    Returns:
        list of tuples: (table_name, retailer_display, country, mall_name)
        retailer_display는 소문자로 변환 (예: 'amazon_usa', 'bestbuy')
    """
    targets = load_monitoring_targets()
    report_targets = []

    for table_name, retailer, region, korea_time, country, mall_name in targets:
        # retailer_display 생성: retailer를 소문자로
        retailer_display = retailer.lower().replace('_', '_')
        report_targets.append((table_name, retailer_display, country, mall_name))

    return report_targets


def load_ec2_instances():
    """
    EC2 인스턴스별 리테일러 그룹핑

    Returns:
        dict: { key: { 'instance_id': str, 'region': str, 'retailers': [str, ...], 'is_aws': bool } }
        key는 리테일러명 기반 (instance_id 미노출)
    """
    # instance_id 기준으로 먼저 그룹핑
    by_instance = {}

    try:
        conn = get_ds_connection()
        cursor = conn.cursor()

        query = """
            SELECT instance_id, instance_region, retailer, region
            FROM ssd_crawl_db.ds_monitoring_targets
            WHERE is_active = 1 AND is_del = 0
            ORDER BY sort_order
        """
        cursor.execute(query)
        rows = cursor.fetchall()

        for row in rows:
            instance_id = row[0]
            instance_region = row[1]
            retailer = row[2]
            region_name = row[3]

            if instance_id:
                if instance_id not in by_instance:
                    by_instance[instance_id] = {
                        'instance_id': instance_id,
                        'region': instance_region,
                        'region_name': region_name,
                        'retailers': [],
                        'is_aws': True,
                    }
                by_instance[instance_id]['retailers'].append(retailer)
            else:
                placeholder = f'_noaws_{retailer}'
                by_instance[placeholder] = {
                    'instance_id': None,
                    'region': None,
                    'region_name': region_name,
                    'retailers': [retailer],
                    'is_aws': False,
                }

        cursor.close()
        conn.close()

    except Exception as e:
        print(f"Error loading EC2 instances from DB: {e}")

    # 리테일러명 기반 키로 변환 (instance_id 노출 방지)
    instances = {}
    for info in by_instance.values():
        key = '_'.join(info['retailers'])
        instances[key] = info

    return instances
