# Ayudio — AI booking & customer-service platform for beauty salons

Ayudio is a **multi-company (SaaS) platform**: every salon (company) gets its own branded landing page,
its own WhatsApp (and optionally Telegram) assistant that answers questions and books, reschedules
and cancels appointments, and an admin API to manage branches, staff, services, prices, schedules,
bookings and a document knowledge base.

```
                 ┌──────────────────────────┐        ┌─────────────────────────────────────────────┐
 customers ───►  │  landing (React, per     │  GET   │  core-service  (FastAPI, modular monolith)   │
 (web)           │  tenant: bella.ayudio.cl)│ ─────► │  ─ tenancy: companies, branches, admin users │
                 └──────────────────────────┘ public │  ─ catalog: services, prices, staff, hours   │
                                                     │  ─ scheduling + bookings (no double booking) │
 customers ───►  ┌──────────────────────────┐        │  ─ knowledge base (RAG, pgvector)            │
 (WhatsApp,      │  bot-service             │ ─────► │  ─ jobs: email+.ics, Google Calendar,        │
  Telegram,      │  webhooks · AI agent ·   │internal│          reminders, document ingestion       │
  voice notes)   │  voice (STT/TTS)         │  API   └──────────────┬──────────────────────────────┘
                 └───────────┬──────────────┘                       │
                             │ NVIDIA NIM (LLM)        PostgreSQL 16 + pgvector  ·  Redis (bot state)
 admins ───────────────────────────────────────────►  admin API (JWT)  — single source of truth
```

## Key principles

1. **Multi-company from the ground up.** Every business row belongs to a company; staff, hours,
   exceptions and bookings also belong to a branch. Admin roles: `platform_admin` (Ayudio staff),
   `company_admin` (salon owner) and `branch_manager` (one branch). Tenant isolation is enforced in
   every query and covered by tests (`core-service/tests/test_tenancy_security.py`).
2. **The database is the single source of truth.** The landing page, the assistant and the knowledge
   base all read the same data. Prices, hours and addresses are never hard-coded.
3. **RAG complements the database and must agree with it.** The catalog is automatically projected
   into the vector index ("catalog chunks"). Uploaded PDF/Word/Excel files are checked against the
   database. When a document states a different price or duration, the contradicting line is redacted
   from search results until an admin fixes the document, updates the catalog, or accepts the conflict.
4. **The AI never books on its own.** The model can only *propose* a booking, change or cancellation.
   The system shows a summary computed from the database, and the action runs only after the customer
   confirms (button or "sí"). Company and customer identity come from the verified channel, never from
   the model.
5. **WhatsApp first.** WhatsApp is enabled by default for new companies; Telegram is optional.
   Each channel is enabled or disabled per company from the admin API.

## Repository layout

| Path | What |
|---|---|
| `core-service/` | FastAPI + SQLAlchemy 2 (async) + Alembic. Admin, platform, public and internal APIs, the job worker and the knowledge base. |
| `bot-service/` | FastAPI. WhatsApp Cloud API and Telegram webhooks, the channel-independent conversation engine, the LLM agent (NVIDIA NIM) and voice. |
| `landing/` | React + Vite + Tailwind. One build serves every tenant (resolved by subdomain); brand colours come from the database. |
| `admin/` | Admin web panel (React + TypeScript). One panel for all companies; role-aware (platform admin, company admin, branch manager). |
| `e2e/` | Cross-service tests: WhatsApp webhook → bot → core → PostgreSQL. |
| `deploy/nginx/` | Edge proxy for production (TLS, `/internal` never exposed). |
| `docs/ARCHITECTURE.md` | Design details and decisions. |

## Quick start (Docker)

```bash
cp .env.example .env            # defaults work for a local demo (LLM in "menu" mode, console emails)
docker compose up -d --build
docker compose run --rm core python -m app.seed     # demo tenants "bella" and "studio-nails"
```

| URL | |
|---|---|
| http://localhost:3001 | **Admin panel**. Login: `admin@bella.example` / `cambiame-123` |
| http://localhost:3000 | Landing of the demo salon (`VITE_COMPANY_SLUG=bella`) |
| http://localhost:8001/docs | Core API (OpenAPI). Login: `admin@bella.example` / `cambiame-123` |
| http://localhost:8000/health | bot-service |

Demo users (password `SEED_PASSWORD`, default `cambiame-123`): `platform@ayudio.example` (platform admin),
`admin@bella.example` (company admin), `lascondes@bella.example` (branch manager),
`admin@studio.example` (second tenant).

To use the AI assistant, set `LLM_PROVIDER=nim` and `LLM_API_KEY` (get a key at build.nvidia.com).
Without a key the bot still works in deterministic **menu mode** (services, my bookings, talk to a person).

### Connecting WhatsApp (Meta Cloud API)

1. In Meta for Developers, create an app with the WhatsApp product, and note the **phone number ID**,
   a **permanent access token** (system user) and the **app secret**.
2. Configure the webhook URL `https://api.<your-domain>/webhooks/whatsapp` with the verify token
   `WHATSAPP_VERIFY_TOKEN`, and subscribe to the `messages` field. Put the app secret in `WHATSAPP_APP_SECRET`.
   For local testing, expose port 8000 with a tunnel (ngrok, cloudflared).
3. Connect the company (as its admin):
   ```bash
   curl -X PUT $API/admin/channels/whatsapp -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
     -d '{"enabled": true, "external_id": "<PHONE_NUMBER_ID>", "public_handle": "+56912345678",
          "credentials": {"access_token": "<TOKEN>"}}'
   ```
   Inbound messages are routed to the company by `phone_number_id`. Companies that use their own Meta
   app can also store `"app_secret"` in their credentials. Credentials are encrypted at rest
   (`SECRETS_ENCRYPTION_KEY`) and are never returned by the admin API.

### WhatsApp reminders (template messages)

WhatsApp only allows a business to write first, outside the 24 h window after the customer's last message,
with a **template approved by Meta**. Reminders therefore use a template. Create it in WhatsApp Manager
(category *Utility*, language Spanish), for example:

> **recordatorio_cita** — Hola {{1}} 👋 Te recordamos tu reserva de {{2}} el {{3}} en {{4}}. Código {{5}}.
> Quick-reply buttons: `Confirmo asistencia` · `Cambiar hora` · `Cancelar`

After approval, enable it in the panel (Configuración → Canales → Recordatorios por WhatsApp), choosing the
name, language and hours before. Use **Enviar prueba** to check it. Then:
- **Confirmo asistencia** marks the booking as confirmed by the client (✔️ in the agenda).
- **Cambiar hora** hands the conversation to the assistant.
- **Cancelar** shows the cancellation summary, which still has to be confirmed.

Email reminders are sent as well when the client has an email.

### Google Calendar

1. Platform, once: create an OAuth client (Google Cloud → APIs & Services → Credentials → *Web
   application*). Enable the Google Calendar API. Add the redirect URI
   `https://api.<domain>/calendar/oauth/callback`. Set `GOOGLE_OAUTH_CLIENT_ID`,
   `GOOGLE_OAUTH_CLIENT_SECRET`, `GOOGLE_OAUTH_REDIRECT_URI` and `CALENDAR_BACKEND=google`.
2. Each company: Configuración → Google Calendar → **Conectar con Google** (the salon's account). Then
   assign a calendar to each professional (Equipo → Editar).
3. Every booking is written to the professional's calendar. Every 10 minutes, the busy times of those
   calendars (events the team adds in Google) are imported as blocks, so the assistant never offers those
   times. Ayudio's own events, "free" events and declined invitations are ignored.

### Scanned documents (OCR)

The knowledge base accepts scanned PDFs and photos (PNG/JPG/TIFF). Pages without digital text are OCR'd
with Tesseract (Spanish, bundled in the core image), or with a NIM vision model (`OCR_PROVIDER=nim_vision`).
The extracted text goes through the same consistency checks. The panel shows which pages were OCR'd,
the confidence, and a warning when the scan is hard to read.

### Connecting Telegram (optional)

```bash
curl -X PUT $API/admin/channels/telegram -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"enabled": true, "external_id": "MiSalonBot", "public_handle": "@MiSalonBot", "credentials": {"bot_token": "<BOTFATHER_TOKEN>"}}'
curl -X POST $API/admin/channels/telegram/register-webhook -H "Authorization: Bearer $TOKEN"
```

### Onboarding a new salon (platform admin)

```bash
curl -X POST $API/platform/companies -H "Authorization: Bearer $PLATFORM_TOKEN" -H 'Content-Type: application/json' -d '{
  "slug": "glow", "name": "Glow Studio", "timezone": "America/Santiago", "currency": "CLP",
  "admin_email": "owner@glow.cl", "admin_full_name": "Owner", "admin_password": "a-strong-password",
  "first_branch": {"name": "Centro", "slug": "centro", "address": "Av. Siempre Viva 123",
                   "hours": [{"weekday": 0, "start": "09:00", "end": "19:00"}]}}'
```

The owner then logs in (`POST /auth/login`) and configures services (`/admin/services`), staff with
email, phone, role, specialties, branch, services, per-professional prices and weekly schedule
(`/admin/professionals`), exceptional hours and closures (`/admin/exceptions`), FAQs, policies and
branding (`PATCH /admin/company`), channels, and the knowledge base.

## Features by module

**Booking (core-service)**
- Availability = (branch hours ∩ staff hours) ∪ extra hours − blocks − bookings, including cleanup
  buffers. Computed per branch time zone, DST-safe.
- A PostgreSQL exclusion constraint makes double booking impossible, even under concurrent requests.
- Idempotent creation; non-guessable booking codes; price snapshot stored on each booking.
- Per-company policies: cancellation window and late-cancellation fee, minimum notice, booking
  horizon, slot grid, maximum active bookings per client, whether a client email is required.
- Emails with `.ics` attachments to the **client and the professional** (and optionally the admin) on
  confirm, reschedule and cancel, plus 24 h reminders. Delivered by a durable job queue (retries, backoff).
- Google Calendar sync into each professional's calendar. Credentials are set per company, through a
  service account or OAuth refresh token.
- Human handoff: the bot stays silent, the admin sees the transcript and replies through the same
  channel (`/admin/handoffs/{id}/reply`), and the bot resumes when the handoff is closed (or after 24 h).

**Assistant (bot-service)**
- WhatsApp: text, buttons, lists and voice notes; signature (`X-Hub-Signature-256`) verification;
  de-duplication of Meta retries. Telegram: per-company bot, secret-token verification, inline buttons.
- Tool-using agent on NVIDIA NIM (OpenAI-compatible API). Tools: `list_services`,
  `check_availability`, `search_knowledge`, `get_my_bookings`, `update_my_profile`,
  `propose_booking`, `propose_reschedule`, `propose_cancellation`, `request_human`.
- Knows today's date, branches, hours and policies. Conversation state lives in Redis (shared by
  replicas), with per-conversation locks and a per-user rate limit that protects the LLM quota.
- Falls back to a deterministic menu when the LLM is unavailable.

**Knowledge base (RAG, core-service)**
- Upload PDF, DOCX, XLSX/XLS, CSV or TXT (`POST /admin/knowledge/documents`). Extraction pulls both
  **text and tables**. Chunking is structure-aware (table rows keep their headers), with embeddings and
  metadata (page/sheet/section). Documents can be replaced (`PUT .../file`) or reprocessed.
- Hybrid search (pgvector cosine + Spanish full-text search, RRF fusion), scoped by company and branch.
- Consistency with the database: conflicts are listed at `/admin/knowledge/conflicts`, and
  `/admin/knowledge/search` shows exactly what the assistant would retrieve.
- Embeddings: NVIDIA NIM (`baai/bge-m3`, multilingual, 1024-d) in production, or a local
  deterministic embedder for development.

**Voice**
- Incoming voice notes are transcribed (faster-whisper locally, or any OpenAI-compatible
  `/audio/transcriptions` endpoint). The reply goes back as text **plus** a voice note (Piper locally, or
  any OpenAI-compatible `/audio/speech` endpoint), converted with ffmpeg to OGG/Opus, the format
  WhatsApp and Telegram require. This can be enabled per company (`voice_replies_enabled`).

**Landing**
- Data-driven from `GET /public/sites/{slug}`: services and prices, branches and hours, FAQs, brand
  colours and logo. WhatsApp is the primary call to action; Telegram appears only if enabled.
  JSON-LD is generated from the database.

## Admin panel

`admin/` is the web panel for every company:
- agenda by professional with real availability;
- clients;
- the human-handoff inbox;
- services and per-professional prices;
- staff with weekly schedules and Google calendars;
- closures and extra hours;
- branches;
- the knowledge base (uploads, OCR, conflicts, search tester);
- settings (branding, policies, assistant style, WhatsApp/Telegram, reminder template, Google Calendar, users, FAQs).

Platform admins manage companies from the same panel. Details in `admin/README.md`.

## Tests

Requirements: PostgreSQL 16 with the `pgvector`, `btree_gist` and `unaccent` extensions (e.g. the
`pgvector/pgvector:pg16` image), ffmpeg for the voice tests, and `tesseract-ocr` + `tesseract-ocr-spa`
for the OCR tests (skipped if missing).

```bash
cd core-service && pip install -r requirements-dev.txt
TEST_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/ayudio_test pytest
cd ../bot-service && pip install -r requirements-dev.txt && pytest
cd ../e2e && E2E_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/ayudio_e2e pytest
cd ../landing && npm ci && npm run lint && npm run typecheck && npm test && npm run build
cd ../admin && npm ci && npm run lint && npm run typecheck && npm test && npm run build
```

CI (`.github/workflows/ci.yml`) runs all of the above, then builds and pushes images and deploys from `main`.

## Deploy (single VM)

1. DNS: `api.<domain>`, `admin.<domain>` and `*.<domain>` → the VM.
2. `.env` with `ENVIRONMENT=production` and real secrets. The services refuse to start with development
   secrets, with unsigned WhatsApp webhooks, or without Redis.
3. Certificates: `api.<domain>` via the certbot webroot; the wildcard `*.<domain>` needs a DNS-01
   challenge (use your DNS provider's certbot plugin).
4. `docker compose -f docker-compose.prod.yml up -d`. Create the first platform admin with
   `BOOTSTRAP_ADMIN_EMAIL` and `BOOTSTRAP_ADMIN_PASSWORD`.

## Status and next steps

Verified in this repository: unit, integration and end-to-end tests against real PostgreSQL and
pgvector, real ffmpeg audio conversion, real PDF/DOCX/XLSX parsing, real Tesseract OCR, and the admin
panel driven in headless Chrome against the real stack. External services (Meta,
Telegram, NVIDIA NIM, Google Calendar, SMTP) are tested against their documented HTTP contracts with
mocks. **Validate them with real credentials before going live.**

Next steps:
- Billing and usage metering per company (messages, LLM tokens, bookings).
- Client-facing self-service links (reschedule/cancel from the confirmation email).
- Deeper analytics in the panel (occupancy per professional, no-show rates, channel conversion).
