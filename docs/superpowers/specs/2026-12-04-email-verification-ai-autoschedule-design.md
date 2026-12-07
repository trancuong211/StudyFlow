# Design: Email Verification on Registration + AI Auto-Scheduling

Date: 2026-12-04
Status: Draft for approval

## Intent

Two changes to StudyFlow:

1. **Email verification at registration.** When a user submits the registration form with an email, the system sends a 6-digit confirmation code to that email. The account is only created after the user enters the correct code. This guarantees the email is real (used for reminders and password reset) and reduces fake signups.
2. **AI auto-scheduling after analysis.** After an AI deadline/risk analysis completes, the system automatically arranges study blocks with the existing deterministic scheduler so the calendar reflects the analysis. The user can turn this off with a settings toggle (default: on).

## Goals

- Registration does not create a `User` row until the email code is verified.
- Verification codes are secure: hashed at rest, expire, limited attempts, resend cooldown, rate limited.
- The pending registration survives a lost session (DB-backed, as chosen).
- After a deadline/risk analysis, unlocked auto-generated study blocks are refreshed from current tasks/availability, respecting the existing `ScheduleOptimizer` rules.
- Auto-scheduling is a per-user toggle in AI settings, default **on**.
- Existing behavior is preserved when the toggle is off.

## Non-goals

- Changing the scheduling algorithm itself or letting the LLM place blocks directly. AI still only interprets; the deterministic `ScheduleOptimizer` decides times. (Chosen approach 1; matches the project's stated rule that AI does not change scheduling results.)
- Email verification for login, email change, or password reset. Only registration.
- Sending HTML email templates; plain-text email is enough.
- Multi-step wizard UI; a single code entry page is enough.

## Constraints

- Django project, custom `User` model in `apps/accounts`.
- Dev uses `EMAIL_BACKEND=console`; production uses SMTP via `.env` (already configured). Tests run with Celery eager.
- No linter/test runner configured; verification is manual + Django test client.
- Follow existing templates (`templates/accounts/*.html`, `templates/ai_assistant/*.html`) and CSS classes (`auth-*`, `field`, `card`, `btn`).
- Rate limiting middleware exists (`apps/accounts/limits.py`); add the new POST endpoints to it.

## Approaches Considered

### Email verification

- **A. Session-based pending registration** — store form data + code in session. Simple, no DB rows; but lost on browser close and weaker against abuse.
- **B. DB-backed pending registration (chosen)** — a `EmailVerification` row stores email, hashed code, hashed password, profile fields, expiry, attempts, last send time. Survives session loss, supports resend/attempts/expiry cleanly.
- **C. Create inactive `User` immediately, activate on verify** — works, but leaves unverified users in the DB and complicates uniqueness/cleanup.

### AI auto-scheduling

- **1. Auto-run `ScheduleOptimizer` after analysis (chosen)** — respects the existing architecture; AI only advises, the algorithm schedules. Toggle default on.
- **2. AI returns structured hints fed into the optimizer** — more complex, AI influences ordering/windows indirectly.
- **3. AI generates blocks directly** — rejected; conflicts with project design and risks conflicts.

## Design

### 1. Email verification (DB-backed)

**Model** `apps/accounts/models.py`: `EmailVerification`

- `email` — `EmailField`, `db_index=True`
- `code_hash` — `CharField(max_length=128)` (Django password hasher)
- `pending_data` — `JSONField` holding `username`, `email`, `full_name`, `timezone`, `daily_study_goal_hours`, and the already-hashed `password` (from `make_password`)
- `attempts` — `PositiveSmallIntegerField(default=0)`
- `last_sent_at` — `DateTimeField`
- `expires_at` — `DateTimeField`
- `created_at` — `DateTimeField(auto_now_add=True)`

Index on `email`. On each successful send, delete any older rows for the same email.

**Flow**

1. `POST /accounts/register/` — validate `CustomUserCreationForm` as today but do not save.
   - Generate a random 6-digit code.
   - Hash password with `make_password`; build `pending_data`.
   - Delete prior `EmailVerification` rows for the email; create a new row with `code_hash=make_password(code)`, `expires_at=now+10min`.
   - Send plain-text email with the code (`send_mail`). On send failure: keep the row, show an error message, allow resend.
   - Redirect to `/accounts/register/verify/<token>/` where `<token>` is `signing.dumps({'id': row.pk})` (stateless; survives session loss).
2. `GET verify` — decode token, load non-expired row, show masked email + code input + resend button. Invalid/expired token → redirect to register with a message.
3. `POST verify` — decode/load row; reject if expired or `attempts >= 5`.
   - `check_password(code, row.code_hash)`: on failure increment `attempts`; at 5 delete row and send back to register; otherwise show remaining attempts.
   - On success: re-check username/email uniqueness; create `User` from `pending_data` with the stored password hash (`user.password = pending['password']`), save, delete the row, `login(request, user)`, success message, redirect to dashboard.
4. `POST resend` — same token; enforce 60s cooldown from `last_sent_at`; regenerate code/hash, reset `expires_at`, update `last_sent_at`, send email, redirect back with a message.

**Cleanup**: delete expired rows opportunistically when sending/resending. No new Celery task required.

**Security/limits**

- Code: 6 digits, hashed with Django's password hasher; 10-minute expiry; 5 attempts; 60s resend cooldown.
- Add `/accounts/register/verify/` and `/accounts/register/resend/` POST limits to `AuthenticationRateLimitMiddleware` (e.g. verify 20/600s, resend 5/600s).
- Email uniqueness and username uniqueness re-validated at creation time to handle races.
- Token signed with `SECRET_KEY`; tampering fails `signing.loads`.

**Files**

- `apps/accounts/models.py` — add `EmailVerification`
- `apps/accounts/migrations/0004_emailverification.py`
- `apps/accounts/forms.py` — add `EmailVerificationForm` (code field)
- `apps/accounts/views.py` — change `register`; add `verify_registration`, `resend_registration_code`
- `apps/accounts/urls.py` — add verify + resend routes
- `apps/accounts/admin.py` — register model (read-only useful fields)
- `templates/accounts/register_verify.html` — new page
- `templates/accounts/verification_email.txt` + `verification_subject.txt` — new
- `apps/accounts/limits.py` — add endpoints
- `apps/accounts/views.py` / `studyflow/settings.py` — none beyond existing email settings

### 2. AI auto-scheduling

**Model** `apps/ai_assistant/models.py`: add to `AIConfiguration`

- `auto_schedule = models.BooleanField('Tự động sắp lịch sau khi phân tích', default=True)`

Migration: `0007_aiconfiguration_auto_schedule.py`.

**Behavior**

- In `apps/ai_assistant/tasks.py::generate_deadline_insight`, after `AIServiceBridge.analyze_schedule_and_deadlines(...)` returns an insight:
  - Load the user's `AIConfiguration`; if it exists and `auto_schedule` is true, run `ScheduleOptimizer(user).run()`.
  - Catch/log any exception so analysis still succeeds.
  - Record `auto_scheduled_blocks` (count) and a timestamp into `insight.details`, save with `update_fields=['details']`.
- Because `generate_insight` uses the task for both Celery-worker and inline paths, the scheduling happens in both.
- Only deadline/risk analysis triggers auto-scheduling. Daily summaries do not.

**Settings UI** `templates/ai_assistant/settings.html`

- Render the `auto_schedule` checkbox next to `is_active`, using the existing `checkbox-field` pattern, with helper text: "Sau khi AI phân tích xong, tự động xếp lại các khung học chưa khóa."
- `AIConfigurationForm.Meta.fields` gains `auto_schedule`.

**Insights UI** `templates/ai_assistant/insights.html`

- On a deadline/risk insight, if `insight.details.auto_scheduled_blocks` is present, show a small badge/note: "Đã tự động xếp N khung học" (0 → "Không có khung mới").

**Files**

- `apps/ai_assistant/models.py`, migration `0007_...`
- `apps/ai_assistant/forms.py`
- `apps/ai_assistant/tasks.py`
- `templates/ai_assistant/settings.html`, `templates/ai_assistant/insights.html`

## Testing / Verification

- `python manage.py makemigrations` then `migrate` cleanly.
- Manual: register → console shows code → wrong code fails and counts attempts → correct code creates user and logs in; resend respects cooldown; expired code rejected; duplicate username/email rejected at verify.
- Manual: enable auto_schedule, add tasks, run "Chạy phân tích mới" → unlocked auto blocks are created and the insight shows the count; disable toggle → no new blocks.
- `python manage.py check` and run existing tests (`apps/tests.py` etc.) if feasible.

## Resolved During Builder Check (my calls)

- **Losing the verification URL**: the verification email includes **both** the 6-digit code and a direct verification link. Re-submitting the registration form for the same email replaces the pending row and re-sends a fresh code, so the flow is always recoverable.
- **Expired pending row + resend**: resend **revives** an existing, not-yet-verified row even after expiry (new code, new expiry, `attempts=0`, updated `last_sent_at`). Expired rows are only pruned after 24 hours or on successful verification, so a late user can still resend. Verify itself still rejects an expired code.
- **Resend resets `attempts`** to 0. Abuse is bounded by the 60s cooldown plus the resend rate limit (5/600s).
- **Auto-scheduling only for a fresh analysis**: run the optimizer only when the task is called with `force=True` (a genuinely new analysis). `analyze_schedule_and_deadlines(force=False)` may return a cached insight; those do not reschedule or overwrite `details`. The UI "Chạy phân tích mới" already calls the task with `force=True`, so it always triggers.
- **Username/email conflict at verification time**: delete the pending row, redirect to the registration page with a specific message (username or email already in use) so the user can re-register with corrected data.

## Left to the Builder

- Exact CSS/classes for the verify page, using existing `auth-*` / `field` patterns.
- Wording of email subject/body and messages.
- Whether to add an admin list/filter for `EmailVerification` beyond basic registration.
- Exact numeric rate limits (proposed above).
