# Chat Streaming (SSE) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Tráº£ lá»i chat hiá»‡n dáº§n tá»«ng Ä‘oáº¡n khi model sinh, thay vÃ¬ chá» trá»n cÃ¢u.

**Architecture:** ThÃªm generator `AIServiceBridge.stream_chat` (OpenAI/Anthropic `stream=True`), má»™t view `chat_stream` tráº£ `StreamingHttpResponse` dáº¡ng SSE, vÃ  Ä‘á»•i `chat.html` sang Ä‘á»c `ReadableStream`. Endpoint JSON `chat_send` giá»¯ nguyÃªn.

**Tech Stack:** Django 5.2, `StreamingHttpResponse`, openai/anthropic SDK, `fetch` + `TextDecoder`.

**Spec:** `docs/superpowers/specs/2026-12-07-chat-streaming-design.md`

## Global Constraints

- `AI_CHAT_BUDGET` (25s) lÃ  háº¡n chá» **chá»¯ Ä‘áº§u tiÃªn**, khÃ´ng pháº£i tá»•ng thá»i gian.
- Fallback model chá»‰ khi chÆ°a yield Ä‘oáº¡n nÃ o.
- `AI_MAX_OUTPUT_TOKENS` = 400, giá»¯ nguyÃªn.
- Timeout luÃ´n lÃ  tuple `(AI_CONNECT_TIMEOUT, read_timeout)`.
- Endpoint `ai_assistant:chat_send` khÃ´ng Ä‘Æ°á»£c Ä‘á»•i hÃ nh vi.

## Review Focus

- Provider tráº£ chunk rá»—ng / `delta.content` lÃ  `None` â†’ generator pháº£i bá» qua, khÃ´ng yield chuá»—i rá»—ng.
- Provider tráº£ cÃ¢u tráº£ lá»i báº±ng tiáº¿ng Viá»‡t â†’ SSE pháº£i giá»¯ nguyÃªn UTF-8, khÃ´ng escape thÃ nh `\uXXXX`.
- Client ngáº¯t giá»¯a stream (Ä‘Ã³ng tab) â†’ generator bá»‹ `GeneratorExit`, khÃ´ng Ä‘Æ°á»£c log nhÆ° lá»—i.
- Model Ä‘áº§u lá»—i 404 â†’ chuyá»ƒn model, ngÆ°á»i dÃ¹ng chá»‰ tháº¥y má»™t cÃ¢u tráº£ lá»i.
- Model cháº¿t giá»¯a stream â†’ khÃ´ng chuyá»ƒn model, pháº£i bÃ¡o `event: error`.

## File Structure

- `apps/ai_assistant/services.py` â€” thÃªm `stream_chat`, `_stream_single_model`, `_stream_openai`, `_stream_anthropic`.
- `apps/ai_assistant/views.py` â€” thÃªm `_chat_preflight`, `_chat_prompt`, view `chat_stream`.
- `apps/ai_assistant/urls.py` â€” route `chat/stream/`.
- `templates/ai_assistant/chat.html` â€” Ä‘á»c stream.
- `apps/test_ai_chat_stream.py` â€” test má»›i.

---

### Task 1: `stream_chat` á»Ÿ táº§ng service

**Files:**
- Modify: `apps/ai_assistant/services.py` (sau `_call_provider`)
- Test: `apps/test_ai_chat_stream.py`

**Interfaces:**
- Produces: `AIServiceBridge.stream_chat(config, api_key, prompt, budget=None) -> Iterator[str]`, `AIServiceBridge._stream_single_model(config, api_key, prompt, model_name, timeout=None) -> Iterator[str]`

- [x] **Step 1: Viáº¿t test tháº¥t báº¡i**

```python
class StreamProviderTests(TestCase):
    def test_yields_deltas_in_order(self): ...        # ['Xin ', 'chÃ o']
    def test_falls_back_before_first_delta(self): ... # model 1 raise 404, model 2 yield
    def test_does_not_fall_back_after_first_delta(self): ...  # Ä‘Ã£ yield 'a' rá»“i lá»—i -> raise, 1 láº§n gá»i
    def test_raises_last_error_when_all_models_fail(self): ...
```

- [x] **Step 2: Cháº¡y test, xÃ¡c nháº­n fail** â€” `python manage.py test apps.test_ai_chat_stream`

- [x] **Step 3: CÃ i Ä‘áº·t `stream_chat`** â€” vÃ²ng láº·p candidate, `emitted` cá», `_classify_error`, logger.

- [x] **Step 4: Cháº¡y test, xÃ¡c nháº­n pass**

### Task 2: Adapter stream cho provider

- [x] **Step 1: Test vá»›i SDK giáº£** â€” patch `openai.OpenAI`, chunk rá»—ng bá»‹ bá» qua, `None` content bá»‹ bá» qua.
- [x] **Step 2: Cháº¡y, xÃ¡c nháº­n fail**
- [x] **Step 3: CÃ i Ä‘áº·t `_stream_openai` / `_stream_anthropic`**
- [x] **Step 4: Cháº¡y, xÃ¡c nháº­n pass**

### Task 3: View SSE + URL

- [x] **Step 1: Test** â€” content-type `text/event-stream`, body chá»©a delta + `event: done`, lá»—i tráº£ `event: error` kÃ¨m thÃ´ng bÃ¡o tiáº¿ng Viá»‡t, thiáº¿u message tráº£ JSON 400.
- [x] **Step 2: Cháº¡y, xÃ¡c nháº­n fail**
- [x] **Step 3: CÃ i Ä‘áº·t** â€” `_chat_preflight`, `_chat_prompt`, `chat_stream`, route `chat/stream/`, header `Cache-Control` + `X-Accel-Buffering`.
- [x] **Step 4: Cháº¡y, xÃ¡c nháº­n pass**

### Task 4: Frontend

- [x] **Step 1: Test** â€” trang chat chá»©a URL stream vÃ  `getReader`.
- [x] **Step 2: Cháº¡y, xÃ¡c nháº­n fail**
- [x] **Step 3: Sá»­a `chat.html`** â€” Ä‘á»c frame, watchdog 30s, giá»¯ partial text khi lá»—i giá»¯a chá»«ng.
- [x] **Step 4: Cháº¡y, xÃ¡c nháº­n pass**

### Task 5: Kiá»ƒm chá»©ng toÃ n bá»™

- [x] `python manage.py check`
- [x] `python manage.py makemigrations --check --dry-run`
- [x] `python manage.py test --verbosity 1` â†’ OK

