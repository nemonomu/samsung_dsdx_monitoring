"""
Layer 4 수집 이슈 API — 목록 조회, 저장, 삭제, 정상처리
"""

import json
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST
from apps.common.response import safe_error
from .services import list_issues, save_issue, delete_issue, change_issue_status


def issue_response(result):
    return JsonResponse(result, status=200 if result['success'] else 409)


@require_GET
def collection_issues_list(request):
    """수집 이슈 목록 조회 (GET)"""
    date_str = request.GET.get('date')
    section = request.GET.get('section', '')

    if not date_str:
        return JsonResponse({'success': False, 'error': '날짜를 지정하세요.'}, status=400)

    try:
        return JsonResponse(list_issues(date_str, section, request.GET.get('history') == '1'))
    except Exception as e:
        return safe_error(e, 'collection_issues_list')


@require_POST
def collection_issue_save(request):
    """수집 이슈 저장 (INSERT or UPDATE)"""
    try:
        data = json.loads(request.body)
        crawl_date = data.get('crawl_date')
        title = data.get('title', '')
        issue_id = data.get('id')
        detail_id = data.get('detail_id')
        already_resolved = data.get('already_resolved')

        if not isinstance(crawl_date, str) or not crawl_date or not isinstance(title, str) or not title.strip():
            return JsonResponse({'success': False, 'error': '날짜와 제목은 필수입니다.'}, status=400)
        if any(value is not None and (type(value) is not int or not 0 < value < 2**63)
               for value in (issue_id, detail_id)) or (already_resolved is not None and type(already_resolved) is not bool):
            return JsonResponse({'success': False, 'error': '이슈 대상과 상태를 확인하세요.'}, status=400)

        username = request.user.username if request.user.is_authenticated else ''
        result = save_issue(
            issue_id=issue_id,
            detail_id=detail_id,
            crawl_date=crawl_date,
            section=data.get('section', ''),
            title=title,
            issue_date=data.get('issue_date', ''),
            symptom=data.get('symptom', ''),
            cause=data.get('cause', ''),
            action=data.get('action', ''),
            already_resolved=already_resolved,
            username=username,
        )
        return issue_response(result)
    except Exception as e:
        return safe_error(e, 'collection_issue_save')


@require_POST
def collection_issue_delete(request):
    """수집 이슈 삭제 (soft delete)"""
    try:
        data = json.loads(request.body)
        issue_id = data.get('id')
        if type(issue_id) is not int or not 0 < issue_id < 2**63:
            return JsonResponse({'success': False, 'error': 'id가 필요합니다.'}, status=400)

        username = request.user.username if request.user.is_authenticated else ''
        return issue_response(delete_issue(issue_id, username, data.get('expected_updated_at')))
    except Exception as e:
        return safe_error(e, 'collection_issue_delete')


@require_POST
def collection_issue_resolve(request):
    """Record an action, resolve an issue, or reopen it."""
    try:
        data = json.loads(request.body)
        issue_id = data.get('id')
        if type(issue_id) is not int or not 0 < issue_id < 2**63:
            return JsonResponse({'success': False, 'error': 'id가 필요합니다.'}, status=400)

        event = data.get('event', 'resolved')
        memo = data.get('resolution_memo', '')
        if event not in ('resolved', 'reopened', 'action_added') or not isinstance(memo, str) \
                or '\x00' in memo or (event != 'resolved' and not memo.strip()):
            return JsonResponse({'success': False, 'error': '조치 내용 또는 재개 사유를 확인하세요.'}, status=400)
        username = request.user.username if request.user.is_authenticated else ''
        return issue_response(change_issue_status(issue_id, event, memo.strip(), username,
                                                  data.get('expected_updated_at')))
    except Exception as e:
        return safe_error(e, 'collection_issue_resolve')
