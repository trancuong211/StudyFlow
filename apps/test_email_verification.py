from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password
from django.core import mail
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts import verification
from apps.accounts.models import EmailVerification

User = get_user_model()


class EmailVerificationModelTests(TestCase):
    def test_set_and_check_code_hashes(self):
        now = timezone.now()
        item = EmailVerification(
            email='a@example.com',
            last_sent_at=now,
            expires_at=now + timedelta(minutes=10),
        )
        item.set_code('123456')
        self.assertTrue(item.check_code('123456'))
        self.assertFalse(item.check_code('000000'))
        self.assertNotEqual(item.code_hash, '123456')

    def test_expiry_lock_and_resend_flags(self):
        now = timezone.now()
        item = EmailVerification(
            email='a@example.com',
            last_sent_at=now,
            expires_at=now - timedelta(seconds=1),
            attempts=5,
        )
        self.assertTrue(item.is_expired)
        self.assertTrue(item.is_locked)
        self.assertFalse(item.can_resend())


class VerificationHelperTests(TestCase):
    def _pending(self, email='a@example.com'):
        return verification.create_pending_registration(
            username='newuser',
            email=email,
            full_name='Người Mới',
            user_timezone='Asia/Ho_Chi_Minh',
            daily_study_goal_hours=4,
            raw_password='Str0ngPass!234',
        )

    def test_generate_code_is_six_digits(self):
        for _ in range(20):
            self.assertRegex(verification.generate_code(), r'^\d{6}$')

    def test_create_pending_hashes_password_and_replaces_old(self):
        self._pending()
        item, code = self._pending()
        self.assertEqual(EmailVerification.objects.filter(email='a@example.com').count(), 1)
        self.assertTrue(item.check_code(code))
        self.assertNotEqual(item.pending_data['password'], 'Str0ngPass!234')
        self.assertTrue(check_password('Str0ngPass!234', item.pending_data['password']))

    def test_token_round_trip_and_invalid(self):
        item, _ = self._pending()
        token = verification.build_token(item)
        self.assertEqual(verification.load_verification(token).pk, item.pk)
        self.assertIsNone(verification.load_verification('khong-hop-le'))

    def test_mask_email(self):
        self.assertEqual(verification.mask_email('abc@example.com'), 'a***@example.com')

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_send_email_contains_code(self):
        request = RequestFactory().get('/accounts/register/')
        item, code = self._pending()
        self.assertTrue(verification.send_verification_email(request, item, code))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['a@example.com'])
        self.assertIn(code, mail.outbox[0].body)


class EmailVerificationFormTests(TestCase):
    def test_accepts_six_digits(self):
        from apps.accounts.forms import EmailVerificationForm
        self.assertTrue(EmailVerificationForm({'code': '123456'}).is_valid())

    def test_rejects_wrong_length_or_non_digits(self):
        from apps.accounts.forms import EmailVerificationForm
        for code in ('12345', '1234567', 'abcdef'):
            with self.subTest(code=code):
                self.assertFalse(EmailVerificationForm({'code': code}).is_valid())


PAYLOAD = {
    'username': 'newuser',
    'email': 'new@example.com',
    'full_name': 'Người Mới',
    'timezone': 'Asia/Ho_Chi_Minh',
    'daily_study_goal_hours': '4',
    'password1': 'Str0ngPass!234',
    'password2': 'Str0ngPass!234',
}


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class RegistrationFlowTests(TestCase):
    def _start(self):
        response = self.client.post(reverse('accounts:register'), PAYLOAD)
        item = EmailVerification.objects.get(email='new@example.com')
        url = reverse('accounts:register_verify', args=[verification.build_token(item)])
        return response, item, url

    def test_register_sends_code_and_does_not_create_user(self):
        response, _, _ = self._start()
        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/register/verify/', response['Location'])
        self.assertFalse(User.objects.filter(email='new@example.com').exists())
        self.assertEqual(len(mail.outbox), 1)

    @mock.patch('apps.accounts.verification.generate_code', return_value='123456')
    def test_wrong_code_increments_attempts(self, _):
        _, item, url = self._start()
        self.client.post(url, {'code': '000000'})
        item.refresh_from_db()
        self.assertEqual(item.attempts, 1)
        self.assertFalse(User.objects.filter(email='new@example.com').exists())

    @mock.patch('apps.accounts.verification.generate_code', return_value='123456')
    def test_correct_code_creates_user_and_logs_in(self, _):
        _, item, url = self._start()
        response = self.client.post(url, {'code': '123456'}, follow=True)
        self.assertTrue(User.objects.filter(email='new@example.com').exists())
        self.assertFalse(EmailVerification.objects.filter(pk=item.pk).exists())
        user = User.objects.get(email='new@example.com')
        self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)
        self.assertEqual(response.status_code, 200)

    @mock.patch('apps.accounts.verification.generate_code', return_value='123456')
    def test_expired_code_rejected(self, _):
        _, item, url = self._start()
        item.expires_at = timezone.now() - timedelta(seconds=1)
        item.save(update_fields=['expires_at'])
        self.client.post(url, {'code': '123456'})
        self.assertFalse(User.objects.filter(email='new@example.com').exists())

    def test_locked_after_max_attempts(self):
        _, item, url = self._start()
        item.attempts = EmailVerification.MAX_ATTEMPTS
        item.save(update_fields=['attempts'])
        self.client.post(url, {'code': '000000'})
        self.assertFalse(EmailVerification.objects.filter(pk=item.pk).exists())

    @mock.patch('apps.accounts.verification.generate_code', return_value='123456')
    def test_conflict_at_verify_returns_to_register(self, _):
        item, code = verification.create_pending_registration(
            username='newuser', email='new@example.com', full_name='',
            user_timezone='Asia/Ho_Chi_Minh', daily_study_goal_hours=4,
            raw_password='Str0ngPass!234',
        )
        User.objects.create_user(username='newuser', email='other@example.com', password='x')
        url = reverse('accounts:register_verify', args=[verification.build_token(item)])
        self.client.post(url, {'code': code})
        self.assertFalse(User.objects.filter(email='new@example.com').exists())
        self.assertFalse(EmailVerification.objects.filter(pk=item.pk).exists())

    @mock.patch('apps.accounts.verification.generate_code', return_value='123456')
    def test_resend_resets_attempts_after_cooldown(self, _):
        _, item, url = self._start()
        resend_url = reverse('accounts:register_resend', args=[verification.build_token(item)])
        self.client.post(resend_url)
        item.refresh_from_db()
        self.assertFalse(item.can_resend())
        item.attempts = 3
        item.last_sent_at = timezone.now() - timedelta(seconds=61)
        item.save(update_fields=['attempts', 'last_sent_at'])
        self.client.post(resend_url)
        item.refresh_from_db()
        self.assertEqual(item.attempts, 0)


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class VerificationTemplateTests(TestCase):
    def test_email_and_page_rendered(self):
        response = self.client.post(reverse('accounts:register'), PAYLOAD)
        item = EmailVerification.objects.get(email='new@example.com')
        self.assertIn('mã xác nhận', mail.outbox[0].body.lower())
        self.assertIn('/accounts/register/verify/', mail.outbox[0].body)
        page = self.client.get(response['Location'])
        self.assertContains(page, verification.mask_email(item.email))
        self.assertContains(page, 'Gửi lại mã')


class RateLimitRuleTests(TestCase):
    def test_verification_rules(self):
        from apps.accounts.limits import _limit_rule
        self.assertEqual(_limit_rule('/accounts/register/verify/abc/'), (20, 600))
        self.assertEqual(_limit_rule('/accounts/register/resend/abc/'), (5, 600))
        self.assertEqual(_limit_rule('/accounts/register/'), (10, 600))
        self.assertIsNone(_limit_rule('/accounts/profile/'))
