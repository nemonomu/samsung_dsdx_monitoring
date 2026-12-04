from datetime import date, timedelta, timezone as tz

from django.core.cache import cache
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET
from django.views.decorators.csrf import ensure_csrf_cookie
from apps.common.dryer_onboarding import is_preview
from apps.common.seib_retail import is_eci_appliance_preview
from apps.dx.dx_layer1.siel_retail import jiomart

from apps.dx.dx_layer1.common.context import build_context
from .services import catalog, daily_counts, select_source
from .comparison import attach_comparisons
from apps.common.inspection_dates import resolve_monitoring_date
from apps.dx.dx_layer1.collection_issues.queries import raw_counts
from apps.dx.dx_layer1.collection_issues.errors import storage_error


@require_GET
@ensure_csrf_cookie
def page(request):
    return render(request, 'dx_layer1_column_statistics.html', {
        **build_context('column_statistics', request), 'column_catalog': catalog(),
    })


@require_GET
@ensure_csrf_cookie
def alerts_page(request):
    return render(request, 'dx_layer1_column_alerts.html', {
        **build_context('column_alerts', request), 'column_catalog': catalog(),
    })


@require_GET
def scope_catalog(request):
    if not getattr(getattr(request, 'user', None), 'is_authenticated', False):
        return JsonResponse({'error': '로그인이 필요합니다.'}, status=401)
    return JsonResponse({'scopes': catalog()})


@require_GET
def overview(request):
    from .overview import country_overview, selected_scopes

    country = request.GET.get('country', 'SEA')
    product = request.GET.get('product', 'all')
    retailer = request.GET.get('retailer', 'all')
    today = timezone.localdate(timezone=tz(timedelta(hours=9)))
    try:
        day = date.fromisoformat(request.GET.get('date', str(today)))
        if day > today:
            raise ValueError('Future date')
        selections = selected_scopes(country, product, retailer, day)
    except (ValueError, TypeError, OverflowError):
        return JsonResponse({'error': '국가·제품군·리테일러·날짜를 확인해주세요.'}, status=400)
    authenticated = getattr(getattr(request, 'user', None), 'is_authenticated', False)
    dashboard = request.GET.get('dashboard') == '1'
    if dashboard and not authenticated:
        return JsonResponse({'error': '로그인이 필요합니다.'}, status=401)
    try:
        if dashboard:
            result = country_overview(country, selections, include_reviews=True, record_issues=True,
                                      refresh=request.GET.get('refresh') == '1')
        else:
            result = country_overview(country, selections, include_reviews=authenticated)
    except Exception:
        return JsonResponse({'error': '수집 통계를 조회하지 못했습니다. 잠시 후 다시 조회해주세요.'}, status=503)
    return JsonResponse({**result, 'country': country, 'product': product, 'retailer': retailer,
                         'inspection_date': str(day)})


@require_GET
def samples(request):
    from .services import ComparisonSnapshotChanged, comparison_rows

    if not getattr(getattr(request, 'user', None), 'is_authenticated', False):
        return JsonResponse({'error': '로그인이 필요합니다.'}, status=401)
    try:
        target = date.fromisoformat(request.GET.get('source_date', ''))
        if target > timezone.localdate(timezone=tz(timedelta(hours=9))):
            raise ValueError('Future date')
        page = {}
        if 'offset' in request.GET or 'snapshot' in request.GET:
            page = {'offset': int(request.GET.get('offset', '0')), 'snapshot': request.GET.get('snapshot')}
        result = comparison_rows(request.GET.get('country'), request.GET.get('product'),
                                 request.GET.get('retailer'), request.GET.get('column'), target, **page)
    except (TypeError, ValueError):
        return JsonResponse({'error': '컬럼과 데이터일을 확인해주세요.'}, status=400)
    except ComparisonSnapshotChanged:
        return JsonResponse({'error': '비교 행 또는 배치가 변경되었습니다.'}, status=409)
    except Exception:
        return JsonResponse({'error': '컬럼 비교 행을 조회하지 못했습니다.'}, status=503)
    return JsonResponse(result)


@require_GET
def daily(request):
    try:
        country = request.GET.get('country', 'SEA')
        product = request.GET.get('product', 'TV')
        retailer = request.GET.get('retailer', 'Amazon')
        source = select_source(country, product, retailer)
        days = int(request.GET.get('days', '7'))
        if days not in (5, 7, 14, 28, 49):
            raise ValueError('Invalid period')
        today = timezone.localdate(timezone=tz(timedelta(hours=9)))
        raw_date = request.GET.get('date', str(today))
        if len(raw_date) != 10:
            raise ValueError('Invalid date')
        end = date.fromisoformat(raw_date)
        if end > today:
            raise ValueError('Future date')
        mapping = resolve_monitoring_date(end, country, source['key'])
        target = date.fromisoformat(mapping['source_date'])
    except (ValueError, TypeError, OverflowError):
        return JsonResponse({'error': '국가·제품군·리테일러·기간·날짜를 확인해주세요.'}, status=400)
    query_days = max(days, 29)
    try:
        from .overview import detail_counts, history_reuse_enabled, live_counts, prepared_generation

        eci_preview = country == 'SEIB' and is_eci_appliance_preview(product, retailer, target)
        preview = eci_preview or (jiomart.matches(country, product, retailer) and jiomart.preview(target)) \
            or is_preview(country, product, retailer, target)
        refresh = request.GET.get('refresh') == '1'
        generation = None if preview else prepared_generation()
        key = (f'column-statistics:v6:{generation}:{country}:{product}:{retailer}:{target}:{query_days}'
               if generation else None)
        scope = (country, product, retailer)
        result = None
        if not refresh and not preview and query_days == 29 and request.GET.get('reuse_history') == '1':
            if history_reuse_enabled(scope):
                result = live_counts(scope, target)
        if result is None and not refresh and key:
            result = cache.get(key)
        if result is None and not refresh and not preview and request.GET.get('prepared') == '1':
            result = detail_counts(scope, target, query_days)
        if result is None:
            read_started = timezone.now()
            result = daily_counts(country, product, retailer, target, query_days)
            result['read_days'] = query_days
            totals = {} if eci_preview else raw_counts(country, product, retailer, target, target)
            for row in result['daily']:
                if row['date'] == str(target):
                    row['raw_total'] = row['total'] if eci_preview else totals.get(str(target), 0)
            result['updated_at'] = read_started.isoformat()
            if key:
                if refresh:
                    cache.set(key, result, 300)
                else:
                    # An earlier cache miss can finish after a forced refresh.
                    cache.add(key, result, 300)
        # Recheck completion on each request, even across a cached window boundary.
        result = attach_comparisons(result, target)
        result.update(mapping)
        # Persist exactly the decision just observed, before a later day's counts
        # or a moving median can hide it. Persistence failure is explicitly exposed.
        try:
            from .observations import remember_comparison
            remember_comparison(result, target)
        except Exception as exc:
            result['issue_history_error'] = True
            result['issue_history_diagnostic'] = storage_error(exc, 'remember_comparison')
        result['daily'] = result['daily'][-days:]
        result['dates'] = result['dates'][-days:]
        if getattr(getattr(request, 'user', None), 'is_authenticated', False):
            try:
                from .reviews import attach_reviews
                attach_reviews(result)
            except Exception:
                result['review_error'] = True
    except Exception:
        # Never convert a failed query into zero collected values or expose DB details.
        return JsonResponse({'error': '수집 통계를 조회하지 못했습니다. 잠시 후 다시 조회해주세요.'}, status=503)
    return JsonResponse(result)
