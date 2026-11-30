# Architecture and design decisions

## Services

| Service | Responsibility | State |
|---|---|---|
| core-service (API) | Tenancy, admin/platform/public/internal APIs, bookings, knowledge base | PostgreSQL |
| core-service (worker) | Job queue: emails, calendar sync, reminders, document ingestion, catalog sync | PostgreSQL |
| bot-service | Webhooks, conversation engine, LLM agent, voice | Redis (conversation state, locks, dedup, rate limits) |
| landing | Tenant website | none (reads the public API) |
| admin | Admin web panel (all companies, role-aware) | none (admin API + JWT) |

**Why a modular monolith for the core?** Bookings, catalog and knowledge share one transactional
database. A price change must update the public site, the assistant's answers and the knowledge index
consistently. Keeping them in one service makes that a single transaction plus a queued job, rather
than a distributed consistency problem. The packages (`services/`, `knowledge/`, `jobs/`, `api/`) stay
separable if a module ever needs to scale independently.

**Why pgvector rather than Databricks?** One salon has hundreds to thousands of chunks. pgvector
(HNSW) in the same PostgreSQL gives transactional consistency with the catalog, tenant filtering in the
same query, and hybrid search with Spanish full-text search, at no extra infrastructure cost.
`knowledge/search.py` sits behind one function, so an external vector store can replace it later.

## Multi-tenancy

- `companies` is the tenant. Every business table has `company_id`. Branch-scoped tables (staff,
  hours, exceptions, bookings, branch documents) also have `branch_id`.
- Admin JWTs carry the user. The company is taken **from the user**, never from the request (platform
  admins choose one with `X-Company-Id`). Branch managers are restricted by `AdminContext.ensure_branch`.
- Internal API: the bot resolves the company from the verified channel (WhatsApp `phone_number_id` or
  Telegram webhook path plus secret). Every internal route takes `company_id` from that resolution,
  and ownership checks (`booking.client_id == client_id`) return 404, not 403, so they don't leak
  whether a booking code exists.
- The same person is a different `client` in each company (per-tenant privacy).
- Channel and calendar credentials are Fernet-encrypted at rest and write-only in the admin API.

Possible hardening later: PostgreSQL Row-Level Security as defence in depth.

## Data model (main tables)

```
companies ─┬─ branches ─┬─ branch_hours (weekday 0=Mon, opens, closes)
           │            └─ professionals ─┬─ staff_schedules (weekday, start, end)
           │                              └─ professional_services (service, price_override)
           ├─ services (duration, buffer, price)          schedule_exceptions (block|extra, branch/professional)
           ├─ users (platform_admin|company_admin|branch_manager)
           ├─ channel_configs (whatsapp|telegram, enabled, external_id, encrypted credentials)
           ├─ clients (whatsapp_id / telegram_user_id unique per company)
           ├─ bookings (starts_at, ends_at, blocked_until, status, price snapshot, code, idempotency_key)
           ├─ handoffs (transcript, open/closed)
           ├─ faqs
           ├─ knowledge_documents ── knowledge_chunks (embedding vector(1024), tsv, has_conflict)
           │                     └── knowledge_conflicts (price|duration mismatch, open|ignored|resolved)
jobs (durable queue)
```

All timestamps are `timestamptz` (UTC). Schedules are wall-clock times interpreted in the branch time
zone (`branch.timezone` or `company.timezone`).

## Booking guarantees

1. **Availability** is a pure function (`services/availability_engine.py`) with exhaustive unit tests:
   intersection of branch and staff hours, extra hours, blocks, existing bookings **including their
   cleanup buffer**, minimum notice, horizon, grid alignment and DST.
2. **No double booking:** on creation the slot is re-validated, and the table has
   `EXCLUDE USING gist (professional_id WITH =, tstzrange(starts_at, blocked_until) WITH &&) WHERE
   status='confirmed'`. Concurrent requests for the same slot produce exactly one booking; the others get
   `409 slot_unavailable` with alternatives.
3. **Idempotency:** `(company_id, idempotency_key)` is unique. The bot uses the confirmation token, so
   double taps and webhook retries never create duplicates.
4. **Side effects** (emails, calendar) are written to the `jobs` table in the same transaction as the
   booking (transactional outbox). A rolled-back booking sends nothing, and a temporary SMTP or Google
   outage is retried with exponential backoff.

## Assistant safety model

```
user text ─► engine ─► LLM (system prompt: date, branches, policies, client profile, rules)
                         │ tool calls (business args only)
                         ▼
                  tools.py ── company_id / client_id injected from the verified channel
                         │
      read tools ────────┤ list_services, check_availability, search_knowledge, get_my_bookings
      profile ───────────┤ update_my_profile
      propose_* ─────────┘ validate in core (dry-run) ─► pending action (token, 15 min TTL)
                                                           │
                 summary built from DB data + [Confirmar] [Cancelar] buttons
                                                           │ user confirms (button or "sí")
                                                           ▼
                                             engine executes create/reschedule/cancel
```

- The tool-calling protocol follows the OpenAI specification: assistant `tool_calls` come before the
  `tool` results, history is trimmed only at user turns, and tool rounds are bounded. Tests use a fake
  LLM that rejects protocol violations the way the real API does.
- Results and summaries are deterministic texts, so the model cannot misstate a price or time.
- The rate limit per user (Redis counter) protects the NIM free-tier quota.
- If the LLM fails, the bot falls back to a deterministic menu.

## Knowledge base (RAG) pipeline

```
upload ─► knowledge.ingest job ─► extract (pdfplumber/python-docx/openpyxl/xlrd/csv: text + tables;
                                  pages without digital text and photos → OCR: Tesseract spa / NIM vision)
       ─► chunk (paragraph packing with overlap; table rows as "Header: value" with sheet/section title)
       ─► embed (NIM bge-m3 "passage" | local hash) ─► insert chunks (vector + Spanish tsvector)
       ─► consistency check against the catalog ─► conflicts + chunk flags

catalog change (service/price/staff/hours/FAQ/policy) ─► knowledge.catalog_sync job (deduplicated)
       ─► rebuild catalog chunks from the DB ─► re-check every document (conflicts open/resolve)

search(query) ─► vector top-20 ∪ full-text top-20 ─► RRF ─► redact lines with open conflicts ─► top-k
```

**Consistency rule:** in each chunk, the detector finds mentions of catalog services (accent,
punctuation and case insensitive; "Masaje Relajante 60 min" also matches "masaje relajante"). It
reads the facts stated in the same sentence or table row, or in directly following sentences that start
with a label such as "Precio:" or "Duración:". A price outside {base price, per-professional
overrides}, or a different duration, becomes a conflict. Conflicts resolve automatically when the
document or the catalog is fixed, and an admin can accept one (for example, a documented promotion).

## Reminders

```
booking.reminders (every 5 min) ─► confirmed bookings within the company's window (template hours_before,
                                   default 24 h), reminder_sent_at IS NULL
   ├─ email (client) with .ics
   └─ whatsapp.reminder job ─► bot-service /internal/send-template ─► Meta template message with
                               quick-reply payloads rem:<confirm|reschedule|cancel>:<code>
quick reply ─► bot engine: confirm → client_confirmed_at; cancel → pending cancellation + confirm buttons;
               reschedule → assistant turn (or human handoff in menu mode)
```

## Google Calendar

- **OAuth connect:** `/admin/calendar/oauth/start` returns Google's consent URL with a signed, 10-minute
  `state` (company + user). Google redirects to the public `/calendar/oauth/callback`. The code is
  exchanged for a refresh token, stored encrypted, and the browser returns to the panel.
- **Write:** the `calendar.upsert` / `calendar.delete` jobs keep each booking as an event in the
  professional's calendar, tagged `ayudio_booking_id`.
- **Read:** `calendar.pull_all` (every 10 min) fans out `calendar.pull_busy` per company. Events are
  listed (recurrences expanded) and filtered: cancelled, "free", declined and Ayudio-created events are
  skipped; all-day events block whole local days. Each professional's `source='google'` blocks are
  replaced. If a professional's sync fails, her previous blocks are kept and the error is shown in the panel.

## Jobs

`jobs` table with `SELECT … FOR UPDATE SKIP LOCKED` (safe with several workers), retries with
exponential backoff, de-duplication keys for coalescing (catalog sync), requeueing of jobs from crashed
workers, and periodic reminders and auto-completion of past bookings.

## Known limitations

- Meta must approve each company's reminder template before WhatsApp reminders can be sent.
- Google busy-time import runs every 10 minutes: an event added in Google may take up to 10 minutes to
  block availability.
- OCR quality depends on the scan. Low-confidence pages are flagged for review in the panel.
