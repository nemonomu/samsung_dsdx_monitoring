from django.urls import path
from . import cloud_views

app_name = 'dx_infra'
urlpatterns = [
    path('', cloud_views.index, name='index'),
    path('gateway-access/', cloud_views.gateway_access, name='gateway_access'),
    path('api/session/', cloud_views.session, name='session'),
    path('api/<str:provider>/<str:operation>/', cloud_views.cloud_request, name='cloud'),
]
