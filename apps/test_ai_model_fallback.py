import json
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.ai_assistant.forms import AIConfigurationForm
from apps.ai_assistant.models import AIConfiguration, AIInsight
from apps.ai_assistant.services import AIServiceBridge, ModelFallbackError

User = get_user_model()


class CacheIsolatedTestCase(TestCase):
    """Cô lập cache giữa các test.

    Model bị provider báo 404 được ghi nhớ vào cache dùng chung của tiến trình;
    không xoá thì danh sách model dự phòng của test này phụ thuộc test chạy trước.
    """

    def setUp(self):
        super().setUp()
        cache.clear()

    def tearDown(self):
        cache.clear()
        super().tearDown()


class ConfigFallbackFieldsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='fb', email='fb@example.com', password='pass12345'
        )

    def test_defaults(self):
        config = AIConfiguration.objects.create(user=self.user)
        self.assertEqual(config.key_tier, 'unknown')
        self.assertEqual(config.model_catalog, [])
        self.assertEqual(config.fallback_models, [])

    def test_free_key_only_free_fallbacks(self):
        config = AIConfiguration.objects.create(
            user=self.user,
            key_tier='free',
            model_name='free-main',
            model_catalog=[
                {'id': 'free-main', 'tier': 'free'},
                {'id': 'free-a', 'tier': 'free'},
                {'id': 'paid-b', 'tier': 'paid'},
                {'id': 'mystery-c', 'tier': 'unknown'},
            ],
            fallback_models=['paid-b', 'mystery-c', 'free-a'],
        )
        self.assertEqual(config.compatible_fallback_models(), ['free-a'])

    def test_paid_key_allows_paid(self):
        config = AIConfiguration.objects.create(
            user=self.user,
            key_tier='paid',
            model_name='main',
            model_catalog=[{'id': 'paid-b', 'tier': 'paid'}],
            fallback_models=['paid-b'],
        )
        self.assertEqual(config.compatible_fallback_models(), ['paid-b'])


class AIModelsPersistenceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='persist', email='persist@example.com', password='pass12345'
        )
        self.client.force_login(self.user)
        self.config = AIConfiguration.objects.create(user=self.user, provider='openai')
        self.config.set_api_key('sk-test')
        self.config.save()

    @mock.patch('apps.ai_assistant.views.detect_key_tier')
    @mock.patch('apps.ai_assistant.views._fetch_openai_models')
    def test_saves_tier_and_catalog(self, fetch, detect):
        fetch.return_value = [
            {'id': 'free-a', 'pricing': {'prompt': '0', 'completion': '0'}},
            {'id': 'paid-b', 'pricing': {'prompt': '1', 'completion': '1'}},
        ]
        detect.return_value = {'tier': 'free', 'label': 'Miễn phí', 'note': ''}
        response = self.client.post(
            reverse('ai_assistant:models'),
            {'provider': 'openai', 'api_key': 'sk-test'},
        )
        self.assertEqual(response.status_code, 200)
        self.config.refresh_from_db()
        self.assertEqual(self.config.key_tier, 'free')
        self.assertEqual(self.config.model_catalog, [
            {'id': 'free-a', 'tier': 'free'},
            {'id': 'paid-b', 'tier': 'paid'},
        ])


class FallbackCandidateTests(CacheIsolatedTestCase):
    def _config(self, **kwargs):
        user = User.objects.create_user(
            username=f'c{User.objects.count()}',
            email=f'c{User.objects.count()}@example.com',
            password='pass12345',
        )
        return AIConfiguration.objects.create(user=user, **kwargs)

    def test_free_key_excludes_paid_and_unknown(self):
        config = self._config(
            key_tier='free', model_name='free-main',
            model_catalog=[
                {'id': 'free-main', 'tier': 'free'},
                {'id': 'free-a', 'tier': 'free'},
                {'id': 'paid-b', 'tier': 'paid'},
                {'id': 'mystery-c', 'tier': 'unknown'},
            ],
            fallback_models=['paid-b', 'mystery-c', 'free-a'],
        )
        self.assertEqual(
            AIServiceBridge._fallback_candidates(config), ['free-main', 'free-a']
        )

    def test_paid_key_includes_paid(self):
        config = self._config(
            key_tier='paid', model_name='main',
            model_catalog=[{'id': 'paid-b', 'tier': 'paid'}],
            fallback_models=['paid-b'],
        )
        self.assertEqual(
            AIServiceBridge._fallback_candidates(config), ['main', 'paid-b']
        )

    def test_duplicate_and_primary_removed(self):
        config = self._config(
            key_tier='paid', model_name='main',
            model_catalog=[{'id': 'main', 'tier': 'paid'}, {'id': 'a', 'tier': 'paid'}],
            fallback_models=['main', 'a', 'a'],
        )
        self.assertEqual(
            AIServiceBridge._fallback_candidates(config), ['main', 'a']
        )

    def test_free_key_auto_uses_chat_free_catalog_when_empty(self):
        config = self._config(
            key_tier='free', model_name='main',
            model_catalog=[
                {'id': 'main', 'tier': 'free'},
                {'id': 'models/x-image', 'tier': 'free'},
                {'id': 'models/b-flash', 'tier': 'free'},
                {'id': 'models/a-flash-lite', 'tier': 'free'},
                {'id': 'paid-model', 'tier': 'paid'},
            ],
            fallback_models=[],
        )
        candidates = AIServiceBridge._fallback_candidates(config)
        self.assertEqual(candidates[0], 'main')
        self.assertIn('models/a-flash-lite', candidates)
        self.assertIn('models/b-flash', candidates)
        self.assertNotIn('models/x-image', candidates)
        self.assertNotIn('paid-model', candidates)
        self.assertLessEqual(len(candidates), 4)
        self.assertLess(
            candidates.index('models/a-flash-lite'),
            candidates.index('models/b-flash'),
        )

    def test_unknown_key_does_not_auto_use_catalog(self):
        config = self._config(
            key_tier='unknown', model_name='main',
            model_catalog=[{'id': 'free-a', 'tier': 'free'}],
            fallback_models=[],
        )
        self.assertEqual(
            AIServiceBridge._fallback_candidates(config), ['main']
        )

    def test_configured_fallback_disables_auto_catalog(self):
        config = self._config(
            key_tier='free', model_name='main',
            model_catalog=[
                {'id': 'main', 'tier': 'free'},
                {'id': 'free-auto', 'tier': 'free'},
                {'id': 'free-chosen', 'tier': 'free'},
            ],
            fallback_models=['free-chosen'],
        )
        self.assertEqual(
            AIServiceBridge._fallback_candidates(config), ['main', 'free-chosen']
        )

    def test_no_free_model_reason_and_message(self):
        err = ModelFallbackError('no_free_model')
        self.assertEqual(AIServiceBridge._classify_error(err), 'no_free_model')
        self.assertIn('miễn phí', AIServiceBridge.failure_message('no_free_model'))


class ProviderFallbackTests(CacheIsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(
            username='prov', email='prov@example.com', password='pass12345'
        )
        self.config = AIConfiguration.objects.create(
            user=self.user, provider='openai', model_name='main', key_tier='paid',
            model_catalog=[{'id': 'main', 'tier': 'paid'}, {'id': 'alt', 'tier': 'paid'}],
            fallback_models=['alt'],
        )
        self.config.set_api_key('sk-test')
        self.config.save()

    @mock.patch('apps.ai_assistant.services.AIServiceBridge._call_openai')
    def test_moves_to_next_on_model_not_found(self, call):
        class NotFound(Exception):
            status_code = 404

        call.side_effect = [NotFound('404'), '{"title":"t","summary":"ok","advice":"a"}']
        data, model = AIServiceBridge._call_provider(
            self.config, 'sk-test', 'p', AIServiceBridge._parse_ai_content
        )
        self.assertEqual(model, 'alt')
        self.assertEqual(data['summary'], 'ok')
        self.assertEqual([c.args[3] for c in call.call_args_list], ['main', 'alt'])

    @mock.patch('apps.ai_assistant.services.AIServiceBridge._call_openai')
    def test_auth_error_stops(self, call):
        class Auth(Exception):
            status_code = 401

        call.side_effect = Auth('401')
        with self.assertRaises(Auth):
            AIServiceBridge._call_provider(
                self.config, 'sk-test', 'p', AIServiceBridge._parse_ai_content
            )
        self.assertEqual(call.call_count, 1)

    @mock.patch('apps.ai_assistant.services.AIServiceBridge._call_openai')
    def test_bad_response_moves_to_next(self, call):
        call.side_effect = ['{"title": "x"', '{"title":"t","summary":"ok","advice":"a"}']
        data, model = AIServiceBridge._call_provider(
            self.config, 'sk-test', 'p', AIServiceBridge._parse_ai_content
        )
        self.assertEqual(model, 'alt')
        self.assertEqual(data['summary'], 'ok')

    def test_free_key_without_fallback_raises_no_free_model(self):
        user = User.objects.create_user(
            username='prov-free', email='prov-free@example.com', password='pass12345'
        )
        config = AIConfiguration.objects.create(
            user=user, provider='openai', model_name='main', key_tier='free',
            model_catalog=[{'id': 'main', 'tier': 'free'}], fallback_models=[],
        )
        config.set_api_key('sk-test')
        config.save()
        with mock.patch(
            'apps.ai_assistant.services.AIServiceBridge._call_openai',
            side_effect=Exception('x'),
        ):
            with self.assertRaises(ModelFallbackError) as ctx:
                AIServiceBridge._call_provider(
                    config, 'sk-test', 'p', AIServiceBridge._parse_ai_content
                )
        self.assertEqual(ctx.exception.reason, 'no_free_model')

    @mock.patch('apps.ai_assistant.services.AIServiceBridge._call_openai')
    def test_free_key_auto_falls_back_to_catalog(self, call):
        class NotFound(Exception):
            status_code = 404

        user = User.objects.create_user(
            username='prov-auto', email='prov-auto@example.com', password='pass12345'
        )
        config = AIConfiguration.objects.create(
            user=user, provider='openai', model_name='main', key_tier='free',
            model_catalog=[
                {'id': 'main', 'tier': 'free'},
                {'id': 'models/a-flash-lite', 'tier': 'free'},
            ],
            fallback_models=[],
        )
        config.set_api_key('sk-test')
        config.save()
        call.side_effect = [
            NotFound('404'),
            '{"title":"t","summary":"ok","advice":"a"}',
        ]
        data, model = AIServiceBridge._call_provider(
            config, 'sk-test', 'p', AIServiceBridge._parse_ai_content
        )
        self.assertEqual(model, 'models/a-flash-lite')
        self.assertEqual(data['summary'], 'ok')
        self.assertEqual(
            [c.args[3] for c in call.call_args_list], ['main', 'models/a-flash-lite']
        )


class InsightFallbackDetailsTests(CacheIsolatedTestCase):
    def test_records_used_fallback_model(self):
        user = User.objects.create_user(
            username='det', email='det@example.com', password='pass12345'
        )
        config = AIConfiguration.objects.create(
            user=user, provider='openai', model_name='main', key_tier='paid',
            model_catalog=[{'id': 'alt', 'tier': 'paid'}], fallback_models=['alt'],
        )
        config.set_api_key('sk-test')
        config.save()
        data = {'title': 't', 'summary': 'ok', 'advice': 'a', 'risk_level': None}
        with mock.patch(
            'apps.ai_assistant.services.AIServiceBridge._call_provider',
            return_value=(data, 'alt'),
        ):
            insight = AIServiceBridge._call_user_ai(
                user, config, [], [], timezone.now(), 'fp'
            )
        self.assertEqual(insight.details['model'], 'alt')
        self.assertTrue(insight.details['fallback_used'])
        self.assertEqual(insight.details['fallback_from'], 'main')


class FallbackFormTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='form', email='form@example.com', password='pass12345'
        )
        self.config = AIConfiguration.objects.create(user=self.user, provider='openai')

    def test_budget_allows_one_fallback_after_timeout(self):
        self.assertGreaterEqual(
            settings.AI_TOTAL_BUDGET, 2 * settings.AI_REQUEST_TIMEOUT + 2
        )

    def test_saves_deduped_list_without_primary(self):
        form = AIConfigurationForm(
            data={
                'provider': 'openai', 'model_name': 'main', 'is_active': 'on',
                'fallback_models_json': '["alt","main","alt","  ","x"]',
            },
            instance=self.config,
        )
        self.assertTrue(form.is_valid(), form.errors)
        config = form.save()
        self.assertEqual(config.fallback_models, ['alt', 'x'])

    def test_caps_at_five(self):
        ids = [f'm{i}' for i in range(7)]
        form = AIConfigurationForm(
            data={
                'provider': 'openai', 'model_name': 'main', 'is_active': 'on',
                'fallback_models_json': json.dumps(ids),
            },
            instance=self.config,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().fallback_models, ids[:5])

    def test_rejects_invalid_json(self):
        form = AIConfigurationForm(
            data={
                'provider': 'openai', 'model_name': 'main', 'is_active': 'on',
                'fallback_models_json': 'not json',
            },
            instance=self.config,
        )
        self.assertFalse(form.is_valid())
        self.assertIn('fallback_models_json', form.errors)


class FallbackTemplateTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='tpl', email='tpl@example.com', password='pass12345'
        )
        self.client.force_login(self.user)
        AIConfiguration.objects.create(
            user=self.user, provider='openai', key_tier='free',
            model_catalog=[{'id': 'free-a', 'tier': 'free'}],
            fallback_models=['free-a'],
        )

    def test_settings_renders_fallback_ui(self):
        response = self.client.get(reverse('ai_assistant:settings'))
        self.assertContains(response, 'Model dự phòng')
        self.assertContains(response, 'Gợi ý')

    def test_insights_shows_fallback_message(self):
        AIInsight.objects.create(
            user=self.user,
            insight_type=AIInsight.InsightType.DEADLINE_RISK,
            title='Cảnh báo', content='Nội dung',
            details={
                'fallback_reason': 'no_free_model',
                'fallback_message': 'Không có model miễn phí nào khác.',
            },
        )
        response = self.client.get(reverse('ai_assistant:insights'))
        self.assertContains(response, 'Không có model miễn phí nào khác.')
