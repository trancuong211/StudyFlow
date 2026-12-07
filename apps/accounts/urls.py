from django.urls import path
from django.contrib.auth import views as auth_views
from django.urls import reverse_lazy
from .views import (
    CustomLoginView, CustomLogoutView, profile, register,
    resend_registration_code, verify_registration,
    two_factor_setup, two_factor_verify, two_factor_disable,
    account_export, account_delete, google_login, google_callback,
)

app_name = 'accounts'

urlpatterns = [
    path('password/change/', auth_views.PasswordChangeView.as_view(template_name='accounts/password_form.html', success_url=reverse_lazy('accounts:password_change_done')), name='password_change'),
    path('password/change/done/', auth_views.PasswordChangeDoneView.as_view(template_name='accounts/password_done.html'), name='password_change_done'),
    path('password/reset/', auth_views.PasswordResetView.as_view(template_name='accounts/password_form.html', email_template_name='accounts/password_reset_email.txt', subject_template_name='accounts/password_reset_subject.txt', success_url=reverse_lazy('accounts:password_reset_done')), name='password_reset'),
    path('password/reset/done/', auth_views.PasswordResetDoneView.as_view(template_name='accounts/password_reset_done.html'), name='password_reset_done'),
    path('password/reset/<uidb64>/<token>/', auth_views.PasswordResetConfirmView.as_view(template_name='accounts/password_form.html', success_url=reverse_lazy('accounts:password_reset_complete')), name='password_reset_confirm'),
    path('password/reset/complete/', auth_views.PasswordResetCompleteView.as_view(template_name='accounts/password_done.html'), name='password_reset_complete'),
    path('login/', CustomLoginView.as_view(), name='login'),
    path('logout/', CustomLogoutView.as_view(), name='logout'),
    path('register/', register, name='register'),
    path('register/verify/<str:token>/', verify_registration, name='register_verify'),
    path('register/resend/<str:token>/', resend_registration_code, name='register_resend'),
    path('profile/', profile, name='profile'),
    path('profile/export/', account_export, name='export'),
    path('profile/delete/', account_delete, name='delete'),
    path('2fa/setup/', two_factor_setup, name='two_factor_setup'),
    path('2fa/verify/', two_factor_verify, name='two_factor_verify'),
    path('2fa/disable/', two_factor_disable, name='two_factor_disable'),
    path('google/login/', google_login, name='google_login'),
    path('google/callback/', google_callback, name='google_callback'),
]
