from django.urls import path
from . import views

app_name = 'tasks'

urlpatterns = [
    path('', views.task_list, name='list'),
    path('create/', views.task_create, name='create'),
    path('quick-add/', views.task_quick_add, name='quick_add'),
    path('<int:pk>/edit/', views.task_update, name='edit'),
    path('<int:pk>/delete/', views.task_delete, name='delete'),
    path('<int:pk>/toggle/', views.task_toggle_status, name='toggle_status'),
    path('<int:pk>/breakdown/', views.task_breakdown, name='breakdown'),
    path('<int:pk>/subtasks/add/', views.subtask_create, name='subtask_create'),
    path('subtasks/<int:pk>/toggle/', views.subtask_toggle, name='subtask_toggle'),
    path('subtasks/<int:pk>/delete/', views.subtask_delete, name='subtask_delete'),
]
