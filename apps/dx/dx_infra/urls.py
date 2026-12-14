from django.urls import path
from . import cloud_views

app_name = 'dx_infra'
urlpatterns = [
    path('', cloud_views.index, name='index'),
    path('api/rdp/setup/', cloud_views.rdp_setup, name='rdp_setup'),
    path('api/session/', cloud_views.session, name='session'),
    path('api/<str:provider>/<str:operation>/', cloud_views.cloud_request, name='cloud'),
]
