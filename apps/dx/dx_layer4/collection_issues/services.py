"""Current collection issues with transactional history of edits and changes in status."""

from datetime import datetime

from apps.common.db import dx_connection, dx_table
from apps.common.dx_check_history import append_history, lock_day, record_history

ISSUES = dx_table('monitoring_check_log_issues')
DETAILS = dx_table('monitoring_check_log_detail')
CHECK_LOG = dx_table('monitoring_check_log')


def list_issues(date_str, section='', include_history=False):
    filters = 'crawl_date = %s'
    params = [date_str]
    if section:
        filters += ' AND section = %s'
        params.append(section)
    if not include_history:
        filters += ' AND is_del = 0'
    with dx_connection() as (conn, cursor):
        cursor.execute(f"""
            SELECT to_jsonb(i) FROM {ISSUES} i WHERE {filters} ORDER BY is_del, id
        """, params)
        items = [row[0] for row in cursor.fetchall()]
        for item in items:
            item['resolution_status'] = item['resolution_status'] or 'open'
        if include_history:
            record_history(cursor, 'issue', items)
    return {'success': True, 'items': items}


def issue_error(message='이슈가 변경되었습니다. 새로고침 후 다시 확인하세요.'):
    return {'success': False, 'error': message}


def active_issue(cursor, issue_id, expected_updated_at):
    cursor.execute(f'SELECT crawl_date FROM {ISSUES} WHERE id = %s AND is_del = 0', (issue_id,))
    row = cursor.fetchone()
    if not row:
        return None
    lock_day(cursor, row[0])
    cursor.execute(f'SELECT to_jsonb(i) FROM {ISSUES} i WHERE id = %s AND is_del = 0 FOR UPDATE', (issue_id,))
    row = cursor.fetchone()
    if row and (expected_updated_at is None or (row[0]['updated_at'] or '') == expected_updated_at):
        return row[0]
    return None


def resolution_values(is_resolved, original, now, username):
    if is_resolved:
        if original.get('resolution_status') == 'resolved':
            return ('resolved', original['resolved_at'], original['resolved_id'], original['resolution_memo'])
        return ('resolved', now, username, '')
    return ('open', None, None, '')


def save_issue(issue_id, detail_id, crawl_date, section, title, issue_date,
               symptom, cause, action, already_resolved, username, expected_updated_at=None):
    now = datetime.now()
    with dx_connection() as (conn, cursor):
        if issue_id:
            before = active_issue(cursor, issue_id, expected_updated_at)
            if not before or (before['crawl_date'], before['section']) != (crawl_date, section):
                return issue_error()
            was_resolved = before['resolution_status'] == 'resolved'
            resolved = was_resolved if already_resolved is None else already_resolved
            fields = (title, issue_date, symptom, cause, action)
            if resolved == was_resolved and fields == tuple(
                    before[key] or '' for key in ('title', 'issue_date', 'symptom', 'cause', 'action')):
                return {'success': True, 'id': issue_id}
            cursor.execute(f"""
                UPDATE {ISSUES} i
                SET title = %s, issue_date = %s, symptom = %s, cause = %s, action = %s,
                    resolution_status = %s, resolved_at = %s, resolved_id = %s, resolution_memo = %s,
                    updated_id = %s, updated_at = %s
                WHERE id = %s RETURNING to_jsonb(i)
            """, (*fields, *resolution_values(resolved, before, now, username), username, now, issue_id))
            after = cursor.fetchone()[0]
            event = 'edited' if resolved == was_resolved else ('resolved' if resolved else 'reopened')
            append_history(cursor, 'issue', issue_id, event, username, before=before, after=after)
        else:
            lock_day(cursor, crawl_date)
            cursor.execute(f"""
                INSERT INTO {ISSUES} AS i
                    (crawl_date, section, title, issue_date, symptom, cause, action,
                     resolution_status, resolved_at, resolved_id, resolution_memo, created_id, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING to_jsonb(i)
            """, (crawl_date, section, title, issue_date, symptom, cause, action,
                  *resolution_values(already_resolved, {}, now, username), username, now))
            after = cursor.fetchone()[0]
            issue_id = after['id']
            if detail_id:
                cursor.execute(f"""
                    UPDATE {DETAILS} d SET issue_id = %s FROM {CHECK_LOG} c
                    WHERE c.id = d.check_log_id AND c.is_del = 0
                        AND d.id = %s AND d.crawl_date = %s AND d.section = %s AND d.issue_id IS NULL
                """, (issue_id, detail_id, crawl_date, section))
                if cursor.rowcount != 1:
                    conn.rollback()
                    return issue_error('마감 상세 행이 변경되었습니다. 다시 조회하세요.')
                after['detail_id'] = detail_id
            append_history(cursor, 'issue', issue_id, 'registered', username, after=after)
        conn.commit()
        return {'success': True, 'id': issue_id}


def delete_issue(issue_id, username, expected_updated_at=None):
    with dx_connection() as (conn, cursor):
        before = active_issue(cursor, issue_id, expected_updated_at)
        if not before:
            return issue_error()
        cursor.execute(f"""
            UPDATE {ISSUES} i SET is_del = 1, updated_id = %s, updated_at = %s
            WHERE id = %s RETURNING to_jsonb(i)
        """, (username, datetime.now(), issue_id))
        after = cursor.fetchone()[0]
        cursor.execute(f'UPDATE {DETAILS} SET issue_id = NULL WHERE issue_id = %s RETURNING id', (issue_id,))
        before['detail_ids'] = [row[0] for row in cursor.fetchall()]
        append_history(cursor, 'issue', issue_id, 'deleted', username, before=before, after=after)
        conn.commit()
        return {'success': True}


def change_issue_status(issue_id, event, memo, username, expected_updated_at=None):
    now = datetime.now()
    with dx_connection() as (conn, cursor):
        before = active_issue(cursor, issue_id, expected_updated_at)
        if not before:
            return issue_error()
        if event == 'action_added':
            cursor.execute(f"""
                UPDATE {ISSUES} i SET action = %s, updated_id = %s, updated_at = %s
                WHERE id = %s RETURNING to_jsonb(i)
            """, (memo, username, now, issue_id))
        else:
            resolved = event == 'resolved'
            if resolved == (before['resolution_status'] == 'resolved'):
                return issue_error()
            status, at, actor, _ = resolution_values(resolved, before, now, username)
            cursor.execute(f"""
                UPDATE {ISSUES} i SET resolution_status = %s, resolved_at = %s, resolved_id = %s,
                    resolution_memo = %s, updated_id = %s, updated_at = %s
                WHERE id = %s RETURNING to_jsonb(i)
            """, (status, at, actor, memo if resolved else '', username, now, issue_id))
        append_history(cursor, 'issue', issue_id, event, username, before=before,
                       after=cursor.fetchone()[0], reason=memo)
        conn.commit()
        return {'success': True, 'id': issue_id}
