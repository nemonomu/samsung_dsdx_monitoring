from django.urls import path
from apps.dx.read_timeout_routes import scoped_read
from apps.dx.dx_layer2.dashboard import views as dashboard_views, api as dashboard_api
from apps.dx.dx_layer2.null_validation import views as null_views, api as null_api
from apps.dx.dx_layer2.format_validation import views as format_views, api as format_api
from apps.dx.dx_layer2.anomaly_validation import views as anomaly_views, api as anomaly_api
from apps.dx.dx_layer2.data_edit import api as data_edit_api
from apps.dx.dx_layer2.format_validation import review_api
from apps.common import validation_review_views

app_name = 'layer2'

urlpatterns = [
    path('admin-review/', validation_review_views.page, name='admin_review'),
    path('api/admin-review/', validation_review_views.data, name='api_admin_review'),
    path('api/admin-review/check/', validation_review_views.check, name='api_admin_review_check'),
    # 페이지
    path('', scoped_read(dashboard_views.dashboard), name='dashboard'),
    path('null/', scoped_read(null_views.null_validation), name='null_validation'),
    path('format/', format_views.format_validation, name='format_validation'),
    path('anomaly/', scoped_read(anomaly_views.anomaly_validation), name='anomaly_validation'),
    path('review-log/', scoped_read(null_views.null_review_log), name='null_review_log'),
    # APIs — 기존 경로 유지
    path('api/stats/', scoped_read(dashboard_api.layer_stats, lambda request: request.GET.get('section') in ('null_validation', 'anomaly_validation')), name='api_stats'),
    path('api/detail/', scoped_read(dashboard_api.retailer_detail, lambda request: request.GET.get('type', 'null') in ('null', 'anomaly', 'duplicate')), name='api_detail'),
    path('api/null-detail/', scoped_read(null_api.null_detail), name='api_null_detail'),
    path('api/null-review/', null_api.null_review, name='api_null_review'),
    path('api/null-review-logs/', scoped_read(null_api.null_review_logs), name='api_null_review_logs'),
    path('api/format-detail/', format_api.format_detail, name='api_format_detail'),
    path('api/format-rules/', format_api.format_rules, name='api_format_rules'),
    path('api/format-review/', review_api.reviews, name='api_format_review'),
    path('api/format-review/capture/<int:capture_id>/', review_api.capture, name='api_format_review_capture'),
    path('api/anomaly-detail/', scoped_read(anomaly_api.anomaly_detail), name='api_anomaly_detail'),
    path('api/duplicate-cleanup/', anomaly_api.duplicate_cleanup, name='api_duplicate_cleanup'),
    path('api/update-cell/', data_edit_api.update_cell, name='api_update_cell'),
    path('api/review-reasons/', scoped_read(data_edit_api.review_reasons, lambda request: request.GET.get('check_type', 'null_check') in ('null_check', 'duplicate_check')), name='api_review_reasons'),
]
