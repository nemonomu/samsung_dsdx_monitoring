from django.urls import path
from apps.dx.dx_layer1 import views as layer1_views
from . import dashboard_api as api
from apps.dx.dx_layer1.common.retail_batches_api import batch_details
from apps.dx.dx_layer1.collection_statistics import api as statistics_api
from apps.dx.dx_layer1.collection_statistics.live import current as live_collection
from apps.dx.dx_layer1.column_statistics import api as column_statistics_api
from apps.dx.dx_layer1.collection_issues import api as issues_api
from apps.dx.dx_layer1.column_statistics.manual_guides import manual_guides
from apps.dx.dx_layer1.column_statistics import notes as column_notes

urlpatterns = [
    path('past-review/', issues_api.page, name='past_review'),
    path('api/collection-issues/', issues_api.listing, name='api_collection_issues'),
    path('api/collection-issues/sql/', issues_api.queries, name='api_collection_issue_sql'),
    path('api/collection-issues/<int:issue_id>/', issues_api.detail, name='api_collection_issue'),
    path('api/collection-issues/<int:issue_id>/action/', issues_api.action, name='api_collection_issue_action'),
    path('column-alerts/', column_statistics_api.alerts_page, name='column_alerts'),
    path('api/column-manual-guides/', manual_guides, name='column_manual_guides'),
    path('column-statistics/', column_statistics_api.page, name='column_statistics'),
    path('api/column-statistics/', column_statistics_api.daily, name='api_column_statistics'),
    path('api/column-statistics/catalog/', column_statistics_api.scope_catalog, name='api_column_statistics_catalog'),
    path('api/column-statistics/overview/', column_statistics_api.overview, name='api_column_statistics_overview'),
    path('api/column-statistics/samples/', column_statistics_api.samples, name='api_column_statistics_samples'),
    path('api/column-statistics/notes/', column_notes.notes, name='api_column_statistics_notes'),
    path('collection-statistics/', statistics_api.page, name='collection_statistics'),
    path('api/collection-statistics/', statistics_api.weekly, name='api_collection_statistics'),
    path('api/collection-volume/', statistics_api.alerts, name='api_collection_volume'),
    path('api/collection-current/', live_collection, name='api_collection_current'),
    path('', layer1_views.dashboard, name='dashboard'),
    path('api/stats/', api.layer_stats, name='api_stats'),
    path('api/retail-batches/', batch_details, name='api_retail_batches'),
    path('api/collection-status/', api.collection_status, name='api_collection_status'),
]
