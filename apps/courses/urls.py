from django.urls import path
from . import views

app_name = 'courses'

urlpatterns = [
    path('', views.course_list, name='list'),
    path('create/', views.course_create, name='create'),
    path('<int:pk>/', views.course_detail, name='detail'),
    path('<int:pk>/edit/', views.course_update, name='edit'),
    path('<int:pk>/delete/', views.course_delete, name='delete'),
    path('<int:pk>/toggle-active/', views.course_toggle_active, name='toggle_active'),
    path('<int:course_pk>/exams/new/', views.exam_create, name='exam_create'),
    path('exams/<int:pk>/edit/', views.exam_edit, name='exam_edit'),
    path('exams/<int:pk>/delete/', views.exam_delete, name='exam_delete'),
    path('<int:course_pk>/grades/new/', views.grade_create, name='grade_create'),
    path('grades/<int:pk>/delete/', views.grade_delete, name='grade_delete'),
]
