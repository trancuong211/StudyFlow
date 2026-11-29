from urllib.parse import urlparse

import requests

FREE = 'free'
PAID = 'paid'
UNKNOWN = 'unknown'

TIER_LABELS = {
    FREE: 'Miễn phí',
    PAID: 'Trả phí',
    UNKNOWN: 'Không rõ',
}

_FREE_TIER_HOSTS = ('groq.com', 'localhost', '127.0.0.1', 'ollama')
_GEMINI_HOSTS = ('generativelanguage.googleapis.com',)
_OPENROUTER_HOSTS = ('openrouter.ai',)


def _host(base_url):
    return (urlparse(base_url or '').hostname or '').lower()


def _is_zero(value):
    try:
        return float(value) == 0
    except (TypeError, ValueError):
        return False


def classify_model_tier(model_id, model_data, provider, base_url):
    model_id = (model_id or '').lower()
    model_data = model_data or {}

    pricing = model_data.get('pricing')
    if isinstance(pricing, dict) and pricing:
        prompt = pricing.get('prompt')
        completion = pricing.get('completion')
        if prompt is not None and completion is not None:
            if _is_zero(prompt) and _is_zero(completion):
                return FREE
            return PAID

    if model_id.endswith(':free'):
        return FREE

    if provider in ('openai', 'anthropic'):
        return PAID

    host = _host(base_url)
    if any(known in host for known in _FREE_TIER_HOSTS):
        return FREE
    if any(known in host for known in _GEMINI_HOSTS) or model_id.startswith('gemini'):
        return FREE

    return UNKNOWN


def _tier_result(tier, note=''):
    return {'tier': tier, 'label': TIER_LABELS[tier], 'note': note}


def detect_key_tier(provider, base_url, api_key, http_get=None, timeout=10):
    """
    Nhận diện API key thuộc gói miễn phí hay trả phí (nếu dịch vụ cho phép kiểm tra).

    Trả về dict gồm ``tier`` (free/paid/unknown), ``label`` và ``note`` giải thích.
    """
    api_key = (api_key or '').strip()
    if not api_key:
        return _tier_result(UNKNOWN, 'Chưa có API key.')

    host = _host(base_url)
    if any(known in host for known in _OPENROUTER_HOSTS):
        return _detect_openrouter_tier(base_url, api_key, http_get, timeout)

    # Ưu tiên nhận diện theo Base URL: người dùng có thể chọn provider OpenAI
    # nhưng trỏ tới endpoint miễn phí (Groq, Gemini, Ollama...).
    if any(known in host for known in _FREE_TIER_HOSTS):
        return _tier_result(FREE, 'Dịch vụ có hạn mức miễn phí.')
    if any(known in host for known in _GEMINI_HOSTS):
        return _tier_result(FREE, 'Dịch vụ có hạn mức miễn phí.')

    if provider == 'anthropic':
        return _tier_result(PAID, 'Anthropic tính phí theo lượt dùng.')
    if provider == 'openai':
        return _tier_result(PAID, 'OpenAI tính phí theo lượt dùng.')

    return _tier_result(UNKNOWN, 'Không xác định được gói của API key.')


def _detect_openrouter_tier(base_url, api_key, http_get, timeout):
    get = http_get or requests.get
    base = (base_url or 'https://openrouter.ai/api/v1').rstrip('/')
    try:
        response = get(
            f'{base}/key',
            headers={'Authorization': f'Bearer {api_key}'},
            timeout=timeout,
        )
    except requests.RequestException:
        return _tier_result(UNKNOWN, 'Không kiểm tra được gói của API key.')

    if response.status_code >= 400:
        return _tier_result(UNKNOWN, 'Không kiểm tra được gói của API key.')

    try:
        data = response.json().get('data')
    except (ValueError, AttributeError):
        return _tier_result(UNKNOWN, 'Không kiểm tra được gói của API key.')

    if not isinstance(data, dict):
        return _tier_result(UNKNOWN, 'OpenRouter không cung cấp thông tin gói.')

    is_free_tier = data.get('is_free_tier')
    if is_free_tier is True:
        return _tier_result(FREE, 'OpenRouter: chưa nạp credit, dùng model :free.')
    if is_free_tier is False:
        return _tier_result(PAID, 'OpenRouter: đã nạp credit, dùng được cả model trả phí.')

    return _tier_result(UNKNOWN, 'OpenRouter không cung cấp thông tin gói.')


def sort_models(models):
    order = {FREE: 0, UNKNOWN: 1, PAID: 2}
    return sorted(models, key=lambda item: (order.get(item['tier'], 3), item['id']))
