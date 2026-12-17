from django.http import JsonResponse
from django.urls import path
from functools import wraps
from apps.common.dx_performance import phase2_enabled
from apps.dx.read_timeout_routes import scoped_read
from apps.common.monitoring_cache import cached_monitoring_stats
from apps.common.cache_read_scopes import (layer3_request, layer3_field_missing_request,
                                           layer3_cross_field_request, layer3_field_missing_detection_request,
                                           layer3_field_missing_by_field_request)
from apps.common.monitoring_exclusions import DISABLED_SOURCE_TABLES
from .dashboard import views as dashboard_views, api as dashboard_api
from .time_series import views as ts_views, api as ts_api
from .cross_field import views as cf_views, api as cf_api
from .category_spec import views as cs_views, api as cs_api
from .field_missing import views as fm_views, api as fm_api
from .data_edit import api as edit_api

app_name = 'layer3'


def phase2_cached(view, scope=layer3_request):
    cached = cached_monitoring_stats(view, reject_partial=True, scope=scope)

    @wraps(view)
    def dispatch(request, *args, **kwargs):
        return cached(request, *args, **kwargs) if phase2_enabled() else view(request, *args, **kwargs)

    return dispatch

def field_missing_read(view):
    # Reject retired links before looking up their old cached results.
    @wraps(view)
    def sea_only(request, *args, **kwargs):
        for key in ('type', 'product_line'):
            if request.GET.get(key, 'tv').lower() not in ('tv', 'sea_ref', 'sea_ldy', 'ref', 'ldy'):
                return JsonResponse({'error': '필드 누락은 미국 SEA만 지원합니다.'}, status=404)
        return view(request, *args, **kwargs)

    return scoped_read(sea_only)


urlpatterns = [
    # 페이지
    path('', scoped_read(dashboard_views.dashboard), name='dashboard'),
    path('time-series/', scoped_read(ts_views.time_series), name='time_series'),
    path('cross-field/', scoped_read(cf_views.cross_field), name='cross_field'),
    path('category-spec/', scoped_read(cs_views.category_spec), name='category_spec'),
    path('field-missing/', scoped_read(fm_views.field_missing), name='field_missing'),

    # API — 대시보드
    path('api/stats/', scoped_read(dashboard_api.layer_stats), name='api_stats'),

    # API — 시계열
    path('api/time-series-detail/', scoped_read(phase2_cached(ts_api.time_series_detail)), name='api_time_series_detail'),
    path('api/duplicate-detail/', scoped_read(ts_api.duplicate_detail), name='api_duplicate_detail'),
    path('api/review-change-detail/', scoped_read(ts_api.review_change_detail), name='api_review_change_detail'),
    path('api/price-anomalies/', scoped_read(ts_api.price_anomalies), name='api_price_anomalies'),
    path('api/price-changes/', scoped_read(ts_api.price_changes), name='api_price_changes'),

    # API — 크로스 필드
    path('api/cross-field-detail/', scoped_read(phase2_cached(cf_api.cross_field_detail, layer3_cross_field_request)), name='api_cross_field_detail'),
    path('api/sentiment-cross-detail/', scoped_read(cf_api.sentiment_cross_detail), name='api_sentiment_cross_detail'),
    path('api/crossfield-rules/', scoped_read(cf_api.crossfield_rules), name='api_crossfield_rules'),

    # API — 카테고리별 특성
    path('api/category-spec-detail/', scoped_read(phase2_cached(cs_api.category_spec_detail)), name='api_category_spec_detail'),
    path('api/category-rules/', scoped_read(cs_api.category_rules), name='api_category_rules'),

    # API — 필드 누락
    path('api/field-missing/', field_missing_read(phase2_cached(fm_api.field_missing_detection, layer3_field_missing_detection_request)), name='api_field_missing'),
    path('api/field-missing-summary/', field_missing_read(fm_api.field_missing_summary), name='api_field_missing_summary'),
    path('api/field-missing-detail-all/', field_missing_read(phase2_cached(fm_api.field_missing_detail_all, layer3_field_missing_request)), name='api_field_missing_detail_all'),
    path('api/field-missing-detail-problem/', field_missing_read(phase2_cached(fm_api.field_missing_detail_problem, layer3_field_missing_request)), name='api_field_missing_detail_problem'),
    path('api/field-missing-detail-by-field/', field_missing_read(phase2_cached(fm_api.field_missing_detail_by_field, layer3_field_missing_by_field_request)), name='api_field_missing_detail_by_field'),

    # API — 셀 수정 / 정상 처리
    path('api/update-cell/', edit_api.update_cell, name='api_update_cell'),
    path('api/review/', edit_api.review, name='api_review'),
    path('api/review-reasons/', scoped_read(edit_api.review_reasons), name='api_review_reasons'),
]

if 'market_comp_product' not in DISABLED_SOURCE_TABLES:
    urlpatterns.append(path(
        'api/comp-product-cross-detail/',
        scoped_read(cf_api.comp_product_cross_detail),
        name='api_comp_product_cross_detail',
    ))
