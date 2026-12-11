"""
URL configuration for monitoring_dsdx project.
5단계 방어 체계 모니터링 시스템
"""

from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path('admin/', admin.site.urls),
    path('accounts/', include('apps.accounts.urls')),
    path('', include('apps.ds.ds_document.urls')),
    path('', include('apps.dx.dx_document.urls')),
    path('', include('apps.main.urls')),

    # DS apps
    path('ds/infra/', include('apps.ds.ds_infra.urls', namespace='ds_infra')),
    path('ds/layer1/', include('apps.ds.ds_layer1.urls')),
    path('ds/layer2/', include('apps.ds.ds_layer2.urls')),
    path('ds/layer3/', include('apps.ds.ds_layer3.urls')),
    path('ds/layer4/', include('apps.ds.ds_layer4.urls')),

    # DX apps
    path('dx/infra/', include('apps.dx.dx_infra.urls', namespace='dx_infra')),
    path('dx/', include('apps.dx.dx_dashboard.urls', namespace='dx_dashboard')),
    path('dx/layer1/', include('apps.dx.dx_layer1.urls', namespace='dx_layer1')),
    path('dx/layer2/', include('apps.dx.dx_layer2.urls', namespace='dx_layer2')),
    path('dx/layer3/', include('apps.dx.dx_layer3.urls', namespace='dx_layer3')),
    path('dx/layer4/', include('apps.dx.dx_layer4.urls', namespace='dx_layer4')),
    path('dx/layer5/', include('apps.dx.dx_layer5.urls', namespace='dx_layer5')),
    path('dx/data/', include('apps.dx.dx_data.urls', namespace='dx_data')),

    # 기존 URL (하위 호환)
    path('layer1/', include('apps.dx.dx_layer1.urls')),
    path('layer2/', include('apps.dx.dx_layer2.urls')),
    path('layer3/', include('apps.dx.dx_layer3.urls')),
    path('layer4/', include('apps.dx.dx_layer4.urls')),
    path('layer5/', include('apps.dx.dx_layer5.urls')),
]
