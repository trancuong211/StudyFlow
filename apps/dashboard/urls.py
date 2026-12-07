from django.urls import path
from . import views

app_name = 'dashboard'

urlpatterns = [
    path('', views.index, name='index'),
    path('stats/', views.stats, name='stats'),
    path('api/tasks/', views.api_tasks, name='api_tasks'),
    path('api/courses/', views.api_courses, name='api_courses'),
    path('api/schedule/', views.api_schedule, name='api_schedule'),
    path('manifest.webmanifest', views.manifest, name='manifest'),
    path('sw.js', views.service_worker, name='service_worker'),
]
