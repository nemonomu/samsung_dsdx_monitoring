"""
Layer 4 마감기록 Services — 검수 이력 조회, 메모 수정
"""

from datetime import datetime
from apps.common.db import dx_connection, dx_table
from apps.common.dx_check_history import append_history, record_history

CHECK_LOG = dx_table('monitoring_check_log')
CHECK_DETAILS = dx_table('monitoring_check_log_detail')
CHECK_KEYWORDS = dx_table('monitoring_check_log_keywords')


def _get_target_sections(date_str):
    """해당 날짜의 검증 대상 섹션 수 계산 (스케줄 DB 기반)"""
    from datetime import date as date_cls
    from apps.common.dx_schedules import load_collection_schedules, is_target_date as check_target_date

    target_date = date_cls.fromisoformat(date_str)
    schedules = load_collection_schedules()

    target_types = set()
    for s in schedules:
        if check_target_date(s, target_date):
            target_types.add(s['check_type'])

    return len(target_types)


def get_check_log_list(date_str, layer):
    """단일 날짜 검수 이력 조회 (활성 + 취소 포함)"""
    with dx_connection() as (conn, cursor):
        cursor.execute(f"""
            SELECT id, section, expected_count, actual_count, rate, status, memo,
                   is_del, delete_memo, created_id, created_at, updated_id, updated_at,
                   confirm_step
            FROM {CHECK_LOG}
            WHERE crawl_date = %s AND layer = %s
            ORDER BY section, created_at DESC
        """, (date_str, layer))

        logs = []
        for row in cursor.fetchall():
            logs.append({
                'id': row[0],
                'section': row[1],
                'expected_count': row[2],
                'actual_count': row[3],
                'rate': float(row[4]) if row[4] else 0,
                'status': row[5],
                'memo': row[6] or '',
                'is_del': row[7],
                'delete_memo': row[8] or '',
                'created_id': row[9] or '',
                'created_at': row[10].isoformat() if row[10] else None,
                'updated_id': row[11] or '',
                'updated_at': row[12].isoformat() if row[12] else None,
                'confirm_step': row[13],
            })

        record_history(cursor, 'check', logs)
    active_count = sum(1 for l in logs if l['is_del'] == 0)
    return {
        'success': True,
        'logs': logs,
        'active_count': active_count,
        'total_sections': _get_target_sections(date_str),
    }


def update_check_memo(log_id, memo, username, previous_memo=None):
    """검수 기록 메모 수정"""
    now = datetime.now()
    with dx_connection() as (conn, cursor):
        cursor.execute(f"""
            SELECT to_jsonb(c) FROM {CHECK_LOG} c
            WHERE id = %s AND is_del = 0 FOR UPDATE
        """, (log_id,))
        row = cursor.fetchone()
        if not row or (previous_memo is not None and (row[0]['memo'] or '') != previous_memo):
            return {'success': False, 'error': '마감 기록이 변경되었습니다. 새로고침 후 다시 확인하세요.'}
        previous = row[0]
        if (previous['memo'] or '') == memo:
            return {'success': True, 'updated': 0}
        cursor.execute(f"""
            UPDATE {CHECK_LOG}
            SET memo = %s, updated_id = %s, updated_at = %s
            WHERE id = %s
        """, (memo, username, now, log_id))
        append_history(cursor, 'check', log_id, 'memo_updated', username,
                       before={'memo': previous['memo'], 'check': previous}, after={'memo': memo})
        conn.commit()

    return {'success': True, 'updated': 1}


def get_check_status(date_str, layer, include_detail=False):
    """날짜별 검수 확인 상태 조회 (운영 테이블 직접 참조)"""
    with dx_connection() as (conn, cursor):
        cursor.execute(f"""
            SELECT id, section, expected_count, actual_count, rate, status, memo,
                   created_id, created_at, updated_id, updated_at, confirm_step
            FROM {CHECK_LOG}
            WHERE crawl_date = %s AND layer = %s AND is_del = 0
            ORDER BY id
        """, (date_str, layer))

        sections = {}
        for row in cursor.fetchall():
            sections[row[1]] = {
                'id': row[0],
                'expected_count': row[2],
                'actual_count': row[3],
                'rate': float(row[4]) if row[4] else 0,
                'status': row[5],
                'memo': row[6] or '',
                'created_id': row[7],
                'created_at': row[8].isoformat() if row[8] else None,
                'updated_id': row[9],
                'updated_at': row[10].isoformat() if row[10] else None,
                'confirm_step': row[11],
            }

        check_log_ids = [sections[s]['id'] for s in sections]
        if include_detail and check_log_ids:
            placeholders = ','.join(['%s'] * len(check_log_ids))
            cursor.execute(f"""
                SELECT d.id, d.section, d.category, d.time_slot, d.retailer,
                       d.item_name, d.expected_count, d.actual_count, d.rate, d.status,
                       d.issue_id, d.confirm_step
                FROM {CHECK_DETAILS} d
                WHERE d.check_log_id IN ({placeholders})
                ORDER BY d.confirm_step, d.id
            """, check_log_ids)
            for dr in cursor.fetchall():
                sec_key = dr[1]
                step = dr[11]
                if sec_key in sections:
                    cur_step = sections[sec_key]['confirm_step']
                    detail_key = 'details' if step == cur_step else 'details_step1'
                    if detail_key not in sections[sec_key]:
                        sections[sec_key][detail_key] = []
                    sections[sec_key][detail_key].append({
                        'detail_id': dr[0],
                        'category': dr[2], 'time_slot': dr[3],
                        'retailer': dr[4], 'item_name': dr[5],
                        'expected_count': dr[6], 'actual_count': dr[7],
                        'rate': float(dr[8]) if dr[8] else 0, 'status': dr[9],
                        'issue_id': dr[10],
                    })

        # 수요증감율: 부족 키워드 조인
        if include_detail and check_log_ids:
            kw_map = {}
            cursor.execute(f"""
                SELECT check_log_id, category, product_name, event_name, event_date
                FROM {CHECK_KEYWORDS}
                WHERE check_log_id IN ({','.join(['%s'] * len(check_log_ids))})
                ORDER BY id
            """, check_log_ids)
            for kr in cursor.fetchall():
                kw_map.setdefault(kr[0], []).append({
                    'category': kr[1], 'product_name': kr[2],
                    'event_name': kr[3], 'event_date': str(kr[4]) if kr[4] else ''
                })
            for sec_key, sec_data in sections.items():
                if sec_data['id'] in kw_map:
                    sec_data['missing_keywords'] = kw_map[sec_data['id']]
            record_history(cursor, 'check', list(sections.values()))

    target_count = _get_target_sections(date_str)
    return {
        'success': True,
        'checked_all': len(sections) >= target_count,
        'checked_count': len(sections),
        'total_sections': target_count,
        'sections': sections
    }
