from django.urls import path

from . import views

app_name = "notifications"
urlpatterns = [
    path("", views.notification_list, name="list"),
    path("<int:pk>/read/", views.mark_read, name="read"),
    path("read-all/", views.mark_all_read, name="read_all"),
    path("<int:pk>/delete/", views.delete_notification, name="delete"),
    path("delete-all/", views.delete_all, name="delete_all"),
]
