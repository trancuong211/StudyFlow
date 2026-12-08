# Chat History Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Giá»¯ láº¡i há»™i thoáº¡i chat giá»¯a cÃ¡c láº§n chuyá»ƒn trang, vÃ  cho AI Ä‘á»c vÃ i lÆ°á»£t gáº§n nháº¥t Ä‘á»ƒ tráº£ lá»i tiáº¿p.

**Architecture:** ThÃªm model `ChatMessage` (user, role, content, created_at) + module `apps/ai_assistant/history.py` ghi/Ä‘á»c lá»‹ch sá»­. `chat_view` render 50 tin gáº§n nháº¥t; `chat_stream`/`chat_message` ghi cÃ¢u há»i vÃ  cÃ¢u tráº£ lá»i; `_chat_prompt` chÃ¨n khá»‘i lá»‹ch sá»­ cÃ³ tráº§n; endpoint `chat/clear/` xoÃ¡ máº¡ch.

**Tech Stack:** Django 5.2 ORM + template, SQLite/PostgreSQL, khÃ´ng thÃªm phá»¥ thuá»™c.

**Spec:** `docs/superpowers/specs/2026-12-07-chat-history-design.md`

## Global Constraints

- Má»i truy váº¥n lá»‹ch sá»­ lá»c theo `request.user`; khÃ´ng endpoint nÃ o Ä‘á»c tin cá»§a ngÆ°á»i khÃ¡c.
- Ghi cÃ¢u há»i **trÆ°á»›c** khi gá»i model; dá»±ng prompt **trÆ°á»›c** khi ghi cÃ¢u há»i.
- Khá»‘i lá»‹ch sá»­ trong prompt: 6 tin, má»—i tin 200 kÃ½ tá»±, tá»•ng â‰¤ 1000 kÃ½ tá»±.
- Prompt khi chÆ°a cÃ³ lá»‹ch sá»­ pháº£i giá»¯ nguyÃªn nhÆ° báº£n hiá»‡n táº¡i (test cÅ© < 2200 kÃ½ tá»±).
- `ChatMessage.Meta.ordering = ['id']`; giá»¯ tá»‘i Ä‘a 200 tin/ngÆ°á»i.
- `chat_clear` chá»‰ nháº­n POST vÃ  chá»‰ xoÃ¡ tin cá»§a chÃ­nh ngÆ°á»i gá»i.

## Review Focus

- NgÆ°á»i dÃ¹ng B khÃ´ng tháº¥y, khÃ´ng xoÃ¡ Ä‘Æ°á»£c tin cá»§a ngÆ°á»i dÃ¹ng A.
- Stream há»ng sau khi Ä‘Ã£ cÃ³ chá»¯: pháº§n Ä‘Ã£ hiá»‡n váº«n Ä‘Æ°á»£c lÆ°u, láº§n sau má»Ÿ láº¡i khá»›p.
- Stream há»ng trÆ°á»›c khi cÃ³ chá»¯: khÃ´ng táº¡o tin rá»—ng cá»§a assistant.
- CÃ¢u há»i vá»«a gá»­i khÃ´ng xuáº¥t hiá»‡n láº·p trong khá»‘i lá»‹ch sá»­ cá»§a chÃ­nh prompt Ä‘Ã³.
- Há»™i thoáº¡i dÃ i 300 tin: trang chá»‰ táº£i 50, prompt chá»‰ láº¥y 6, DB cÃ²n 200.

## File Structure

- `apps/ai_assistant/models.py` â€” thÃªm `ChatMessage`.
- `apps/ai_assistant/history.py` â€” `record_message`, `recent_messages`, `history_block`.
- `apps/ai_assistant/views.py` â€” `_chat_prompt` dÃ¹ng `history_block`; ghi tin trong `chat_message`, `chat_stream`; `chat_view` truyá»n `chat_messages`; view `chat_clear`.
- `apps/ai_assistant/urls.py` â€” route `chat/clear/`.
- `templates/ai_assistant/chat.html` â€” render lá»‹ch sá»­ server-side, nÃºt "Cuá»™c trÃ² chuyá»‡n má»›i", cuá»™n xuá»‘ng cuá»‘i khi táº£i.
- `apps/ai_assistant/migrations/0009_chatmessage.py` â€” sinh báº±ng `makemigrations`.
- `apps/test_ai_chat_history.py` â€” test má»›i.

---

### Task 1: Model + module lá»‹ch sá»­

**Files:**
- Modify: `apps/ai_assistant/models.py`
- Create: `apps/ai_assistant/history.py`
- Test: `apps/test_ai_chat_history.py`

**Interfaces:**
- Produces: `ChatMessage(user, role, content, created_at)`, `ChatMessage.Role.USER/ASSISTANT`, `record_message(user, role, content) -> ChatMessage|None`, `recent_messages(user, limit) -> list[ChatMessage]`, `history_block(user) -> str`

- [x] **Step 1: Viáº¿t test tháº¥t báº¡i**
  - ghi tin cáº¯t khoáº£ng tráº¯ng, bá» ná»™i dung rá»—ng, cáº¯t 4000 kÃ½ tá»±
  - `recent_messages` tráº£ Ä‘Ãºng thá»© tá»± cÅ© â†’ má»›i, Ä‘Ãºng sá»‘ lÆ°á»£ng
  - `history_block` rá»—ng khi chÆ°a cÃ³ tin; cÃ³ nhÃ£n "NgÆ°á»i dÃ¹ng" / "Báº¡n"
  - giá»¯ tá»‘i Ä‘a 200 tin/ngÆ°á»i
  - tin cá»§a ngÆ°á»i khÃ¡c khÃ´ng láº«n vÃ o
- [x] **Step 2:** `python manage.py test apps.test_ai_chat_history` â†’ xÃ¡c nháº­n fail
- [x] **Step 3:** ThÃªm model + module; `python manage.py makemigrations ai_assistant`
- [x] **Step 4:** Cháº¡y láº¡i test â†’ pass

### Task 2: Prompt cÃ³ lá»‹ch sá»­

**Files:** Modify `apps/ai_assistant/views.py`
- [x] **Step 1: Test** â€” cÃ³ tin cÅ© thÃ¬ prompt chá»©a "Há»™i thoáº¡i trÆ°á»›c Ä‘Ã³" vÃ  ná»™i dung cÅ©; 20 tin thÃ¬ khá»‘i lá»‹ch sá»­ â‰¤ 1000 kÃ½ tá»±; khÃ´ng cÃ³ tin thÃ¬ prompt khÃ´ng Ä‘á»•i.
- [x] **Step 2:** cháº¡y â†’ fail
- [x] **Step 3:** `_chat_prompt` chÃ¨n `history_block(user)` ngay trÆ°á»›c cÃ¢u há»i.
- [x] **Step 4:** cháº¡y â†’ pass

### Task 3: Ghi lá»‹ch sá»­ trong hai endpoint chat

**Files:** Modify `apps/ai_assistant/views.py`
- [x] **Step 1: Test** â€” `chat/send/` táº¡o 2 tin Ä‘Ãºng thá»© tá»±; `chat/stream/` táº¡o 2 tin sau khi stream xong; stream lá»—i trÆ°á»›c chá»¯ Ä‘áº§u tiÃªn chá»‰ cÃ²n 1 tin (cÃ¢u há»i); stream lá»—i giá»¯a chá»«ng lÆ°u pháº§n Ä‘Ã£ phÃ¡t.
- [x] **Step 2:** cháº¡y â†’ fail
- [x] **Step 3:** dá»±ng prompt â†’ ghi cÃ¢u há»i â†’ gá»i model â†’ ghi cÃ¢u tráº£ lá»i.
- [x] **Step 4:** cháº¡y â†’ pass

### Task 4: Trang chat hiá»ƒn thá»‹ lá»‹ch sá»­ + nÃºt xoÃ¡ máº¡ch

**Files:** Modify `apps/ai_assistant/views.py`, `apps/ai_assistant/urls.py`, `templates/ai_assistant/chat.html`
- [x] **Step 1: Test** â€” trang chat render tin cÅ© (ká»ƒ cáº£ tin cá»§a lÆ°á»£t trÆ°á»›c), khÃ´ng hiá»‡n khá»‘i rá»—ng khi cÃ³ tin, hiá»‡n nÃºt "Cuá»™c trÃ² chuyá»‡n má»›i"; `chat/clear/` xoÃ¡ háº¿t tin cá»§a mÃ¬nh, khÃ´ng xoÃ¡ cá»§a ngÆ°á»i khÃ¡c, GET bá»‹ 405.
- [x] **Step 2:** cháº¡y â†’ fail
- [x] **Step 3:** cÃ i Ä‘áº·t view + route + template + JS nÃºt xoÃ¡ vÃ  cuá»™n cuá»‘i trang.
- [x] **Step 4:** cháº¡y â†’ pass

### Task 5: Kiá»ƒm chá»©ng toÃ n bá»™

- [x] `python manage.py check`
- [x] `python manage.py makemigrations --check --dry-run`
- [x] `python manage.py test --verbosity 1` â†’ OK
- [x] Cháº¡y tháº­t báº±ng key trong DB: 2 cÃ¢u liÃªn tiáº¿p, cÃ¢u 2 dá»±a vÃ o cÃ¢u 1; má»Ÿ láº¡i trang tháº¥y Ä‘á»§ 4 tin.

