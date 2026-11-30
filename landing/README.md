# landing

Tenant website (React + Vite + Tailwind). One build serves every company:

- The company slug comes from the subdomain (`bella.ayudio.cl` → `bella`), or from `VITE_COMPANY_SLUG`
  for single-tenant deployments and local development.
- All content comes from `GET {VITE_CORE_API_URL}/public/sites/{slug}` (services, prices, branches, hours,
  FAQs, brand colours, contact channels). There is **no hard-coded business data**: edit it in the admin API.
- Brand colours are applied at runtime through CSS variables (`src/theme.ts`, `tailwind.config.cjs`).
- WhatsApp is the primary call to action. Telegram is shown only when the company enables it.

```bash
npm ci
VITE_CORE_API_URL=http://localhost:8001 VITE_COMPANY_SLUG=bella npm run dev
npm run lint && npm run typecheck && npm test && npm run build
```
