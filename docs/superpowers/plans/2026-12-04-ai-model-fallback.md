# AI Model Fallback Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Khi model chính lỗi, tự động thử các model dự phòng phù hợp với gói API key (free/paid), thay vì rơi ngay về phân tích rules.

**Architecture:** Lưu `key_tier` + `model_catalog` + `fallback_models` trên `AIConfiguration`; `AIServiceBridge._call_provider` duyệt danh sách model, gọi từng model và chỉ chuyển khi lỗi thuộc loại "đổi model được"; insight ghi model thực dùng và thông điệp khi key free không có model free.

**Tech Stack:** Django 5.2, Celery, openai/anthropic SDK, template vanilla JS.

**Spec:** `docs/superpowers/specs/2026-12-04-ai-model-fallback-design.md`

## Global Constraints

- Không commit (người dùng chỉ đạo: chỉ commit khi được yêu cầu).
- Key `free` → chỉ model `free`; key `paid` → cho phép model trả phí; key `unknown` → chỉ dùng list thủ công (nút Gợi ý không điền).
- `auth_error` → dừng, không đổi model.
- `AI_REQUEST_TIMEOUT` giữ 30; `AI_TOTAL_BUDGET` 75 (phải ≥ `2*AI_REQUEST_TIMEOUT+2`).
- `fallback_models`: tối đa 5, dedupe, bỏ model chính.
- Comment style theo `AGENTS.md`; không comment ở 2 dòng đầu file.

## Review Focus

- Key free, không có fallback free → phải trả `no_free_model` + message rõ, không im lặng về rules.
- Fallback id không có trong catalog (tier unknown) + key free → phải bị loại.
- `auth_error` không được kích hoạt đổi model (tránh thử vô ích/lộ key).
- `bad_response` (JSON hỏng) phải thử model kế, không dừng.
- Hết ngân sách thời gian → dừng, không vòng lặp vô hạn.

---

### Task 1: Model fields + helper lọc fallback

**Files:**
- Modify: `apps/ai_assistant/models.py:100-132`
- Create: `apps/ai_assistant/migrations/0008_aiconfiguration_key_tier_model_catalog_and_more.py` (makemigrations)
- Test: `apps/test_ai_model_fallback.py`

**Interfaces:**
- Produces: `AIConfiguration.key_tier: str`, `model_catalog: list`, `fallback_models: list`;
  `AIConfiguration.compatible_fallback_models() -> list[str]`.

- [ ] **Step 1: Write the failing test**

```python
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.ai_assistant.models import AIConfiguration

User = get_user_model()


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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python manage.py test apps.test_ai_model_fallback.ConfigFallbackFieldsTests -v 1`
Expected: FAIL — `AIConfiguration` has no field `key_tier` / no attribute `compatible_fallback_models`.

- [ ] **Step 3: Add fields + helper**

In `AIConfiguration`, after `auto_schedule`:

```python
    KEY_TIER_CHOICES = [('free', 'Miễn phí'), ('paid', 'Trả phí'), ('unknown', 'Không rõ')]
    key_tier = models.CharField(
        'Gói API key', max_length=10, choices=KEY_TIER_CHOICES,
        default='unknown', blank=True,
    )
    model_catalog = models.JSONField('Catalog model đã tải', default=list, blank=True)
    fallback_models = models.JSONField('Model dự phòng', default=list, blank=True)
```

And the method:

```python
    def compatible_fallback_models(self):
        tiers = {
            item.get('id'): item.get('tier', 'unknown')
            for item in self.model_catalog or []
            if isinstance(item, dict)
        }
        primary = self.get_model_name()
        result = []
        for model_id in self.fallback_models or []:
            if not isinstance(model_id, str):
                continue
            model_id = model_id.strip()
            if not model_id or model_id == primary or model_id in result:
                continue
            tier = tiers.get(model_id, 'unknown')
            if self.key_tier == 'free' and tier != 'free':
                continue
            result.append(model_id)
        return result
```

- [ ] **Step 4: Create migration + run tests**

Run: `python manage.py makemigrations ai_assistant` → expect `0008_aiconfiguration_key_tier_model_catalog_and_more.py`.
Run: `python manage.py migrate`
Run: `python manage.py test apps.test_ai_model_fallback.ConfigFallbackFieldsTests -v 1`
Expected: PASS (3 tests).

---

### Task 2: Lưu key_tier + catalog khi tải model

**Files:**
- Modify: `apps/ai_assistant/views.py:201-271` (`ai_models`)
- Test: `apps/test_ai_model_fallback.py`

**Interfaces:**
- Consumes: `AIConfiguration.key_tier`, `model_catalog`.
- Produces: sau POST `ai_assistant:models`, config của user được cập nhật `key_tier` và `model_catalog=[{'id','tier'}]`.

- [ ] **Step 1: Write the failing test**

```python
from unittest import mock

from django.urls import reverse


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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python manage.py test apps.test_ai_model_fallback.AIModelsPersistenceTests -v 1`
Expected: FAIL — `key_tier` still `unknown`, `model_catalog` still `[]`.

- [ ] **Step 3: Persist in `ai_models`**

Before the final `return JsonResponse(...)`, add:

```python
    config = AIConfiguration.objects.filter(user=request.user).first()
    if config is not None:
        config.key_tier = key_tier['tier']
        config.model_catalog = [{'id': m['id'], 'tier': m['tier']} for m in models]
        config.save(update_fields=['key_tier', 'model_catalog'])
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python manage.py test apps.test_ai_model_fallback.AIModelsPersistenceTests -v 1`
Expected: PASS.

---

### Task 3: Hằng số lỗi + chọn candidate theo gói key

**Files:**
- Modify: `apps/ai_assistant/services.py:144-177` (messages + `_classify_error`), thêm `_fallback_candidates`
- Test: `apps/test_ai_model_fallback.py`

**Interfaces:**
- Produces: `ModelFallbackError(reason)` (module-level); `AIServiceBridge._classify_error(exc)` trả `exc.reason` với `ModelFallbackError`; `AIServiceBridge._fallback_candidates(config) -> list[str]` bắt đầu bằng model chính.
- `FAILURE_MESSAGES['no_free_model']`.

- [ ] **Step 1: Write the failing test**

```python
from apps.ai_assistant.services import AIServiceBridge, ModelFallbackError


class FallbackCandidateTests(TestCase):
    def _config(self, **kwargs):
        user = User.objects.create_user(
            username=f'c{User.objects.count()}', email=f'c{User.objects.count()}@example.com',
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

    def test_no_free_model_reason_and_message(self):
        err = ModelFallbackError('no_free_model')
        self.assertEqual(AIServiceBridge._classify_error(err), 'no_free_model')
        self.assertIn('miễn phí', AIServiceBridge.failure_message('no_free_model'))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python manage.py test apps.test_ai_model_fallback.FallbackCandidateTests -v 1`
Expected: FAIL — `ModelFallbackError` / `_fallback_candidates` / `no_free_model` chưa có.

- [ ] **Step 3: Implement**

At module level (above `class AIServiceBridge`):

```python
class ModelFallbackError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason
```

In `FAILURE_MESSAGES` add:

```python
        'no_free_model': (
            'API key gói miễn phí nhưng không có model miễn phí nào khác để chuyển sang.'
        ),
```

At the start of `_classify_error`:

```python
        if isinstance(exc, ModelFallbackError):
            return exc.reason
```

Add method (near `_get_user_config`):

```python
    @staticmethod
    def _fallback_candidates(config):
        candidates = [config.get_model_name()]
        for model_id in config.compatible_fallback_models():
            if model_id not in candidates:
                candidates.append(model_id)
        return candidates
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python manage.py test apps.test_ai_model_fallback.FallbackCandidateTests -v 1`
Expected: PASS (4 tests).

---

### Task 4: Vòng lặp gọi model + ghi model đã dùng

**Files:**
- Modify: `apps/ai_assistant/services.py:329-415` (`_call_user_ai`, `_call_user_summary`), `:575-641` (`_call_provider`, `_call_openai`, `_call_anthropic`)
- Test: `apps/test_ai_model_fallback.py`

**Interfaces:**
- Consumes: `_fallback_candidates`, `ModelFallbackError`, `_parse_ai_content`.
- Produces: `_call_provider(config, api_key, prompt, parse) -> tuple[dict, str]`;
  `_call_openai(api_key, config, prompt, model_name)`; `_call_anthropic(api_key, config, prompt, model_name)`;
  `_call_model_with_retries(config, api_key, prompt, model_name) -> str`.

- [ ] **Step 1: Write the failing tests**

```python
from django.utils import timezone


class ProviderFallbackTests(TestCase):
    def setUp(self):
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
        config = AIConfiguration.objects.create(
            user=self.user, provider='openai', model_name='main', key_tier='free',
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


class InsightFallbackDetailsTests(TestCase):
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python manage.py test apps.test_ai_model_fallback.ProviderFallbackTests apps.test_ai_model_fallback.InsightFallbackDetailsTests -v 1`
Expected: FAIL — `_call_provider` chưa nhận `parse`, `_call_openai` chưa nhận `model_name`, chưa có `fallback_used`.

- [ ] **Step 3: Refactor provider calls**

Replace `_call_provider` with:

```python
    @classmethod
    def _call_provider(cls, config, api_key, prompt, parse):
        candidates = cls._fallback_candidates(config)
        last_error = None
        for model_name in candidates:
            try:
                content = cls._call_model_with_retries(config, api_key, prompt, model_name)
            except Exception as exc:
                if cls._classify_error(exc) == 'auth_error':
                    raise
                last_error = exc
                continue
            data = parse(content)
            if data is not None:
                return data, model_name
            last_error = ModelFallbackError('bad_response')
        if config.key_tier == 'free' and len(candidates) == 1:
            raise ModelFallbackError('no_free_model')
        raise last_error or ModelFallbackError('ai_error')

    @classmethod
    def _call_model_with_retries(cls, config, api_key, prompt, model_name):
        max_attempts = getattr(settings, 'AI_MAX_ATTEMPTS', 3)
        budget = getattr(settings, 'AI_TOTAL_BUDGET', 22)
        started = _time.monotonic()
        for attempt in range(1, max_attempts + 1):
            try:
                return cls._call_single_model(config, api_key, prompt, model_name)
            except Exception as exc:
                reason = cls._classify_error(exc)
                no_retry = reason in {'auth_error', 'model_not_found', 'bad_response', 'timeout'}
                if no_retry or attempt == max_attempts:
                    raise
                delay = 2 ** (attempt - 1)
                elapsed = _time.monotonic() - started
                if elapsed + delay + settings.AI_REQUEST_TIMEOUT > budget:
                    raise
                logger.info(
                    'AI lỗi tạm thời (%s), thử lại model %s lần %s sau %ss.',
                    getattr(exc, 'status_code', exc.__class__.__name__),
                    model_name, attempt + 1, delay,
                )
                _time.sleep(delay)

    @staticmethod
    def _call_single_model(config, api_key, prompt, model_name):
        if config.provider == AIConfiguration.Provider.ANTHROPIC:
            return AIServiceBridge._call_anthropic(api_key, config, prompt, model_name)
        return AIServiceBridge._call_openai(api_key, config, prompt, model_name)
```

Update `_call_openai` / `_call_anthropic` signatures to accept `model_name` and use it:

```python
    @staticmethod
    def _call_openai(api_key, config, prompt, model_name):
        ...
        response = client.chat.completions.create(
            model=model_name or 'gpt-4o-mini',
            ...
        )
```

```python
    @staticmethod
    def _call_anthropic(api_key, config, prompt, model_name):
        ...
        response = client.messages.create(
            model=model_name or 'claude-3-5-sonnet-latest',
            ...
        )
```

Update `_call_user_ai` (and similarly `_call_user_summary`): replace the `content = ...` + parse block with:

```python
        try:
            data, used_model = cls._call_provider(
                config, api_key, prompt, cls._parse_ai_content
            )
        except Exception as exc:
            reason = cls._classify_error(exc)
            logger.warning(
                'Gọi AI thất bại user_id=%s provider=%s model=%s reason=%s: %s',
                user.pk, config.provider, config.get_model_name(), reason, exc,
                exc_info=(reason == 'ai_error'),
            )
            return reason
```

Then in the `AIInsight.objects.create(...)` details add:

```python
                'model': used_model,
                **(
                    {'fallback_used': True, 'fallback_from': config.get_model_name()}
                    if used_model != config.get_model_name() else {}
                ),
```

Do the same in `_call_user_summary`: replace its `content = cls._call_provider(...)` + parse block with the same try/except returning `data, used_model`, and set its `details` to:

```python
            details={
                'provider': config.provider,
                'model': used_model,
                **(
                    {'fallback_used': True, 'fallback_from': config.get_model_name()}
                    if used_model != config.get_model_name() else {}
                ),
            },
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python manage.py test apps.test_ai_model_fallback.ProviderFallbackTests apps.test_ai_model_fallback.InsightFallbackDetailsTests -v 1`
Expected: PASS (5 tests).

---

### Task 5: Ngân sách thời gian + form lưu danh sách dự phòng

**Files:**
- Modify: `studyflow/settings.py:193`
- Modify: `apps/ai_assistant/forms.py:12-71`
- Test: `apps/test_ai_model_fallback.py`

**Interfaces:**
- Produces: `AIConfigurationForm` có field `fallback_models_json` (HiddenInput, JSON list) và lưu vào `config.fallback_models`.

- [ ] **Step 1: Write the failing tests**

```python
import json

from django.conf import settings

from apps.ai_assistant.forms import AIConfigurationForm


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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python manage.py test apps.test_ai_model_fallback.FallbackFormTests -v 1`
Expected: FAIL — budget 40 < 62; form không có `fallback_models_json`.

- [ ] **Step 3: Implement**

`studyflow/settings.py`: `AI_TOTAL_BUDGET = float(os.getenv('AI_TOTAL_BUDGET', '75'))`.

`apps/ai_assistant/forms.py`: add `import json`; add field after `remove_api_key`:

```python
    fallback_models_json = forms.CharField(
        required=False, widget=forms.HiddenInput()
    )
```

Add cleaner:

```python
    def clean_fallback_models_json(self):
        raw = self.cleaned_data.get('fallback_models_json') or ''
        if not raw.strip():
            return []
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            raise forms.ValidationError('Danh sách model dự phòng không hợp lệ.')
        if not isinstance(data, list):
            raise forms.ValidationError('Danh sách model dự phòng không hợp lệ.')
        primary = self.cleaned_data.get('model_name') or ''
        result = []
        for item in data:
            if not isinstance(item, str):
                continue
            item = item.strip()
            if not item or item == primary or item in result:
                continue
            result.append(item)
        return result[:5]
```

In `save`, before `config.save()`:

```python
        config.fallback_models = self.cleaned_data.get('fallback_models_json') or []
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python manage.py test apps.test_ai_model_fallback.FallbackFormTests -v 1`
Expected: PASS (4 tests).

---

### Task 6: UI cấu hình dự phòng + hiện thông điệp

**Files:**
- Modify: `templates/ai_assistant/settings.html:49-90` (form) and `:163-457` (script)
- Modify: `templates/ai_assistant/insights.html:74-90`
- Modify: `static/css/styles.css:851` (thêm `.cluster`)
- Test: `apps/test_ai_model_fallback.py`

**Interfaces:**
- Consumes: `config.model_catalog`, `config.key_tier`, `config.fallback_models`, `form.fallback_models_json`.
- Produces: khối "Model dự phòng" + nút "Gợi ý"; insights hiện `details.fallback_message`.

- [ ] **Step 1: Write the failing tests**

```python
from apps.ai_assistant.models import AIInsight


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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python manage.py test apps.test_ai_model_fallback.FallbackTemplateTests -v 1`
Expected: FAIL — template chưa có "Model dự phòng"/"Gợi ý", chưa hiện message.

- [ ] **Step 3: Add settings UI**

After the `model-field` block (line ~67), add:

```html
                <div class="field">
                    <label class="field__label">Model dự phòng</label>
                    <p class="field__hint">Khi model chính lỗi, thử lần lượt các model này (chỉ model phù hợp với gói API key).</p>
                    <ul id="fallback-list" class="stack stack--sm"></ul>
                    <div class="cluster">
                        <select id="fallback-select" class="select"></select>
                        <button type="button" id="fallback-add-btn" class="btn btn--secondary btn--sm">Thêm</button>
                        <button type="button" id="fallback-suggest-btn" class="link-button">Gợi ý</button>
                    </div>
                    <p id="fallback-status" class="field__hint"></p>
                    {{ form.fallback_models_json }}
                </div>
```

Before the main `<script>` add JSON data:

```html
{{ config.model_catalog|json_script:"ai-model-catalog" }}
{{ config.fallback_models|json_script:"ai-fallback-models" }}
<script>
    window.AI_KEY_TIER = "{{ config.key_tier|default:'unknown' }}";
    window.AI_PRIMARY_MODEL = "{{ config.get_model_name }}";
</script>
```

In the main script (top of IIFE), add fallback logic:

```javascript
        var catalog = JSON.parse(document.getElementById('ai-model-catalog').textContent || '[]');
        var fallbacks = JSON.parse(document.getElementById('ai-fallback-models').textContent || '[]');
        var fallbackList = document.getElementById('fallback-list');
        var fallbackSelect = document.getElementById('fallback-select');
        var fallbackAdd = document.getElementById('fallback-add-btn');
        var fallbackSuggest = document.getElementById('fallback-suggest-btn');
        var fallbackStatus = document.getElementById('fallback-status');
        var fallbackHidden = document.getElementById('{{ form.fallback_models_json.id_for_label }}');

        function tierOf(id) {
            for (var i = 0; i < catalog.length; i++) {
                if (catalog[i].id === id) return catalog[i].tier || 'unknown';
            }
            return 'unknown';
        }
        function allowed(id) {
            return window.AI_KEY_TIER !== 'free' || tierOf(id) === 'free';
        }
        function syncFallbacks() {
            if (fallbackHidden) fallbackHidden.value = JSON.stringify(fallbacks);
            if (!fallbackList) return;
            fallbackList.innerHTML = '';
            fallbacks.forEach(function (id, index) {
                var li = document.createElement('li');
                li.className = 'cluster';
                var label = document.createElement('span');
                label.textContent = id + ' (' + tierOf(id) + ')';
                li.appendChild(label);
                [['↑', -1], ['↓', 1]].forEach(function (pair) {
                    var btn = document.createElement('button');
                    btn.type = 'button';
                    btn.className = 'link-button';
                    btn.textContent = pair[0];
                    btn.addEventListener('click', function () {
                        var target = index + pair[1];
                        if (target < 0 || target >= fallbacks.length) return;
                        var tmp = fallbacks[index];
                        fallbacks[index] = fallbacks[target];
                        fallbacks[target] = tmp;
                        syncFallbacks();
                    });
                    li.appendChild(btn);
                });
                var remove = document.createElement('button');
                remove.type = 'button';
                remove.className = 'link-button';
                remove.textContent = '✕';
                remove.addEventListener('click', function () {
                    fallbacks.splice(index, 1);
                    syncFallbacks();
                });
                li.appendChild(remove);
                fallbackList.appendChild(li);
            });
            if (!fallbackSelect) return;
            fallbackSelect.innerHTML = '';
            catalog.forEach(function (model) {
                if (model.id === window.AI_PRIMARY_MODEL) return;
                if (fallbacks.indexOf(model.id) !== -1) return;
                if (!allowed(model.id)) return;
                var option = document.createElement('option');
                option.value = model.id;
                option.textContent = model.id + ' • ' + (model.tier || 'unknown');
                fallbackSelect.appendChild(option);
            });
        }
        if (fallbackAdd) {
            fallbackAdd.addEventListener('click', function () {
                var value = fallbackSelect && fallbackSelect.value;
                if (!value || fallbacks.indexOf(value) !== -1) return;
                fallbacks.push(value);
                syncFallbacks();
            });
        }
        if (fallbackSuggest) {
            fallbackSuggest.addEventListener('click', function () {
                var wantTier = window.AI_KEY_TIER === 'free' ? 'free'
                    : (window.AI_KEY_TIER === 'paid' ? 'paid' : '');
                if (!wantTier) {
                    if (fallbackStatus) fallbackStatus.textContent = 'Không rõ gói API key — hãy thêm model thủ công.';
                    return;
                }
                catalog.forEach(function (model) {
                    if (model.id === window.AI_PRIMARY_MODEL) return;
                    if (model.tier !== wantTier) return;
                    if (fallbacks.indexOf(model.id) === -1 && fallbacks.length < 5) {
                        fallbacks.push(model.id);
                    }
                });
                syncFallbacks();
            });
        }
        syncFallbacks();
```

- [ ] **Step 4: Add insights message**

In `templates/ai_assistant/insights.html`, after `<p class="insight-card__content">...</p>` add:

```html
                {% if insight.details.fallback_message %}
                <p class="field__hint">{{ insight.details.fallback_message }}</p>
                {% endif %}
```

In `static/css/styles.css`, after `.stack--sm` (line ~852), add:

```css
.cluster { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-2); }
```

In the existing `loadModels().then` success branch, after `populate(result.data.models || [], result.data.key_tier);`, add:

```javascript
                    catalog = result.data.models || [];
                    window.AI_KEY_TIER = result.data.key_tier || 'unknown';
                    syncFallbacks();
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python manage.py test apps.test_ai_model_fallback.FallbackTemplateTests -v 1`
Expected: PASS (2 tests).

---

### Task 7: Kiểm tra toàn bộ

**Files:** none (verification only)

- [ ] **Step 1: Migration drift check**

Run: `python manage.py makemigrations --check --dry-run`
Expected: `No changes detected`.

- [ ] **Step 2: System check**

Run: `python manage.py check`
Expected: `System check identified no issues`.

- [ ] **Step 3: Full test suite**

Run: `python manage.py test apps -v 1`
Expected: OK (tất cả test, gồm các test mới trong `apps.test_ai_model_fallback`).
