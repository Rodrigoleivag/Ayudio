# core-service

FastAPI + SQLAlchemy 2 (async) + Alembic + PostgreSQL 16/pgvector. See `../docs/ARCHITECTURE.md`.

| Package | |
|---|---|
| `app/api/` | `auth`, `platform` (tenants), `admin_*` (company panel), `internal` (bot-service only), `public` (landing) |
| `app/services/` | availability engine, bookings, notifications (.ics), Google Calendar, email |
| `app/knowledge/` | extraction, chunking, embeddings, catalog projection, consistency checks, hybrid search |
| `app/jobs/` | durable queue + worker (`python -m app.jobs.worker`) |
| `alembic/` | migrations (`alembic upgrade head`; a test enforces that models and migrations match) |

```bash
pip install -r requirements-dev.txt
alembic upgrade head && uvicorn app.main:app --reload --port 8001   # API
python -m app.jobs.worker                                           # worker
python -m app.seed                                                  # demo tenants
TEST_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/ayudio_test pytest
```
