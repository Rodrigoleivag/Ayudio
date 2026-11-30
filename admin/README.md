# admin — panel de administración

React + TypeScript + Tailwind + React Router + React Query. One panel for every company: the tenant comes
from the logged-in user. Platform admins first pick a company, and requests then carry `X-Company-Id`.

| Screen | Who | What |
|---|---|---|
| Inicio | all | upcoming bookings, revenue, today's agenda, channel / calendar / knowledge status |
| Agenda | all (managers: own branch) | day view per professional, new booking from real availability, reschedule, cancel (fee waiver), completed / no-show |
| Clientes | all | search, edit, booking history |
| Conversaciones | all | handoff inbox: transcript, reply through the same channel, close (the assistant resumes) |
| Servicios | company admin edits | catalog: duration, cleanup buffer, price, active |
| Equipo | all (managers: own branch) | staff profile, branch, Google calendar, services + per-professional price, weekly schedule (split shifts) |
| Bloqueos y horas extra | all | holidays, vacations, extra attention hours; busy time imported from Google is read-only |
| Sucursales | all | address, contact, opening hours |
| Base de conocimiento | all (admins edit) | upload PDF/Word/Excel/images (OCR), processing status, chunks, conflicts with the catalog, search tester |
| Configuración | company admin | company and branding, policies and assistant style, WhatsApp (+ reminder template, test send) and Telegram, Google Calendar connect, users, FAQs |
| Empresas | platform admin | create and deactivate companies, manage any company |

```bash
npm ci
VITE_CORE_API_URL=http://localhost:8001 npm run dev     # http://localhost:3001
npm run lint && npm run typecheck && npm test && npm run build
```

## UI smoke test (real browser, real stack)

`e2e/smoke.mjs` drives the built panel in headless Chrome against a running stack (core API + worker +
bot-service, seeded with `python -m app.seed`). It:
- creates a booking from real availability;
- edits staff;
- uploads a scanned PDF (OCR);
- connects WhatsApp with a reminder template and sends a test reminder;
- simulates a WhatsApp customer asking for a person, then replies from the panel;
- starts the Google OAuth flow;
- adds a vacation block;
- checks the branch-manager and platform-admin views.

Screenshots are written to `e2e/screenshots/`.

```bash
CHROME_PATH=/path/to/chrome ADMIN_URL=http://localhost:3001 BOT_URL=http://localhost:8000 \
WA_APP_SECRET=<bot WHATSAPP_APP_SECRET> SCANNED_PDF=/path/to/scan.pdf npm run smoke
```
The WhatsApp steps need bot-service's `WHATSAPP_GRAPH_BASE` pointing to a Graph API stub (or real Meta
credentials).
