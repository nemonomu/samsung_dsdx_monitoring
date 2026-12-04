"""
사용자 인증 및 관리자 페이지 뷰
"""

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.models import User
from django.contrib import messages
from django.http import JsonResponse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.core.paginator import Paginator
from .models import UserProfile
from apps.common.db import get_dx_connection, get_ds_connection, dx_connection, dx_table
from apps.common.retail_columns import reload_retail_columns, reload_missing_exclude_rules, reload_format_rules
from apps.dx.dx_layer2.null_validation.services import reload_null_check_config
from apps.common.targets import reload_targets, format_time
from apps.common.dx_schedules import reload_schedules
import json
from datetime import datetime
from config.config import S3_CONFIG
from apps.dx.dx_document.document.document_services import cleanup_orphan_files
from apps.common.ds.id_generator import generate_ds_id
from apps.common.response import safe_error, log_error
from apps.common.constants import VALIDATION_TYPE_LABELS


def is_admin(user):
    """관리자 권한 체크"""
    return user.is_authenticated and (user.is_staff or user.is_superuser)


def get_or_create_profile(user):
    """사용자 프로필 가져오기 또는 생성"""
    try:
        return user.profile
    except UserProfile.DoesNotExist:
        return UserProfile.objects.create(user=user)


def login_view(request):
    """로그인 페이지"""
    if request.user.is_authenticated:
        return redirect('main:index')

    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')

        # 먼저 사용자 존재 여부 확인 (계정 잠금 체크용)
        try:
            user_obj = User.objects.get(username=username)
            profile = get_or_create_profile(user_obj)

            # 계정 잠금 확인
            if profile.is_locked:
                messages.error(request, '계정이 잠겼습니다. 관리자에게 문의하여 비밀번호를 재설정하세요.')
                return render(request, 'accounts/login.html')
        except User.DoesNotExist:
            user_obj = None
            profile = None

        user = authenticate(request, username=username, password=password)

        if user is not None:
            if user.is_active:
                # 로그인 성공 - 실패 횟수 초기화
                profile = get_or_create_profile(user)
                profile.reset_failed_attempts()
                profile.update_activity()

                login(request, user)
                next_url = request.GET.get('next', '/')
                if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
                    next_url = '/'
                return redirect(next_url)
            else:
                messages.error(request, '계정이 비활성화되어 있습니다. 관리자에게 문의하세요.')
        else:
            # 로그인 실패 - 실패 횟수 증가
            if profile:
                profile.increment_failed_attempts()
                remaining = 5 - profile.failed_login_attempts
                if profile.is_locked:
                    messages.error(request, '비밀번호를 5회 이상 틀렸습니다. 계정이 잠겼습니다. 관리자에게 문의하세요.')
                elif remaining > 0:
                    messages.error(request, f'아이디 또는 비밀번호가 올바르지 않습니다. (남은 시도: {remaining}회)')
            else:
                messages.error(request, '아이디 또는 비밀번호가 올바르지 않습니다.')

    return render(request, 'accounts/login.html')


@login_required
def logout_view(request):
    """로그아웃"""
    logout(request)
    messages.success(request, '로그아웃되었습니다.')
    return redirect('accounts:login')


@login_required
@user_passes_test(is_admin)
def admin_dashboard(request):
    """관리자 대시보드 - 회원 목록"""
    users = User.objects.select_related('profile').all().order_by('-date_joined')

    # 검색
    search = request.GET.get('search', '')
    if search:
        users = users.filter(username__icontains=search) | users.filter(email__icontains=search)

    # 필터
    status_filter = request.GET.get('status', '')
    if status_filter == 'active':
        users = users.filter(is_active=True)
    elif status_filter == 'inactive':
        users = users.filter(is_active=False)

    role_filter = request.GET.get('role', '')
    if role_filter == 'admin':
        users = users.filter(is_staff=True)
    elif role_filter == 'user':
        users = users.filter(is_staff=False)

    # 페이지네이션
    paginator = Paginator(users, 20)
    page = request.GET.get('page', 1)
    users_page = paginator.get_page(page)

    context = {
        'users': users_page,
        'total_users': User.objects.count(),
        'active_users': User.objects.filter(is_active=True).count(),
        'admin_users': User.objects.filter(is_staff=True).count(),
        'search': search,
        'status_filter': status_filter,
        'role_filter': role_filter,
        'admin_menu': 'members',
    }
    return render(request, 'accounts/admin_dashboard.html', context)


@login_required
@user_passes_test(is_admin)
def user_create(request):
    """회원 등록"""
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        email = request.POST.get('email', '').strip()
        password = request.POST.get('password', '')
        password_confirm = request.POST.get('password_confirm', '')
        first_name = request.POST.get('first_name', '').strip()
        last_name = request.POST.get('last_name', '').strip()
        is_staff = request.POST.get('is_staff') == 'on'
        is_active = request.POST.get('is_active', 'on') == 'on'

        # 유효성 검사
        errors = []
        if not username:
            errors.append('아이디를 입력하세요.')
        elif User.objects.filter(username=username).exists():
            errors.append('이미 사용 중인 아이디입니다.')

        if not password:
            errors.append('비밀번호를 입력하세요.')
        elif len(password) < 8:
            errors.append('비밀번호는 8자 이상이어야 합니다.')
        elif password != password_confirm:
            errors.append('비밀번호가 일치하지 않습니다.')

        if email and User.objects.filter(email=email).exists():
            errors.append('이미 사용 중인 이메일입니다.')

        if errors:
            for error in errors:
                messages.error(request, error)
            return render(request, 'accounts/user_form.html', {
                'mode': 'create',
                'form_data': request.POST,
                'admin_menu': 'members',
            })

        # 사용자 생성
        user = User.objects.create_user(
            username=username,
            email=email,
            password=password,
            first_name=first_name,
            last_name=last_name
        )
        user.is_staff = is_staff
        user.is_active = is_active
        user.save()

        # DS/DX 권한 설정
        profile = get_or_create_profile(user)
        profile.can_access_dx = request.POST.get('can_access_dx') == 'on'
        profile.can_access_ds = request.POST.get('can_access_ds') == 'on'
        profile.save()

        messages.success(request, f'회원 "{username}"이(가) 등록되었습니다.')
        return redirect('accounts:admin_dashboard')

    return render(request, 'accounts/user_form.html', {'mode': 'create', 'admin_menu': 'members'})


@login_required
@user_passes_test(is_admin)
def user_edit(request, user_id):
    """회원 수정"""
    user = get_object_or_404(User, id=user_id)

    if request.method == 'POST':
        email = request.POST.get('email', '').strip()
        first_name = request.POST.get('first_name', '').strip()
        last_name = request.POST.get('last_name', '').strip()
        is_staff = request.POST.get('is_staff') == 'on'
        is_active = request.POST.get('is_active') == 'on'
        new_password = request.POST.get('new_password', '')

        # 유효성 검사
        errors = []
        if email and User.objects.filter(email=email).exclude(id=user_id).exists():
            errors.append('이미 사용 중인 이메일입니다.')

        if new_password and len(new_password) < 8:
            errors.append('비밀번호는 8자 이상이어야 합니다.')

        # 자기 자신의 관리자 권한은 해제 불가
        if user == request.user and not is_staff:
            errors.append('자신의 관리자 권한은 해제할 수 없습니다.')

        if errors:
            for error in errors:
                messages.error(request, error)
            return render(request, 'accounts/user_form.html', {
                'mode': 'edit',
                'edit_user': user,
                'admin_menu': 'members',
            })

        # 사용자 정보 업데이트
        user.email = email
        user.first_name = first_name
        user.last_name = last_name
        user.is_staff = is_staff
        user.is_active = is_active

        if new_password:
            user.set_password(new_password)

        user.save()

        # DS/DX 권한 및 계정 잠금 해제
        profile = get_or_create_profile(user)
        profile.can_access_dx = request.POST.get('can_access_dx') == 'on'
        profile.can_access_ds = request.POST.get('can_access_ds') == 'on'

        # 계정 잠금 해제
        if request.POST.get('unlock_account') == 'on':
            profile.unlock_account()
        else:
            profile.save()

        messages.success(request, f'회원 "{user.username}" 정보가 수정되었습니다.')
        return redirect('accounts:admin_dashboard')

    return render(request, 'accounts/user_form.html', {
        'mode': 'edit',
        'edit_user': user,
        'admin_menu': 'members',
    })


@login_required
@user_passes_test(is_admin)
@require_POST
def user_delete(request, user_id):
    """회원 삭제"""
    user = get_object_or_404(User, id=user_id)

    # 자기 자신은 삭제 불가
    if user == request.user:
        return JsonResponse({'success': False, 'error': '자신의 계정은 삭제할 수 없습니다.'})

    username = user.username
    user.delete()

    return JsonResponse({'success': True, 'message': f'회원 "{username}"이(가) 삭제되었습니다.'})


@login_required
@user_passes_test(is_admin)
@require_POST
def user_toggle_active(request, user_id):
    """회원 활성화/비활성화 토글"""
    user = get_object_or_404(User, id=user_id)

    # 자기 자신은 비활성화 불가
    if user == request.user:
        return JsonResponse({'success': False, 'error': '자신의 계정은 비활성화할 수 없습니다.'})

    user.is_active = not user.is_active
    user.save()

    status = '활성화' if user.is_active else '비활성화'
    return JsonResponse({
        'success': True,
        'is_active': user.is_active,
        'message': f'회원 "{user.username}"이(가) {status}되었습니다.'
    })


# ============================================================
# 수집항목 관리 (monitoring_retail_columns)
# ============================================================

@login_required
@user_passes_test(is_admin)
def retail_columns(request):
    """수집항목 관리 페이지"""
    try:
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, product_line, column_name, retailer, duplicate_key,
                   skip_missing_check, related_columns, is_active,
                   created_id, updated_id, created_at, updated_at, memo, is_editable
            FROM monitoring_retail_columns
            WHERE is_del = false
            ORDER BY product_line, retailer, column_name
        """)
        columns_desc = [desc[0] for desc in cursor.description]
        rows = [dict(zip(columns_desc, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
    except Exception as e:
        rows = []
        log_error(e, 'db')

    context = {
        'admin_menu': 'retail_columns',
        'rows': rows,
    }
    return render(request, 'accounts/retail_columns.html', context)


@login_required
@user_passes_test(is_admin)
@require_POST
def retail_columns_create(request):
    """수집항목 추가"""
    try:
        data = json.loads(request.body)
        product_line = data.get('product_line', '').strip().lower()
        column_name = data.get('column_name', '').strip()
        retailer = data.get('retailer', '').strip().lower()
        duplicate_key = data.get('duplicate_key', False)
        skip_missing_check = data.get('skip_missing_check', False)
        is_editable = data.get('is_editable', False)
        related_columns = data.get('related_columns', '').strip()
        is_active = data.get('is_active', True)
        memo = data.get('memo', '').strip()

        if not product_line or not column_name or not retailer:
            return JsonResponse({'success': False, 'error': 'product_line, column_name, retailer는 필수입니다.'})

        now = datetime.now()
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO monitoring_retail_columns
                (product_line, column_name, retailer, duplicate_key, skip_missing_check,
                 is_editable, related_columns, is_active, created_id, updated_id, created_at, updated_at, memo)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
        """, (product_line, column_name, retailer, duplicate_key, skip_missing_check,
              is_editable, related_columns or None, is_active, request.user.username, request.user.username, now, now, memo or None))
        new_id = cursor.fetchone()[0]
        conn.commit()
        cursor.close()
        conn.close()

        reload_retail_columns()
        return JsonResponse({'success': True, 'id': new_id, 'message': '수집항목이 추가되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def retail_columns_update(request, column_id):
    """수집항목 수정"""
    try:
        data = json.loads(request.body)
        product_line = data.get('product_line', '').strip().lower()
        column_name = data.get('column_name', '').strip()
        retailer = data.get('retailer', '').strip().lower()
        duplicate_key = data.get('duplicate_key', False)
        skip_missing_check = data.get('skip_missing_check', False)
        is_editable = data.get('is_editable', False)
        related_columns = data.get('related_columns', '').strip()
        is_active = data.get('is_active', True)
        memo = data.get('memo', '').strip()

        if not product_line or not column_name or not retailer:
            return JsonResponse({'success': False, 'error': 'product_line, column_name, retailer는 필수입니다.'})

        now = datetime.now()
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE monitoring_retail_columns
            SET product_line = %s, column_name = %s, retailer = %s,
                duplicate_key = %s, skip_missing_check = %s, is_editable = %s,
                related_columns = %s, is_active = %s,
                updated_id = %s, updated_at = %s, memo = %s
            WHERE id = %s
        """, (product_line, column_name, retailer, duplicate_key, skip_missing_check,
              is_editable, related_columns or None, is_active, request.user.username, now, memo or None, column_id))
        conn.commit()
        cursor.close()
        conn.close()

        reload_retail_columns()
        return JsonResponse({'success': True, 'message': '수집항목이 수정되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def retail_columns_delete(request, column_id):
    """수집항목 삭제"""
    try:
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE monitoring_retail_columns
            SET is_del = true, is_active = false, updated_id = %s, updated_at = NOW()
            WHERE id = %s
        """, (request.user.username, column_id))
        conn.commit()
        cursor.close()
        conn.close()

        reload_retail_columns()
        return JsonResponse({'success': True, 'message': '수집항목이 삭제되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def retail_columns_toggle(request, column_id):
    """수집항목 활성/비활성 토글"""
    try:
        now = datetime.now()
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE monitoring_retail_columns
            SET is_active = NOT is_active, updated_id = %s, updated_at = %s
            WHERE id = %s
            RETURNING is_active
        """, (request.user.username, now, column_id))
        new_status = cursor.fetchone()[0]
        conn.commit()
        cursor.close()
        conn.close()

        reload_retail_columns()
        status = '활성화' if new_status else '비활성화'
        return JsonResponse({'success': True, 'is_active': new_status, 'message': f'수집항목이 {status}되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


# ============================================================
# 관리자 페이지 - NULL 검증 관리
# ============================================================

@login_required
@user_passes_test(is_admin)
def null_checks(request):
    """NULL 검증 관리 페이지"""
    try:
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, category, check_name, table_name, check_column, check_type,
                   date_column, display_columns, query_columns, query_days,
                   is_active, created_id, updated_id, created_at, updated_at, memo
            FROM monitoring_null_check
            WHERE is_del = false
            ORDER BY category, check_name, check_column
        """)
        columns_desc = [desc[0] for desc in cursor.description]
        rows = [dict(zip(columns_desc, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
    except Exception as e:
        rows = []
        log_error(e, 'db')

    context = {
        'admin_menu': 'null_checks',
        'rows': rows,
    }
    return render(request, 'accounts/null_checks.html', context)


@login_required
@user_passes_test(is_admin)
def null_checks_create(request):
    """NULL 검증 항목 추가"""
    if request.method == 'GET':
        return render(request, 'accounts/null_checks_form.html', {
            'admin_menu': 'null_checks',
            'mode': 'create',
            'row': None,
        })
    try:
        data = json.loads(request.body)
        category = data.get('category', '').strip()
        check_name = data.get('check_name', '').strip()
        table_name = data.get('table_name', '').strip()
        check_column = data.get('check_column', '').strip()
        check_type = data.get('check_type', 'both').strip()
        date_column = data.get('date_column', '').strip()
        display_columns = data.get('display_columns', '').strip()
        query_columns = data.get('query_columns', '').strip()
        query_days = int(data.get('query_days', 0) or 0)
        is_active = data.get('is_active', True)
        memo = data.get('memo', '').strip()

        if not category or not check_name or not table_name or not check_column:
            return JsonResponse({'success': False, 'error': 'category, check_name, table_name, check_column은 필수입니다.'})

        now = datetime.now()
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO monitoring_null_check
                (category, check_name, table_name, check_column, check_type,
                 date_column, display_columns, query_columns, query_days,
                 is_active, created_id, updated_id, created_at, updated_at, memo)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
        """, (category, check_name, table_name, check_column, check_type,
              date_column or None, display_columns or None, query_columns or None, query_days,
              is_active, request.user.username, request.user.username, now, now, memo or None))
        new_id = cursor.fetchone()[0]
        conn.commit()
        cursor.close()
        conn.close()

        reload_null_check_config()
        return JsonResponse({'success': True, 'id': new_id, 'message': 'NULL 검증 항목이 추가되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
def null_checks_update(request, check_id):
    """NULL 검증 항목 수정"""
    if request.method == 'GET':
        try:
            conn = get_dx_connection()
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, category, check_name, table_name, check_column, check_type,
                       date_column, display_columns, query_columns, query_days,
                       is_active, memo
                FROM monitoring_null_check
                WHERE id = %s AND is_del = false
            """, (check_id,))
            cols = [desc[0] for desc in cursor.description]
            result = cursor.fetchone()
            cursor.close()
            conn.close()
            if not result:
                return redirect('accounts:null_checks')
            row = dict(zip(cols, result))
        except Exception as e:
            log_error(e, 'db')
            return redirect('accounts:null_checks')
        return render(request, 'accounts/null_checks_form.html', {
            'admin_menu': 'null_checks',
            'mode': 'update',
            'row': row,
        })
    try:
        data = json.loads(request.body)
        category = data.get('category', '').strip()
        check_name = data.get('check_name', '').strip()
        table_name = data.get('table_name', '').strip()
        check_column = data.get('check_column', '').strip()
        check_type = data.get('check_type', 'both').strip()
        date_column = data.get('date_column', '').strip()
        display_columns = data.get('display_columns', '').strip()
        query_columns = data.get('query_columns', '').strip()
        query_days = int(data.get('query_days', 0) or 0)
        is_active = data.get('is_active', True)
        memo = data.get('memo', '').strip()

        if not category or not check_name or not table_name or not check_column:
            return JsonResponse({'success': False, 'error': 'category, check_name, table_name, check_column은 필수입니다.'})

        now = datetime.now()
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE monitoring_null_check
            SET category = %s, check_name = %s, table_name = %s, check_column = %s,
                check_type = %s, date_column = %s, display_columns = %s, query_columns = %s,
                query_days = %s, is_active = %s, updated_id = %s, updated_at = %s, memo = %s
            WHERE id = %s
        """, (category, check_name, table_name, check_column, check_type,
              date_column or None, display_columns or None, query_columns or None, query_days,
              is_active, request.user.username, now, memo or None, check_id))
        conn.commit()
        cursor.close()
        conn.close()

        reload_null_check_config()
        return JsonResponse({'success': True, 'message': 'NULL 검증 항목이 수정되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def null_checks_delete(request, check_id):
    """NULL 검증 항목 삭제 (soft delete)"""
    try:
        now = datetime.now()
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE monitoring_null_check
            SET is_del = true, is_active = false, updated_id = %s, updated_at = %s
            WHERE id = %s
        """, (request.user.username, now, check_id))
        conn.commit()
        cursor.close()
        conn.close()

        reload_null_check_config()
        return JsonResponse({'success': True, 'message': 'NULL 검증 항목이 삭제되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def null_checks_toggle(request, check_id):
    """NULL 검증 항목 활성/비활성 토글"""
    try:
        now = datetime.now()
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE monitoring_null_check
            SET is_active = NOT is_active, updated_id = %s, updated_at = %s
            WHERE id = %s
            RETURNING is_active
        """, (request.user.username, now, check_id))
        new_status = cursor.fetchone()[0]
        conn.commit()
        cursor.close()
        conn.close()

        reload_null_check_config()
        status = '활성화' if new_status else '비활성화'
        return JsonResponse({'success': True, 'is_active': new_status, 'message': f'NULL 검증 항목이 {status}되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


# ============================================================
# 관리자 페이지 - 형식 검증 관리
# ============================================================

@login_required
@user_passes_test(is_admin)
def format_rules(request):
    """형식 검증 관리 페이지 (규칙/템플릿/설정 탭)"""
    tbl_rules = dx_table('monitoring_format_rules')
    tbl_templates = dx_table('monitoring_format_templates')
    try:
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            SELECT r.id, r.table_name, r.column_name, r.account_name,
                   r.template_id, t.name as template_name, t.check_type,
                   r.rule_value, r.extra_allowed, r.forbidden_chars,
                   r.error_message, r.is_active, r.created_id, r.created_at
            FROM {tbl_rules} r
            LEFT JOIN {tbl_templates} t ON r.template_id = t.id
            WHERE r.is_del = false
            ORDER BY r.table_name, r.column_name, r.account_name
        """)
        columns_desc = [desc[0] for desc in cursor.description]
        rows = [dict(zip(columns_desc, row)) for row in cursor.fetchall()]

        cursor.execute(f"""
            SELECT id, name, check_type, pattern, is_active
            FROM {tbl_templates}
            ORDER BY id
        """)
        tcols = [desc[0] for desc in cursor.description]
        templates = [dict(zip(tcols, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
    except Exception as e:
        rows = []
        templates = []
        log_error(e, 'db')

    retailers = sorted(set(r['account_name'] for r in rows if r.get('account_name')))

    context = {
        'admin_menu': 'format_rules',
        'rows': rows,
        'templates': templates,
        'retailers': retailers,
    }
    return render(request, 'accounts/format_rules.html', context)


@login_required
@user_passes_test(is_admin)
def format_rules_create(request):
    """형식 검증 규칙 추가"""
    tbl_rules = dx_table('monitoring_format_rules')
    tbl_templates = dx_table('monitoring_format_templates')
    if request.method == 'GET':
        try:
            conn = get_dx_connection()
            cursor = conn.cursor()
            cursor.execute(f"SELECT id, name, check_type, pattern FROM {tbl_templates} WHERE is_active = true ORDER BY id")
            tcols = [desc[0] for desc in cursor.description]
            templates = [dict(zip(tcols, row)) for row in cursor.fetchall()]
            cursor.close()
            conn.close()
        except Exception as e:
            templates = []
            log_error(e, 'db')
        return render(request, 'accounts/format_rules_form.html', {
            'admin_menu': 'format_rules',
            'mode': 'create',
            'row': None,
            'templates': templates,
        })
    try:
        data = json.loads(request.body)
        table_name = data.get('table_name', '').strip()
        column_name = data.get('column_name', '').strip()
        account_name = data.get('account_name', '').strip()
        template_id = data.get('template_id') or None
        rule_value = data.get('rule_value', '').strip() or None
        extra_allowed = data.get('extra_allowed', '').strip() or None
        forbidden_chars = data.get('forbidden_chars', '').strip() or None
        error_message = data.get('error_message', '').strip() or None
        is_active = data.get('is_active', True)

        if not table_name or not column_name or not account_name:
            return JsonResponse({'success': False, 'error': 'table_name, column_name, account_name은 필수입니다.'})

        now = datetime.now()
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            INSERT INTO {tbl_rules}
                (table_name, column_name, account_name, template_id,
                 rule_value, extra_allowed, forbidden_chars, error_message,
                 is_active, created_id, updated_id, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
        """, (table_name, column_name, account_name, template_id,
              rule_value, extra_allowed, forbidden_chars, error_message,
              is_active, request.user.username, request.user.username, now, now))
        new_id = cursor.fetchone()[0]
        conn.commit()
        cursor.close()
        conn.close()

        reload_format_rules()
        return JsonResponse({'success': True, 'id': new_id, 'message': '규칙이 추가되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
def format_rules_update(request, rule_id):
    """형식 검증 규칙 수정"""
    tbl_rules = dx_table('monitoring_format_rules')
    tbl_templates = dx_table('monitoring_format_templates')
    if request.method == 'GET':
        try:
            conn = get_dx_connection()
            cursor = conn.cursor()
            cursor.execute(f"""
                SELECT id, table_name, column_name, account_name,
                       template_id, rule_value, extra_allowed, forbidden_chars,
                       error_message, is_active
                FROM {tbl_rules}
                WHERE id = %s AND is_del = false
            """, (rule_id,))
            cols = [desc[0] for desc in cursor.description]
            result = cursor.fetchone()
            if not result:
                cursor.close()
                conn.close()
                return redirect('accounts:format_rules')
            row = dict(zip(cols, result))

            cursor.execute(f"SELECT id, name, check_type, pattern FROM {tbl_templates} WHERE is_active = true ORDER BY id")
            tcols = [desc[0] for desc in cursor.description]
            templates = [dict(zip(tcols, r)) for r in cursor.fetchall()]
            cursor.close()
            conn.close()
        except Exception as e:
            log_error(e, 'db')
            return redirect('accounts:format_rules')
        return render(request, 'accounts/format_rules_form.html', {
            'admin_menu': 'format_rules',
            'mode': 'update',
            'row': row,
            'templates': templates,
        })
    try:
        data = json.loads(request.body)
        table_name = data.get('table_name', '').strip()
        column_name = data.get('column_name', '').strip()
        account_name = data.get('account_name', '').strip()
        template_id = data.get('template_id') or None
        rule_value = data.get('rule_value', '').strip() or None
        extra_allowed = data.get('extra_allowed', '').strip() or None
        forbidden_chars = data.get('forbidden_chars', '').strip() or None
        error_message = data.get('error_message', '').strip() or None
        is_active = data.get('is_active', True)

        if not table_name or not column_name or not account_name:
            return JsonResponse({'success': False, 'error': 'table_name, column_name, account_name은 필수입니다.'})

        now = datetime.now()
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            UPDATE {tbl_rules}
            SET table_name = %s, column_name = %s, account_name = %s,
                template_id = %s, rule_value = %s,
                extra_allowed = %s, forbidden_chars = %s, error_message = %s,
                is_active = %s, updated_id = %s, updated_at = %s
            WHERE id = %s
        """, (table_name, column_name, account_name,
              template_id, rule_value,
              extra_allowed, forbidden_chars, error_message,
              is_active, request.user.username, now, rule_id))
        conn.commit()
        cursor.close()
        conn.close()

        reload_format_rules()
        return JsonResponse({'success': True, 'message': '규칙이 수정되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def format_rules_delete(request, rule_id):
    """형식 검증 규칙 삭제 (soft delete)"""
    try:
        now = datetime.now()
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            UPDATE {dx_table('monitoring_format_rules')}
            SET is_del = true, is_active = false, updated_id = %s, updated_at = %s
            WHERE id = %s
        """, (request.user.username, now, rule_id))
        conn.commit()
        cursor.close()
        conn.close()

        reload_format_rules()
        return JsonResponse({'success': True, 'message': '규칙이 삭제되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def format_rules_toggle(request, rule_id):
    """형식 검증 규칙 활성/비활성 토글"""
    try:
        now = datetime.now()
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            UPDATE {dx_table('monitoring_format_rules')}
            SET is_active = NOT is_active, updated_id = %s, updated_at = %s
            WHERE id = %s
            RETURNING is_active
        """, (request.user.username, now, rule_id))
        new_status = cursor.fetchone()[0]
        conn.commit()
        cursor.close()
        conn.close()

        reload_format_rules()
        status = '활성화' if new_status else '비활성화'
        return JsonResponse({'success': True, 'is_active': new_status, 'message': f'규칙이 {status}되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


# ── 형식 검증 템플릿 ──

@login_required
@user_passes_test(is_admin)
def format_template_edit(request, tmpl_id=None):
    """템플릿 추가/수정 폼 페이지"""
    row = None
    if tmpl_id:
        try:
            conn = get_dx_connection()
            cursor = conn.cursor()
            cursor.execute(f"""
                SELECT id, name, description, check_type, pattern, is_active
                FROM {dx_table('monitoring_format_templates')}
                WHERE id = %s
            """, (tmpl_id,))
            cols = [desc[0] for desc in cursor.description]
            result = cursor.fetchone()
            cursor.close()
            conn.close()
            if result:
                row = dict(zip(cols, result))
            else:
                return redirect('accounts:format_rules')
        except Exception as e:
            log_error(e, 'db')
            return redirect('accounts:format_rules')
    return render(request, 'accounts/format_templates_form.html', {
        'admin_menu': 'format_rules',
        'mode': 'update' if tmpl_id else 'create',
        'row': row,
    })


@login_required
@user_passes_test(is_admin)
def format_templates_list(request):
    """템플릿 목록 JSON"""
    try:
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            SELECT id, name, description, check_type, pattern, is_active, created_id, created_at
            FROM {dx_table('monitoring_format_templates')}
            ORDER BY id
        """)
        cols = [desc[0] for desc in cursor.description]
        rows = [dict(zip(cols, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
        for r in rows:
            if r.get('created_at'):
                r['created_at'] = r['created_at'].strftime('%Y-%m-%d %H:%M')
        return JsonResponse({'success': True, 'rows': rows})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def format_templates_save(request):
    """템플릿 추가/수정"""
    try:
        data = json.loads(request.body)
        tmpl_id = data.get('id')
        name = data.get('name', '').strip()
        description = data.get('description', '').strip() or None
        check_type = data.get('check_type', '').strip()
        pattern = data.get('pattern', '').strip() or None
        is_active = data.get('is_active', True)

        if not name or not check_type:
            return JsonResponse({'success': False, 'error': 'name, check_type은 필수입니다.'})

        now = datetime.now()
        tbl = dx_table('monitoring_format_templates')
        conn = get_dx_connection()
        cursor = conn.cursor()
        if tmpl_id:
            cursor.execute(f"""
                UPDATE {tbl}
                SET name = %s, description = %s, check_type = %s, pattern = %s,
                    is_active = %s, updated_id = %s, updated_at = %s
                WHERE id = %s
            """, (name, description, check_type, pattern, is_active, request.user.username, now, tmpl_id))
            msg = '템플릿이 수정되었습니다.'
        else:
            cursor.execute(f"""
                INSERT INTO {tbl} (name, description, check_type, pattern, is_active, created_id, created_at, updated_id, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
            """, (name, description, check_type, pattern, is_active, request.user.username, now, request.user.username, now))
            tmpl_id = cursor.fetchone()[0]
            msg = '템플릿이 추가되었습니다.'
        conn.commit()
        cursor.close()
        conn.close()
        return JsonResponse({'success': True, 'id': tmpl_id, 'message': msg})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def format_templates_delete(request, tmpl_id):
    """템플릿 삭제"""
    try:
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute(f"DELETE FROM {dx_table('monitoring_format_templates')} WHERE id = %s", (tmpl_id,))
        conn.commit()
        cursor.close()
        conn.close()
        return JsonResponse({'success': True, 'message': '템플릿이 삭제되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def format_templates_toggle(request, tmpl_id):
    """템플릿 활성/비활성 토글"""
    try:
        now = datetime.now()
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            UPDATE {dx_table('monitoring_format_templates')}
            SET is_active = NOT is_active, updated_id = %s, updated_at = %s
            WHERE id = %s
            RETURNING is_active
        """, (request.user.username, now, tmpl_id))
        new_status = cursor.fetchone()[0]
        conn.commit()
        cursor.close()
        conn.close()
        status = '활성화' if new_status else '비활성화'
        return JsonResponse({'success': True, 'is_active': new_status, 'message': f'템플릿이 {status}되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


# ── 형식 검증 설정 ──

@login_required
@user_passes_test(is_admin)
def format_config_edit(request, config_id=None):
    """설정 추가/수정 폼 페이지"""
    row = None
    if config_id:
        try:
            conn = get_dx_connection()
            cursor = conn.cursor()
            cursor.execute(f"""
                SELECT id, table_name, display_columns, is_active
                FROM {dx_table('monitoring_format_config')}
                WHERE id = %s
            """, (config_id,))
            cols = [desc[0] for desc in cursor.description]
            result = cursor.fetchone()
            cursor.close()
            conn.close()
            if result:
                row = dict(zip(cols, result))
            else:
                return redirect('accounts:format_rules')
        except Exception as e:
            log_error(e, 'db')
            return redirect('accounts:format_rules')
    return render(request, 'accounts/format_config_form.html', {
        'admin_menu': 'format_rules',
        'mode': 'update' if config_id else 'create',
        'row': row,
    })

@login_required
@user_passes_test(is_admin)
def format_config_list(request):
    """설정 목록 JSON"""
    try:
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            SELECT id, table_name, display_columns, is_active, created_id, created_at
            FROM {dx_table('monitoring_format_config')}
            ORDER BY table_name
        """)
        cols = [desc[0] for desc in cursor.description]
        rows = [dict(zip(cols, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
        for r in rows:
            if r.get('created_at'):
                r['created_at'] = r['created_at'].strftime('%Y-%m-%d %H:%M')
        return JsonResponse({'success': True, 'rows': rows})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def format_config_save(request):
    """설정 추가/수정"""
    try:
        data = json.loads(request.body)
        config_id = data.get('id')
        table_name = data.get('table_name', '').strip()
        display_columns = data.get('display_columns', '').strip()
        is_active = data.get('is_active', True)

        if not table_name:
            return JsonResponse({'success': False, 'error': 'table_name은 필수입니다.'})

        now = datetime.now()
        tbl = dx_table('monitoring_format_config')
        conn = get_dx_connection()
        cursor = conn.cursor()
        if config_id:
            cursor.execute(f"""
                UPDATE {tbl}
                SET table_name = %s, display_columns = %s, is_active = %s,
                    updated_id = %s, updated_at = %s
                WHERE id = %s
            """, (table_name, display_columns, is_active, request.user.username, now, config_id))
            msg = '설정이 수정되었습니다.'
        else:
            cursor.execute(f"""
                INSERT INTO {tbl} (table_name, display_columns, is_active, created_id, created_at, updated_id, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id
            """, (table_name, display_columns, is_active, request.user.username, now, request.user.username, now))
            config_id = cursor.fetchone()[0]
            msg = '설정이 추가되었습니다.'
        conn.commit()
        cursor.close()
        conn.close()
        return JsonResponse({'success': True, 'id': config_id, 'message': msg})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def format_config_delete(request, config_id):
    """설정 삭제"""
    try:
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute(f"DELETE FROM {dx_table('monitoring_format_config')} WHERE id = %s", (config_id,))
        conn.commit()
        cursor.close()
        conn.close()
        return JsonResponse({'success': True, 'message': '설정이 삭제되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


# ============================================================
# 관리자 페이지 - 누락필드 예외조건 관리
# ============================================================

@login_required
@user_passes_test(is_admin)
def exclude_rules(request):
    """누락필드 예외조건 관리 페이지"""
    try:
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, product_line, retailer, table_name, field_name, exclude_condition,
                   description, is_active, created_id, updated_id, created_at, updated_at
            FROM monitoring_missing_exclude_rules
            WHERE is_del = false
            ORDER BY product_line, retailer, field_name
        """)
        columns_desc = [desc[0] for desc in cursor.description]
        rows = [dict(zip(columns_desc, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
    except Exception as e:
        rows = []
        log_error(e, 'db')

    context = {
        'admin_menu': 'exclude_rules',
        'rows': rows,
    }
    return render(request, 'accounts/exclude_rules.html', context)


@login_required
@user_passes_test(is_admin)
@require_POST
def exclude_rules_create(request):
    """예외조건 추가"""
    try:
        data = json.loads(request.body)
        product_line = data.get('product_line', '').strip().lower()
        retailer = data.get('retailer', '').strip()
        table_name = data.get('table_name', '').strip()
        field_name = data.get('field_name', '').strip()
        exclude_condition = data.get('exclude_condition', '').strip()
        description = data.get('description', '').strip()
        is_active = data.get('is_active', True)

        if not product_line or not retailer or not table_name or not field_name or not exclude_condition:
            return JsonResponse({'success': False, 'error': 'product_line, retailer, table_name, field_name, exclude_condition은 필수입니다.'})

        now = datetime.now()
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO monitoring_missing_exclude_rules
                (product_line, retailer, table_name, field_name, exclude_condition, description,
                 is_active, created_id, updated_id, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
        """, (product_line, retailer, table_name, field_name, exclude_condition, description or None,
              is_active, request.user.username, request.user.username, now, now))
        new_id = cursor.fetchone()[0]
        conn.commit()
        cursor.close()
        conn.close()

        reload_missing_exclude_rules()
        return JsonResponse({'success': True, 'id': new_id, 'message': '예외조건이 추가되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def exclude_rules_update(request, rule_id):
    """예외조건 수정"""
    try:
        data = json.loads(request.body)
        product_line = data.get('product_line', '').strip().lower()
        retailer = data.get('retailer', '').strip()
        table_name = data.get('table_name', '').strip()
        field_name = data.get('field_name', '').strip()
        exclude_condition = data.get('exclude_condition', '').strip()
        description = data.get('description', '').strip()
        is_active = data.get('is_active', True)

        if not product_line or not retailer or not table_name or not field_name or not exclude_condition:
            return JsonResponse({'success': False, 'error': 'product_line, retailer, table_name, field_name, exclude_condition은 필수입니다.'})

        now = datetime.now()
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE monitoring_missing_exclude_rules
            SET product_line = %s, retailer = %s, table_name = %s, field_name = %s,
                exclude_condition = %s, description = %s, is_active = %s,
                updated_id = %s, updated_at = %s
            WHERE id = %s
        """, (product_line, retailer, table_name, field_name, exclude_condition, description or None,
              is_active, request.user.username, now, rule_id))
        conn.commit()
        cursor.close()
        conn.close()

        reload_missing_exclude_rules()
        return JsonResponse({'success': True, 'message': '예외조건이 수정되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def exclude_rules_delete(request, rule_id):
    """예외조건 삭제"""
    try:
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE monitoring_missing_exclude_rules
            SET is_del = true, is_active = false, updated_id = %s, updated_at = NOW()
            WHERE id = %s
        """, (request.user.username, rule_id))
        conn.commit()
        cursor.close()
        conn.close()

        reload_missing_exclude_rules()
        return JsonResponse({'success': True, 'message': '예외조건이 삭제되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def exclude_rules_toggle(request, rule_id):
    """예외조건 활성/비활성 토글"""
    try:
        now = datetime.now()
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE monitoring_missing_exclude_rules
            SET is_active = NOT is_active, updated_id = %s, updated_at = %s
            WHERE id = %s
            RETURNING is_active
        """, (request.user.username, now, rule_id))
        new_status = cursor.fetchone()[0]
        conn.commit()
        cursor.close()
        conn.close()

        reload_missing_exclude_rules()
        status = '활성화' if new_status else '비활성화'
        return JsonResponse({'success': True, 'is_active': new_status, 'message': f'예외조건이 {status}되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


# ============================================================
# 관리자 페이지 - DS 스케줄 설정 (ds_monitoring_targets)
# ============================================================

@login_required
@user_passes_test(is_admin)
def schedule_settings(request):
    """DS 스케줄 설정 페이지"""
    try:
        conn = get_ds_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT retailer_id AS id, table_name, retailer, region, korea_time, local_time,
                   country, mall_name, is_active, updated_id, updated_at
            FROM ssd_crawl_db.ds_monitoring_targets
            WHERE is_del = false
            ORDER BY retailer_id
        """)
        columns_desc = [desc[0] for desc in cursor.description]
        rows = []
        for row in cursor.fetchall():
            d = dict(zip(columns_desc, row))
            d['korea_time'] = format_time(d['korea_time'])
            d['local_time'] = format_time(d['local_time'])
            d['is_active'] = bool(d['is_active'])
            rows.append(d)
        cursor.close()
        conn.close()
    except Exception as e:
        rows = []
        log_error(e, 'db')

    context = {
        'admin_menu': 'schedule',
        'rows': rows,
    }
    return render(request, 'accounts/schedule_settings.html', context)


@login_required
@user_passes_test(is_admin)
@require_POST
def schedule_settings_create(request):
    """DS 스케줄 추가"""
    try:
        data = json.loads(request.body)
        table_name = data.get('table_name', '').strip()
        retailer = data.get('retailer', '').strip()
        region = data.get('region', '').strip()
        korea_time = data.get('korea_time', '').strip()
        local_time = data.get('local_time', '').strip()
        country = data.get('country', '').strip()
        mall_name = data.get('mall_name', '').strip()
        is_active = data.get('is_active', True)

        if not table_name or not retailer or not country or not mall_name:
            return JsonResponse({'success': False, 'error': 'table_name, retailer, country, mall_name은 필수입니다.'})

        conn = get_ds_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO ssd_crawl_db.ds_monitoring_targets
                (table_name, retailer, region, korea_time, local_time, country, mall_name, is_active,
                 updated_id, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (table_name, retailer, region or None, korea_time or None, local_time or None,
              country, mall_name, is_active, request.user.username, datetime.now()))
        new_id = cursor.lastrowid
        conn.commit()
        cursor.close()
        conn.close()

        reload_targets()
        return JsonResponse({'success': True, 'id': new_id, 'message': '스케줄이 추가되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def schedule_settings_update(request, target_id):
    """DS 스케줄 수정"""
    try:
        data = json.loads(request.body)
        table_name = data.get('table_name', '').strip()
        retailer = data.get('retailer', '').strip()
        region = data.get('region', '').strip()
        korea_time = data.get('korea_time', '').strip()
        local_time = data.get('local_time', '').strip()
        country = data.get('country', '').strip()
        mall_name = data.get('mall_name', '').strip()
        is_active = data.get('is_active', True)

        if not table_name or not retailer or not country or not mall_name:
            return JsonResponse({'success': False, 'error': 'table_name, retailer, country, mall_name은 필수입니다.'})

        conn = get_ds_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE ssd_crawl_db.ds_monitoring_targets
            SET table_name = %s, retailer = %s, region = %s,
                korea_time = %s, local_time = %s,
                country = %s, mall_name = %s, is_active = %s,
                updated_id = %s, updated_at = %s
            WHERE retailer_id = %s
        """, (table_name, retailer, region or None, korea_time or None, local_time or None,
              country, mall_name, is_active, request.user.username, datetime.now(), target_id))
        conn.commit()
        cursor.close()
        conn.close()

        reload_targets()
        return JsonResponse({'success': True, 'message': '스케줄이 수정되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def schedule_settings_delete(request, target_id):
    """DS 스케줄 삭제"""
    try:
        conn = get_ds_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE ssd_crawl_db.ds_monitoring_targets
            SET is_del = true, is_active = false, updated_id = %s, updated_at = NOW()
            WHERE retailer_id = %s
        """, (request.user.username, target_id))
        conn.commit()
        cursor.close()
        conn.close()

        reload_targets()
        return JsonResponse({'success': True, 'message': '스케줄이 삭제되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def schedule_settings_toggle(request, target_id):
    """DS 스케줄 활성/비활성 토글"""
    try:
        conn = get_ds_connection()
        cursor = conn.cursor()
        # MySQL: 현재 값 조회 후 반전
        cursor.execute("SELECT is_active FROM ssd_crawl_db.ds_monitoring_targets WHERE retailer_id = %s", (target_id,))
        current = cursor.fetchone()
        if not current:
            return JsonResponse({'success': False, 'error': '해당 스케줄을 찾을 수 없습니다.'})
        new_status = not bool(current[0])
        cursor.execute("""
            UPDATE ssd_crawl_db.ds_monitoring_targets
            SET is_active = %s, updated_id = %s, updated_at = %s
            WHERE retailer_id = %s
        """, (new_status, request.user.username, datetime.now(), target_id))
        conn.commit()
        cursor.close()
        conn.close()

        reload_targets()
        status = '활성화' if new_status else '비활성화'
        return JsonResponse({'success': True, 'is_active': new_status, 'message': f'스케줄이 {status}되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


# ============================================================
# 관리자 페이지 - DX 수집 스케줄 설정 (monitoring_collection_schedule)
# ============================================================

@login_required
@user_passes_test(is_admin)
def dx_schedule_settings(request):
    """DX 수집 스케줄 설정 페이지"""
    try:
        with dx_connection() as (conn, cursor):
            cursor.execute(f"""
                SELECT id, check_group, check_type, check_name, category,
                       schedule_type, schedule_value, us_start_hour, retailer,
                       expected_count, country, collection_duration_min,
                       view_table_name, sort_order, description,
                       is_active, updated_id, updated_at
                FROM {dx_table('monitoring_collection_schedule')}
                WHERE is_del = 0
                ORDER BY sort_order, id
            """)
            columns_desc = [desc[0] for desc in cursor.description]
            rows = [dict(zip(columns_desc, row)) for row in cursor.fetchall()]
    except Exception as e:
        rows = []
        log_error(e, 'db')

    # datetime → 문자열 변환 (JSON 직렬화용)
    for r in rows:
        if r.get('updated_at') and hasattr(r['updated_at'], 'strftime'):
            r['updated_at'] = r['updated_at'].strftime('%Y-%m-%d %H:%M')

    import json as json_mod
    context = {
        'admin_menu': 'dx_schedule',
        'rows': json_mod.dumps(rows, ensure_ascii=False),
    }
    return render(request, 'accounts/dx_schedule_settings.html', context)


@login_required
@user_passes_test(is_admin)
def dx_schedule_settings_form(request, schedule_id=None):
    """DX 수집 스케줄 추가/수정 폼 페이지"""
    row = None
    if schedule_id:
        try:
            with dx_connection() as (conn, cursor):
                cursor.execute(f"""
                    SELECT id, check_group, check_type, check_name, category,
                           schedule_type, schedule_value, us_start_hour, retailer,
                           expected_count, country, collection_duration_min,
                           view_table_name, sort_order, description, is_active
                    FROM {dx_table('monitoring_collection_schedule')}
                    WHERE id = %s AND is_del = 0
                """, [schedule_id])
                cols = [desc[0] for desc in cursor.description]
                result = cursor.fetchone()
                if result:
                    row = dict(zip(cols, result))
        except Exception as e:
            log_error(e, 'db')

    context = {
        'admin_menu': 'dx_schedule',
        'row': row,
        'is_edit': schedule_id is not None,
    }
    return render(request, 'accounts/dx_schedule_form.html', context)


@login_required
@user_passes_test(is_admin)
@require_POST
def dx_schedule_settings_create(request):
    """DX 수집 스케줄 추가"""
    try:
        data = json.loads(request.body)
        check_group = data.get('check_group', '').strip()
        check_type = data.get('check_type', '').strip()
        check_name = data.get('check_name', '').strip()
        category = data.get('category', '').strip()
        schedule_type = data.get('schedule_type', '').strip()
        schedule_value = data.get('schedule_value', '').strip()
        us_start_hour = data.get('us_start_hour')
        retailer = data.get('retailer', '').strip()
        expected_count = data.get('expected_count')
        country = data.get('country', '').strip()
        collection_duration_min = data.get('collection_duration_min')
        view_table_name = data.get('view_table_name', '').strip()
        sort_order = data.get('sort_order')
        description = data.get('description', '').strip()
        is_active = data.get('is_active', True)

        if not check_type:
            return JsonResponse({'success': False, 'error': 'check_type은 필수입니다.'})
        if not category:
            return JsonResponse({'success': False, 'error': 'category는 필수입니다.'})
        if not schedule_type:
            return JsonResponse({'success': False, 'error': 'schedule_type은 필수입니다.'})
        if not country:
            return JsonResponse({'success': False, 'error': 'country는 필수입니다.'})
        if collection_duration_min is None or collection_duration_min == '':
            return JsonResponse({'success': False, 'error': 'collection_duration_min은 필수입니다.'})

        now = datetime.now()

        with dx_connection() as (conn, cursor):
            cursor.execute(f"""
                INSERT INTO {dx_table('monitoring_collection_schedule')}
                    (check_group, check_type, check_name, category,
                     schedule_type, schedule_value, us_start_hour, retailer,
                     expected_count, country, collection_duration_min,
                     view_table_name, sort_order, description, is_active,
                     created_at, created_id, updated_id, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
            """, (check_group or None, check_type, check_name or None, category,
                  schedule_type, schedule_value or None, us_start_hour, retailer or None,
                  expected_count, country, collection_duration_min,
                  view_table_name or None, sort_order if sort_order is not None else 0,
                  description or None, is_active,
                  now, request.user.username,
                  request.user.username, now))
            new_id = cursor.fetchone()[0]
            conn.commit()

        reload_schedules()
        return JsonResponse({'success': True, 'id': new_id, 'message': '스케줄이 추가되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def dx_schedule_settings_update(request, schedule_id):
    """DX 수집 스케줄 수정"""
    try:
        data = json.loads(request.body)
        check_group = data.get('check_group', '').strip()
        check_type = data.get('check_type', '').strip()
        check_name = data.get('check_name', '').strip()
        category = data.get('category', '').strip()
        schedule_type = data.get('schedule_type', '').strip()
        schedule_value = data.get('schedule_value', '').strip()
        us_start_hour = data.get('us_start_hour')
        retailer = data.get('retailer', '').strip()
        expected_count = data.get('expected_count')
        country = data.get('country', '').strip()
        collection_duration_min = data.get('collection_duration_min')
        view_table_name = data.get('view_table_name', '').strip()
        sort_order = data.get('sort_order')
        description = data.get('description', '').strip()
        is_active = data.get('is_active', True)

        if not check_type:
            return JsonResponse({'success': False, 'error': 'check_type은 필수입니다.'})
        if not category:
            return JsonResponse({'success': False, 'error': 'category는 필수입니다.'})
        if not schedule_type:
            return JsonResponse({'success': False, 'error': 'schedule_type은 필수입니다.'})
        if not country:
            return JsonResponse({'success': False, 'error': 'country는 필수입니다.'})
        if collection_duration_min is None or collection_duration_min == '':
            return JsonResponse({'success': False, 'error': 'collection_duration_min은 필수입니다.'})

        with dx_connection() as (conn, cursor):
            cursor.execute(f"""
                UPDATE {dx_table('monitoring_collection_schedule')}
                SET check_group = %s, check_type = %s, check_name = %s, category = %s,
                    schedule_type = %s, schedule_value = %s, us_start_hour = %s,
                    retailer = %s, expected_count = %s, country = %s,
                    collection_duration_min = %s, view_table_name = %s,
                    sort_order = %s, description = %s, is_active = %s,
                    updated_id = %s, updated_at = %s
                WHERE id = %s
            """, (check_group or None, check_type, check_name or None, category,
                  schedule_type, schedule_value or None, us_start_hour,
                  retailer or None, expected_count, country,
                  collection_duration_min, view_table_name or None,
                  sort_order if sort_order is not None else 0,
                  description or None, is_active,
                  request.user.username, datetime.now(), schedule_id))
            conn.commit()

        reload_schedules()
        return JsonResponse({'success': True, 'message': '스케줄이 수정되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def dx_schedule_settings_delete(request, schedule_id):
    """DX 수집 스케줄 삭제"""
    try:
        with dx_connection() as (conn, cursor):
            cursor.execute(f"""
                UPDATE {dx_table('monitoring_collection_schedule')}
                SET is_del = 1, is_active = false, updated_id = %s, updated_at = %s
                WHERE id = %s
            """, (request.user.username, datetime.now(), schedule_id))
            conn.commit()

        reload_schedules()
        return JsonResponse({'success': True, 'message': '스케줄이 삭제되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def dx_schedule_settings_toggle(request, schedule_id):
    """DX 수집 스케줄 활성/비활성 토글"""
    try:
        with dx_connection() as (conn, cursor):
            cursor.execute(f"""
                UPDATE {dx_table('monitoring_collection_schedule')}
                SET is_active = NOT is_active, updated_id = %s, updated_at = %s
                WHERE id = %s
                RETURNING is_active
            """, (request.user.username, datetime.now(), schedule_id))
            result = cursor.fetchone()
            if not result:
                return JsonResponse({'success': False, 'error': '해당 스케줄을 찾을 수 없습니다.'})
            new_status = result[0]
            conn.commit()

        reload_schedules()
        status = '활성화' if new_status else '비활성화'
        return JsonResponse({'success': True, 'is_active': new_status, 'message': f'스케줄이 {status}되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


# =====================================================
# DS 이상치 원인 옵션 관리
# =====================================================

@login_required
@user_passes_test(is_admin)
def anomaly_causes(request):
    """이상치 원인 옵션 관리 페이지"""
    try:
        conn = get_ds_connection()
        cursor = conn.cursor()

        # 필터링
        retailer_filter = request.GET.get('retailer', '')

        # 원인 옵션 목록 조회 (JOIN으로 retailer 이름 가져오기)
        if retailer_filter:
            cursor.execute("""
                SELECT o.option_id, t.retailer, o.option_name, o.sort_order, o.is_active, o.created_at, o.retailer_id
                FROM ssd_crawl_db.ds_monitoring_anomaly_causes_options o
                JOIN ssd_crawl_db.ds_monitoring_targets t ON o.retailer_id = t.retailer_id
                WHERE t.retailer = %s
                ORDER BY o.sort_order, o.option_id
            """, (retailer_filter,))
        else:
            cursor.execute("""
                SELECT o.option_id, t.retailer, o.option_name, o.sort_order, o.is_active, o.created_at, o.retailer_id
                FROM ssd_crawl_db.ds_monitoring_anomaly_causes_options o
                JOIN ssd_crawl_db.ds_monitoring_targets t ON o.retailer_id = t.retailer_id
                ORDER BY t.sort_order, t.retailer, o.sort_order, o.option_id
            """)

        causes = []
        for row in cursor.fetchall():
            causes.append({
                'option_id': row[0],
                'retailer': row[1],
                'option_name': row[2],
                'sort_order': row[3],
                'is_active': row[4],
                'created_at': row[5],
                'retailer_id': row[6]
            })

        # 모니터링 대상 리테일러 목록 (필터 및 추가용)
        cursor.execute("""
            SELECT retailer_id, retailer FROM ssd_crawl_db.ds_monitoring_targets
            WHERE is_active = 1
            ORDER BY sort_order, retailer
        """)
        all_retailers = [{'id': row[0], 'name': row[1]} for row in cursor.fetchall()]
        retailers = [r['name'] for r in all_retailers]

        cursor.close()
        conn.close()

        return render(request, 'accounts/anomaly_causes.html', {
            'causes': causes,
            'retailers': retailers,
            'all_retailers': all_retailers,
            'retailer_filter': retailer_filter,
            'total_count': len(causes),
            'admin_menu': 'anomaly_causes'
        })
    except Exception as e:
        log_error(e)
        messages.error(request, '처리 중 오류가 발생했습니다.')
        return render(request, 'accounts/anomaly_causes.html', {
            'causes': [],
            'retailers': [],
            'all_retailers': [],
            'retailer_filter': '',
            'total_count': 0,
            'admin_menu': 'anomaly_causes'
        })


@login_required
@user_passes_test(is_admin)
@require_POST
def anomaly_causes_create(request):
    """이상치 원인 옵션 추가"""
    try:
        data = json.loads(request.body)
        retailer_id = data.get('retailer_id')
        option_name = data.get('option_name')
        sort_order = data.get('sort_order', 0)

        if not retailer_id or not option_name:
            return JsonResponse({'success': False, 'error': '리테일러와 원인 옵션은 필수입니다.'})

        conn = get_ds_connection()
        cursor = conn.cursor()
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        # 중복 체크
        cursor.execute("""
            SELECT option_id FROM ssd_crawl_db.ds_monitoring_anomaly_causes_options
            WHERE retailer_id = %s AND option_name = %s
        """, (retailer_id, option_name))
        if cursor.fetchone():
            cursor.close()
            conn.close()
            return JsonResponse({'success': False, 'error': '이미 등록된 원인 옵션입니다.'})

        cursor.execute("""
            INSERT INTO ssd_crawl_db.ds_monitoring_anomaly_causes_options
            (retailer_id, option_name, sort_order, is_active, created_at)
            VALUES (%s, %s, %s, 1, %s)
        """, (retailer_id, option_name, sort_order, now))
        conn.commit()
        cursor.close()
        conn.close()

        return JsonResponse({'success': True, 'message': '원인 옵션이 추가되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def anomaly_causes_update(request, cause_id):
    """이상치 원인 옵션 수정"""
    try:
        data = json.loads(request.body)
        option_name = data.get('option_name')
        sort_order = data.get('sort_order', 0)

        if not option_name:
            return JsonResponse({'success': False, 'error': '원인 옵션은 필수입니다.'})

        conn = get_ds_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE ssd_crawl_db.ds_monitoring_anomaly_causes_options
            SET option_name = %s, sort_order = %s
            WHERE option_id = %s
        """, (option_name, sort_order, cause_id))
        conn.commit()
        cursor.close()
        conn.close()

        return JsonResponse({'success': True, 'message': '원인 옵션이 수정되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def anomaly_causes_delete(request, cause_id):
    """이상치 원인 옵션 삭제"""
    try:
        conn = get_ds_connection()
        cursor = conn.cursor()
        cursor.execute("""
            DELETE FROM ssd_crawl_db.ds_monitoring_anomaly_causes_options
            WHERE option_id = %s
        """, (cause_id,))
        conn.commit()
        cursor.close()
        conn.close()

        return JsonResponse({'success': True, 'message': '원인 옵션이 삭제되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def anomaly_causes_toggle(request, cause_id):
    """이상치 원인 옵션 활성/비활성 토글"""
    try:
        conn = get_ds_connection()
        cursor = conn.cursor()

        # 현재 상태 조회
        cursor.execute("""
            SELECT is_active FROM ssd_crawl_db.ds_monitoring_anomaly_causes_options
            WHERE option_id = %s
        """, (cause_id,))
        row = cursor.fetchone()
        if not row:
            cursor.close()
            conn.close()
            return JsonResponse({'success': False, 'error': '해당 원인 옵션을 찾을 수 없습니다.'})

        new_status = 0 if row[0] else 1
        cursor.execute("""
            UPDATE ssd_crawl_db.ds_monitoring_anomaly_causes_options
            SET is_active = %s
            WHERE option_id = %s
        """, (new_status, cause_id))
        conn.commit()
        cursor.close()
        conn.close()

        status = '활성화' if new_status else '비활성화'
        return JsonResponse({'success': True, 'is_active': new_status, 'message': f'원인 옵션이 {status}되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


# ============================================================
# 관리자 페이지 - 문서 카테고리 관리 (monitoring_document_categories)
# ============================================================

@login_required
@user_passes_test(is_admin)
def document_categories(request):
    """문서 카테고리 관리 페이지"""
    try:
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT category_id, category_name, description, sort_order,
                   is_active, created_id, created_at, updated_id, updated_at, category_type
            FROM monitoring_document_categories
            WHERE is_del = false
            ORDER BY sort_order, created_at
        """)
        columns_desc = [desc[0] for desc in cursor.description]
        rows = [dict(zip(columns_desc, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
    except Exception as e:
        rows = []
        log_error(e, 'db')

    context = {
        'admin_menu': 'document_categories',
        'rows': rows,
    }
    return render(request, 'accounts/document_categories.html', context)


@login_required
@user_passes_test(is_admin)
def document_category_edit(request, category_id=None):
    """문서 카테고리 추가/편집 페이지"""
    category = None
    next_sort_order = 1

    try:
        conn = get_dx_connection()
        cursor = conn.cursor()

        if category_id:
            cursor.execute("""
                SELECT category_id, category_name, description, sort_order,
                       is_active, template_content, object_document_id, category_type
                FROM monitoring_document_categories
                WHERE category_id = %s AND is_del = false
            """, (category_id,))
            row = cursor.fetchone()
            if row:
                category = {
                    'category_id': row[0],
                    'category_name': row[1],
                    'description': row[2],
                    'sort_order': row[3],
                    'is_active': row[4],
                    'template_content': row[5] or '',
                    'object_document_id': row[6] or '',
                    'category_type': row[7] or 1,
                }

        cursor.execute("""
            SELECT COALESCE(MAX(sort_order), 0) FROM monitoring_document_categories WHERE is_del = false
        """)
        next_sort_order = cursor.fetchone()[0] + 1

        cursor.close()
        conn.close()
    except Exception as e:
        log_error(e, 'db')

    context = {
        'admin_menu': 'document_categories',
        'category': category,
        'is_new': category_id is None,
        'next_sort_order': next_sort_order,
    }
    return render(request, 'accounts/document_category_edit.html', context)


@login_required
@user_passes_test(is_admin)
@require_POST
def document_categories_create(request):
    """문서 카테고리 추가"""
    import boto3
    try:
        data = json.loads(request.body)
        category_name = data.get('category_name', '').strip()
        description = data.get('description', '').strip()
        sort_order = data.get('sort_order', 1)
        is_active = data.get('is_active', True)
        template_content = data.get('template_content', '').strip()
        object_document_id = data.get('object_document_id', '').strip()
        category_type = data.get('category_type', 1)

        if not category_name:
            return JsonResponse({'success': False, 'error': '카테고리명은 필수입니다.'})

        if sort_order < 1:
            return JsonResponse({'success': False, 'error': '순서는 1 이상이어야 합니다.'})

        now = datetime.now()
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO monitoring_document_categories
                (category_name, description, sort_order, is_active, template_content,
                 object_document_id, category_type, created_id, created_at, updated_id, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING category_id
        """, (category_name, description or None, sort_order, is_active,
              template_content or None, object_document_id or None, category_type,
              request.user.username, now, request.user.username, now))
        new_id = cursor.fetchone()[0]
        # 고아 파일 정리 (에디터에서 삭제된 이미지)
        cleanup_orphan_files(cursor, object_document_id, template_content, request.user.username)
        conn.commit()
        cursor.close()
        conn.close()

        return JsonResponse({'success': True, 'id': new_id, 'message': '카테고리가 추가되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def document_categories_update(request, category_id):
    """문서 카테고리 수정"""
    import boto3
    try:
        data = json.loads(request.body)
        category_name = data.get('category_name', '').strip()
        description = data.get('description', '').strip()
        sort_order = data.get('sort_order', 1)
        is_active = data.get('is_active', True)
        template_content = data.get('template_content', '').strip()
        object_document_id = data.get('object_document_id', '').strip()
        category_type = data.get('category_type', 1)

        if not category_name:
            return JsonResponse({'success': False, 'error': '카테고리명은 필수입니다.'})

        if sort_order < 1:
            return JsonResponse({'success': False, 'error': '순서는 1 이상이어야 합니다.'})

        now = datetime.now()
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE monitoring_document_categories
            SET category_name = %s, description = %s, sort_order = %s, is_active = %s,
                template_content = %s, object_document_id = %s, category_type = %s,
                updated_id = %s, updated_at = %s
            WHERE category_id = %s
        """, (category_name, description or None, sort_order, is_active,
              template_content or None, object_document_id or None, category_type,
              request.user.username, now, category_id))
        # 고아 파일 정리 (에디터에서 삭제된 이미지)
        cleanup_orphan_files(cursor, object_document_id, template_content, request.user.username)
        conn.commit()
        cursor.close()
        conn.close()

        return JsonResponse({'success': True, 'message': '카테고리가 수정되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def document_categories_delete(request, category_id):
    """문서 카테고리 삭제"""
    import boto3
    try:
        conn = get_dx_connection()
        cursor = conn.cursor()

        # 카테고리의 object_document_id 조회
        cursor.execute("""
            SELECT object_document_id FROM monitoring_document_categories
            WHERE category_id = %s
        """, (category_id,))
        row = cursor.fetchone()
        obj_doc_id = row[0] if row else None

        # 카테고리 soft delete
        cursor.execute("""
            UPDATE monitoring_document_categories
            SET is_del = true, is_active = false, updated_id = %s, updated_at = %s
            WHERE category_id = %s
        """, (request.user.username, datetime.now(), category_id))

        # 연결된 S3 파일 삭제
        if obj_doc_id:
            cursor.execute("""
                SELECT file_name, file_path FROM monitoring_files
                WHERE object_document_id = %s AND is_del = false
            """, (obj_doc_id,))
            files = cursor.fetchall()

            cursor.execute("""
                UPDATE monitoring_files SET is_del = true, updated_id = %s, updated_at = %s
                WHERE object_document_id = %s AND is_del = false
            """, (request.user.username, datetime.now(), obj_doc_id))

            if files:
                try:
                    s3_client = boto3.client(
                        's3',
                        region_name=S3_CONFIG['region'],
                        aws_access_key_id=S3_CONFIG['access_key'],
                        aws_secret_access_key=S3_CONFIG['secret_key']
                    )
                    for f in files:
                        s3_key = f'{f[1]}/{f[0]}'
                        s3_client.delete_object(Bucket=S3_CONFIG['bucket'], Key=s3_key)
                except Exception:
                    pass

        conn.commit()
        cursor.close()
        conn.close()

        return JsonResponse({'success': True, 'message': '카테고리가 삭제되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def document_categories_toggle(request, category_id):
    """문서 카테고리 활성/비활성 토글"""
    try:
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE monitoring_document_categories
            SET is_active = NOT is_active, updated_id = %s, updated_at = %s
            WHERE category_id = %s
            RETURNING is_active
        """, (request.user.username, datetime.now(), category_id))
        result = cursor.fetchone()
        if not result:
            cursor.close()
            conn.close()
            return JsonResponse({'success': False, 'error': '해당 카테고리를 찾을 수 없습니다.'})
        new_status = result[0]
        conn.commit()
        cursor.close()
        conn.close()

        status = '활성화' if new_status else '비활성화'
        return JsonResponse({'success': True, 'is_active': new_status, 'message': f'카테고리가 {status}되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


# ============================================================
# 관리자 페이지 - DS 문서 카테고리 관리 (ds_monitoring_document_categories)
# ============================================================
from apps.common.ds.files import ds_cleanup_orphan_files


@login_required
@user_passes_test(is_admin)
def ds_document_categories(request):
    """DS 문서 카테고리 관리 페이지"""
    try:
        conn = get_ds_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT category_id, category_name, description, sort_order,
                   is_active, created_id, created_at, updated_id, updated_at, category_type
            FROM ssd_crawl_db.ds_monitoring_document_categories
            WHERE is_del = 0
            ORDER BY sort_order, created_at
        """)
        columns_desc = [desc[0] for desc in cursor.description]
        rows = [dict(zip(columns_desc, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
    except Exception as e:
        rows = []
        log_error(e, 'db')

    context = {
        'admin_menu': 'ds_document_categories',
        'is_ds_document': True,
        'rows': rows,
    }
    return render(request, 'accounts/document_categories.html', context)


@login_required
@user_passes_test(is_admin)
def ds_document_category_edit(request, category_id=None):
    """DS 문서 카테고리 추가/편집 페이지"""
    category = None
    next_sort_order = 1

    try:
        conn = get_ds_connection()
        cursor = conn.cursor()

        if category_id:
            cursor.execute("""
                SELECT category_id, category_name, description, sort_order,
                       is_active, template_content, object_document_id, category_type
                FROM ssd_crawl_db.ds_monitoring_document_categories
                WHERE category_id = %s AND is_del = 0
            """, (category_id,))
            row = cursor.fetchone()
            if row:
                category = {
                    'category_id': row[0],
                    'category_name': row[1],
                    'description': row[2],
                    'sort_order': row[3],
                    'is_active': row[4],
                    'template_content': row[5] or '',
                    'object_document_id': row[6] or '',
                    'category_type': row[7] or 1,
                }

        cursor.execute("""
            SELECT COALESCE(MAX(sort_order), 0) FROM ssd_crawl_db.ds_monitoring_document_categories WHERE is_del = 0
        """)
        next_sort_order = cursor.fetchone()[0] + 1

        cursor.close()
        conn.close()
    except Exception as e:
        log_error(e, 'db')

    context = {
        'admin_menu': 'ds_document_categories',
        'is_ds_document': True,
        'category': category,
        'is_new': category_id is None,
        'next_sort_order': next_sort_order,
    }
    return render(request, 'accounts/document_category_edit.html', context)


@login_required
@user_passes_test(is_admin)
@require_POST
def ds_document_categories_create(request):
    """DS 문서 카테고리 추가"""
    import boto3
    try:
        data = json.loads(request.body)
        category_name = data.get('category_name', '').strip()
        description = data.get('description', '').strip()
        sort_order = data.get('sort_order', 1)
        is_active = data.get('is_active', True)
        template_content = data.get('template_content', '').strip()
        object_document_id = data.get('object_document_id', '').strip()
        category_type = data.get('category_type', 1)

        if not category_name:
            return JsonResponse({'success': False, 'error': '카테고리명은 필수입니다.'})

        if sort_order < 1:
            return JsonResponse({'success': False, 'error': '순서는 1 이상이어야 합니다.'})

        now = datetime.now()
        conn = get_ds_connection()
        cursor = conn.cursor()

        new_id = generate_ds_id(cursor, 'ssd_crawl_db.ds_monitoring_document_categories', 'category_id')
        cursor.execute("""
            INSERT INTO ssd_crawl_db.ds_monitoring_document_categories
                (category_id, category_name, description, sort_order, is_active, template_content,
                 object_document_id, category_type, created_id, created_at, updated_id, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (new_id, category_name, description or None, sort_order, 1 if is_active else 0,
              template_content or None, object_document_id or None, category_type,
              request.user.username, now, request.user.username, now))

        ds_cleanup_orphan_files(cursor, object_document_id, template_content, request.user.username)
        conn.commit()
        cursor.close()
        conn.close()

        return JsonResponse({'success': True, 'id': new_id, 'message': '카테고리가 추가되었습니다.'})
    except Exception as e:
        return safe_error(e, 'save')


@login_required
@user_passes_test(is_admin)
@require_POST
def ds_document_categories_update(request, category_id):
    """DS 문서 카테고리 수정"""
    import boto3
    try:
        data = json.loads(request.body)
        category_name = data.get('category_name', '').strip()
        description = data.get('description', '').strip()
        sort_order = data.get('sort_order', 1)
        is_active = data.get('is_active', True)
        template_content = data.get('template_content', '').strip()
        object_document_id = data.get('object_document_id', '').strip()
        category_type = data.get('category_type', 1)

        if not category_name:
            return JsonResponse({'success': False, 'error': '카테고리명은 필수입니다.'})

        if sort_order < 1:
            return JsonResponse({'success': False, 'error': '순서는 1 이상이어야 합니다.'})

        now = datetime.now()
        conn = get_ds_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE ssd_crawl_db.ds_monitoring_document_categories
            SET category_name = %s, description = %s, sort_order = %s, is_active = %s,
                template_content = %s, object_document_id = %s, category_type = %s,
                updated_id = %s, updated_at = %s
            WHERE category_id = %s
        """, (category_name, description or None, sort_order, 1 if is_active else 0,
              template_content or None, object_document_id or None, category_type,
              request.user.username, now, category_id))

        ds_cleanup_orphan_files(cursor, object_document_id, template_content, request.user.username)
        conn.commit()
        cursor.close()
        conn.close()

        return JsonResponse({'success': True, 'message': '카테고리가 수정되었습니다.'})
    except Exception as e:
        return safe_error(e, 'update')


@login_required
@user_passes_test(is_admin)
@require_POST
def ds_document_categories_delete(request, category_id):
    """DS 문서 카테고리 삭제"""
    import boto3
    try:
        conn = get_ds_connection()
        cursor = conn.cursor()

        cursor.execute("""
            SELECT object_document_id FROM ssd_crawl_db.ds_monitoring_document_categories
            WHERE category_id = %s
        """, (category_id,))
        row = cursor.fetchone()
        obj_doc_id = row[0] if row else None

        cursor.execute("""
            UPDATE ssd_crawl_db.ds_monitoring_document_categories
            SET is_del = 1, is_active = 0, updated_id = %s, updated_at = %s
            WHERE category_id = %s
        """, (request.user.username, datetime.now(), category_id))

        if obj_doc_id:
            cursor.execute("""
                SELECT file_name, file_path FROM ssd_crawl_db.ds_monitoring_document_files
                WHERE object_document_id = %s AND is_del = 0
            """, (obj_doc_id,))
            files = cursor.fetchall()

            cursor.execute("""
                UPDATE ssd_crawl_db.ds_monitoring_document_files
                SET is_del = 1, updated_id = %s, updated_at = %s
                WHERE object_document_id = %s AND is_del = 0
            """, (request.user.username, datetime.now(), obj_doc_id))

            if files:
                try:
                    s3_client = boto3.client(
                        's3',
                        region_name=S3_CONFIG['region'],
                        aws_access_key_id=S3_CONFIG['access_key'],
                        aws_secret_access_key=S3_CONFIG['secret_key']
                    )
                    for f in files:
                        s3_key = f'{f[1]}/{f[0]}'
                        s3_client.delete_object(Bucket=S3_CONFIG['bucket'], Key=s3_key)
                except Exception:
                    pass

        conn.commit()
        cursor.close()
        conn.close()

        return JsonResponse({'success': True, 'message': '카테고리가 삭제되었습니다.'})
    except Exception as e:
        return safe_error(e, 'delete')


@login_required
@user_passes_test(is_admin)
@require_POST
def ds_document_categories_toggle(request, category_id):
    """DS 문서 카테고리 활성/비활성 토글"""
    try:
        conn = get_ds_connection()
        cursor = conn.cursor()

        cursor.execute("""
            SELECT is_active FROM ssd_crawl_db.ds_monitoring_document_categories
            WHERE category_id = %s AND is_del = 0
        """, (category_id,))
        result = cursor.fetchone()
        if not result:
            cursor.close()
            conn.close()
            return JsonResponse({'success': False, 'error': '해당 카테고리를 찾을 수 없습니다.'})

        new_status = 0 if result[0] else 1
        cursor.execute("""
            UPDATE ssd_crawl_db.ds_monitoring_document_categories
            SET is_active = %s, updated_id = %s, updated_at = %s
            WHERE category_id = %s
        """, (new_status, request.user.username, datetime.now(), category_id))
        conn.commit()
        cursor.close()
        conn.close()

        status = '활성화' if new_status else '비활성화'
        return JsonResponse({'success': True, 'is_active': bool(new_status), 'message': f'카테고리가 {status}되었습니다.'})
    except Exception as e:
        return safe_error(e, 'update')


# ============================================================
# 관리자 페이지 - DX 검증 규칙 (monitoring_validation_rules)
# ============================================================

@login_required
@user_passes_test(is_admin)
def category_rules(request):
    """카테고리 검증 규칙 관리 페이지"""
    from apps.common.constants import VALIDATION_TYPE_LABELS
    context = {
        'admin_menu': 'category_rules',
        'validation_type_labels': VALIDATION_TYPE_LABELS,
    }
    return render(request, 'accounts/category_rules.html', context)


@login_required
@user_passes_test(is_admin)
def category_rules_edit(request, rule_id=None):
    """카테고리 검증 규칙 추가/편집 페이지"""
    from apps.common.constants import VALIDATION_TYPE_LABELS
    context = {
        'admin_menu': 'category_rules',
        'rule_id': rule_id,
        'validation_type_labels': VALIDATION_TYPE_LABELS,
    }
    return render(request, 'accounts/category_rules_edit.html', context)


# ── 검증 규칙 API (monitoring_validation_rules) ──

_RULE_COLUMNS = [
    'id', 'rule_type', 'section_code', 'section_name', 'detail_code', 'detail_name',
    'table_name', 'date_column', 'product_line', 'retailer',
    'field1', 'field2', 'validation_type', 'check_column', 'check_type',
    'comparison_type', 'threshold', 'threshold_pct', 'threshold_min',
    'error_message', 'display_columns', 'select_fields', 'query', 'query_detail',
    'sort_order', 'is_active', 'created_at', 'created_id', 'updated_at', 'updated_id'
]

_RULE_SELECT = """
    SELECT id, rule_type, section_code, section_name, detail_code, detail_name,
           table_name, date_column, product_line, retailer,
           field1, field2, validation_type, check_column, check_type,
           comparison_type, threshold, threshold_pct, threshold_min,
           error_message, display_columns, select_fields, query, query_detail,
           sort_order, is_active, created_at, created_id, updated_at, updated_id
    FROM monitoring_validation_rules
"""


@login_required
@user_passes_test(is_admin)
def category_rules_list_api(request):
    """검증 규칙 목록 조회 API"""
    section = request.GET.get('section', '')
    rule_type = request.GET.get('rule_type', '')

    try:
        conn = get_dx_connection()
        cursor = conn.cursor()

        conditions = []
        params = []
        if rule_type:
            conditions.append("rule_type = %s")
            params.append(rule_type)
        if section:
            conditions.append("section_code = %s")
            params.append(section)

        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        cursor.execute(_RULE_SELECT + where + " ORDER BY rule_type, sort_order, id", params)

        rules = []
        for row in cursor.fetchall():
            rule = dict(zip(_RULE_COLUMNS, row))
            rule['created_at'] = str(rule['created_at']) if rule['created_at'] else None
            rule['updated_at'] = str(rule['updated_at']) if rule['updated_at'] else None
            # numeric 타입을 float로 변환
            if rule['threshold_pct'] is not None:
                rule['threshold_pct'] = float(rule['threshold_pct'])
            rules.append(rule)

        cursor.execute("""
            SELECT DISTINCT section_code, section_name
            FROM monitoring_validation_rules
            ORDER BY section_code
        """)
        sections = [{'value': r[0], 'label': r[1]} for r in cursor.fetchall()]

        # rule_type별 건수
        cursor.execute("""
            SELECT rule_type, COUNT(*) FROM monitoring_validation_rules GROUP BY rule_type
        """)
        type_counts = {r[0]: r[1] for r in cursor.fetchall()}

        cursor.close()
        conn.close()

        return JsonResponse({
            'rules': rules,
            'total': len(rules),
            'sections': sections,
            'type_counts': type_counts,
        })

    except Exception as e:
        return safe_error(e)


@login_required
@user_passes_test(is_admin)
@require_POST
def category_rules_save_api(request):
    """검증 규칙 저장 (신규/수정) API"""
    from apps.common.monitoring_cache import invalidate_monitoring_cache
    invalidate_monitoring_cache()
    try:
        data = json.loads(request.body)
        rule_id = data.get('id')
        user_id = data.get('user_id', 'system')
        now = datetime.now()

        conn = get_dx_connection()
        cursor = conn.cursor()

        if rule_id:
            cursor.execute("""
                UPDATE monitoring_validation_rules
                SET section_code = %s, section_name = %s, detail_code = %s, detail_name = %s,
                    table_name = %s, date_column = %s, product_line = %s, retailer = %s,
                    field1 = %s, field2 = %s, validation_type = %s,
                    check_column = %s, check_type = %s, comparison_type = %s,
                    threshold = %s, threshold_pct = %s, threshold_min = %s,
                    error_message = %s, display_columns = %s, select_fields = %s,
                    query = %s, query_detail = %s,
                    sort_order = %s, is_active = %s, updated_at = %s, updated_id = %s
                WHERE id = %s
            """, (
                data['section_code'], data['section_name'], data['detail_code'], data['detail_name'],
                data['table_name'], data.get('date_column'), data.get('product_line'), data.get('retailer', 'all'),
                data.get('field1'), data.get('field2'), data.get('validation_type'),
                data.get('check_column'), data.get('check_type'), data.get('comparison_type'),
                data.get('threshold'), data.get('threshold_pct'), data.get('threshold_min'),
                data.get('error_message'), data.get('display_columns'), data.get('select_fields'),
                data['query'], data.get('query_detail'),
                data.get('sort_order', 0), data.get('is_active', True), now, user_id,
                rule_id
            ))
        else:
            cursor.execute("""
                INSERT INTO monitoring_validation_rules (
                    rule_type, section_code, section_name, detail_code, detail_name,
                    table_name, date_column, product_line, retailer,
                    field1, field2, validation_type,
                    check_column, check_type, comparison_type,
                    threshold, threshold_pct, threshold_min,
                    error_message, display_columns, select_fields,
                    query, query_detail,
                    sort_order, is_active, created_at, created_id
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, true, %s, %s)
            """, (
                data['rule_type'], data['section_code'], data['section_name'], data['detail_code'], data['detail_name'],
                data['table_name'], data.get('date_column'), data.get('product_line'), data.get('retailer', 'all'),
                data.get('field1'), data.get('field2'), data.get('validation_type'),
                data.get('check_column'), data.get('check_type'), data.get('comparison_type'),
                data.get('threshold'), data.get('threshold_pct'), data.get('threshold_min'),
                data.get('error_message'), data.get('display_columns'), data.get('select_fields'),
                data['query'], data.get('query_detail'),
                data.get('sort_order', 0), now, user_id
            ))

        conn.commit()
        cursor.close()
        conn.close()

        return JsonResponse({'success': True, 'id': rule_id})

    except Exception as e:
        return safe_error(e)
    finally:
        invalidate_monitoring_cache()


@login_required
@user_passes_test(is_admin)
@require_POST
def category_rules_delete_api(request):
    """검증 규칙 삭제 API"""
    from apps.common.monitoring_cache import invalidate_monitoring_cache
    invalidate_monitoring_cache()
    try:
        data = json.loads(request.body)
        rule_id = data.get('id')

        conn = get_dx_connection()
        cursor = conn.cursor()

        cursor.execute("DELETE FROM monitoring_validation_rules WHERE id = %s", [rule_id])

        conn.commit()
        cursor.close()
        conn.close()

        return JsonResponse({'success': True})

    except Exception as e:
        return safe_error(e)
    finally:
        invalidate_monitoring_cache()


# ============================================================
# 이메일 수신자 관리
# ============================================================

@login_required
@user_passes_test(is_admin)
def email_config(request):
    """1단계 — 그룹 목록 페이지"""
    from apps.common.email_config import EMAIL_CONFIG_KEYS

    table = dx_table('monitoring_email_recipients')
    try:
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            SELECT config_key, COUNT(*) as cnt
            FROM {table}
            WHERE is_del = 0 AND is_active = true
            GROUP BY config_key
        """)
        count_map = {row[0]: row[1] for row in cursor.fetchall()}
        cursor.close()
        conn.close()
    except Exception as e:
        count_map = {}
        log_error(e, 'db')

    groups = []
    for key, name in EMAIL_CONFIG_KEYS.items():
        groups.append({'key': key, 'name': name, 'count': count_map.get(key, 0)})

    context = {
        'admin_menu': 'email_config',
        'groups': groups,
    }
    return render(request, 'accounts/email_config.html', context)


@login_required
@user_passes_test(is_admin)
def email_config_recipients(request, config_key):
    """2단계 — 수신자 목록 페이지"""
    from apps.common.email_config import EMAIL_CONFIG_KEYS

    table = dx_table('monitoring_email_recipients')
    try:
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            SELECT id, config_key, email, recipient_name, description, is_active, created_at, created_id, updated_at, updated_id
            FROM {table}
            WHERE config_key = %s AND is_del = 0
            ORDER BY id
        """, [config_key])
        columns_desc = [desc[0] for desc in cursor.description]
        rows = [dict(zip(columns_desc, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
    except Exception as e:
        rows = []
        log_error(e, 'db')

    # datetime → 문자열 변환 (JSON 직렬화용)
    for r in rows:
        for k in ('created_at', 'updated_at'):
            if r.get(k) and hasattr(r[k], 'strftime'):
                r[k] = r[k].strftime('%Y-%m-%d %H:%M')

    import json as json_mod
    context = {
        'admin_menu': 'email_config',
        'config_key': config_key,
        'config_name': EMAIL_CONFIG_KEYS.get(config_key, config_key),
        'rows': json_mod.dumps(rows, ensure_ascii=False),
    }
    return render(request, 'accounts/email_config_recipients.html', context)


@login_required
@user_passes_test(is_admin)
def email_config_form(request, config_key=None, config_id=None):
    """3단계 — 수신자 추가/수정 폼 페이지"""
    from apps.common.email_config import EMAIL_CONFIG_KEYS

    row = None
    if config_id:
        try:
            table = dx_table('monitoring_email_recipients')
            conn = get_dx_connection()
            cursor = conn.cursor()
            cursor.execute(f"""
                SELECT id, config_key, email, recipient_name, description, is_active
                FROM {table}
                WHERE id = %s AND is_del = 0
            """, [config_id])
            cols = [desc[0] for desc in cursor.description]
            result = cursor.fetchone()
            if result:
                row = dict(zip(cols, result))
                config_key = row['config_key']
            cursor.close()
            conn.close()
        except Exception as e:
            log_error(e, 'db')

    context = {
        'admin_menu': 'email_config',
        'row': row,
        'is_edit': config_id is not None,
        'config_key': config_key,
        'config_name': EMAIL_CONFIG_KEYS.get(config_key, config_key),
    }
    return render(request, 'accounts/email_config_form.html', context)


@login_required
@user_passes_test(is_admin)
@require_POST
def email_config_create(request):
    """이메일 수신자 추가"""
    try:
        data = json.loads(request.body)
        config_key = data.get('config_key', '').strip()
        email = data.get('email', '').strip()
        recipient_name = data.get('recipient_name', '').strip()
        description = data.get('description', '').strip()

        if not config_key or not email:
            return JsonResponse({'success': False, 'error': '이메일 주소는 필수입니다.'})

        table = dx_table('monitoring_email_recipients')
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            INSERT INTO {table}
                (config_key, email, recipient_name, description, is_active, is_del, created_at, created_id)
            VALUES (%s, %s, %s, %s, true, 0, %s, %s)
            RETURNING id
        """, (config_key, email, recipient_name or None, description or None,
              datetime.now(), request.user.username))
        new_id = cursor.fetchone()[0]
        conn.commit()
        cursor.close()
        conn.close()

        return JsonResponse({'success': True, 'id': new_id, 'message': '수신자가 추가되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def email_config_update(request, config_id):
    """이메일 수신자 수정"""
    try:
        data = json.loads(request.body)
        email = data.get('email', '').strip()
        recipient_name = data.get('recipient_name', '').strip()
        description = data.get('description', '').strip()
        is_active = data.get('is_active', True)

        if not email:
            return JsonResponse({'success': False, 'error': '이메일 주소는 필수입니다.'})

        table = dx_table('monitoring_email_recipients')
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            UPDATE {table}
            SET email = %s, recipient_name = %s, description = %s, is_active = %s,
                updated_id = %s, updated_at = %s
            WHERE id = %s
        """, (email, recipient_name or None, description or None, is_active,
              request.user.username, datetime.now(), config_id))
        conn.commit()
        cursor.close()
        conn.close()

        return JsonResponse({'success': True, 'message': '수신자가 수정되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def email_config_delete(request, config_id):
    """이메일 수신자 삭제 (soft delete)"""
    try:
        table = dx_table('monitoring_email_recipients')
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            UPDATE {table}
            SET is_del = 1, is_active = false, updated_id = %s, updated_at = %s
            WHERE id = %s
        """, (request.user.username, datetime.now(), config_id))
        conn.commit()
        cursor.close()
        conn.close()

        return JsonResponse({'success': True, 'message': '수신자가 삭제되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)


@login_required
@user_passes_test(is_admin)
@require_POST
def email_config_toggle(request, config_id):
    """이메일 수신자 활성/비활성 토글"""
    try:
        table = dx_table('monitoring_email_recipients')
        conn = get_dx_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            UPDATE {table}
            SET is_active = NOT is_active, updated_id = %s, updated_at = %s
            WHERE id = %s
            RETURNING is_active
        """, (request.user.username, datetime.now(), config_id))
        result = cursor.fetchone()
        if not result:
            return JsonResponse({'success': False, 'error': '해당 수신자를 찾을 수 없습니다.'})
        new_status = result[0]
        conn.commit()
        cursor.close()
        conn.close()

        return JsonResponse({'success': True, 'is_active': new_status,
                           'message': '활성화되었습니다.' if new_status else '비활성화되었습니다.'})
    except Exception as e:
        return safe_error(e, success=False)
