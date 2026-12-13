"""URL configuration used only by the offline preview and simulation tests."""
from django.urls import path

from . import views

app_name = 'dx_infra'
urlpatterns = [
    path('', views.index, name='index'),
    path('api/status/', views.status, name='status'),
    path('api/action/', views.action, name='action'),
    path('api/schedule/', views.schedule, name='schedule'),
]
