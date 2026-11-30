import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import App from './App'
import { resolveSlug } from './api'
import type { Site } from './types/site'

const site: Site = {
  company: {
    slug: 'bella', name: 'Bella Estética', tagline: 'Tu centro de confianza', description: 'Masajes y más',
    contact_email: 'hola@bella.example', contact_phone: '+56 2 2233 4455', website: null, instagram_url: null,
    currency: 'CLP', branding: { primary_color: '#0ea5e9', secondary_color: '#f59e0b', gallery: [] },
  },
  policies: { cancel_min_hours: 24, late_cancel_fee_pct: 50 },
  branches: [{ id: 'b1', name: 'Providencia', address: 'Av. Providencia 1234', city: 'Santiago', phone: null,
    maps_url: null, directions: null, hours_text: 'lunes 09:00-19:00', hours: [{ weekday: 0, start: '09:00', end: '19:00' }] }],
  services: [{ category: 'Masajes', items: [{ id: 's1', name: 'Masaje Relajante', description: null,
    duration_minutes: 60, price: 35000, price_max: 35000, price_label: '$35.000', bookable: true }] }],
  faqs: [{ question: '¿Cómo pago?', answer: 'En el local.' }],
  contact_channels: { whatsapp: { enabled: true, url: 'https://wa.me/56912345678' }, telegram: { enabled: false, url: null } },
}

function mockFetch(body: unknown, ok = true) {
  globalThis.fetch = vi.fn().mockResolvedValue({ ok, status: ok ? 200 : 404, json: () => Promise.resolve(body) }) as never
}

describe('Landing (multi-tenant, DB-driven)', () => {
  beforeEach(() => mockFetch(site))
  afterEach(() => cleanup())

  it('fetches the tenant site from the core API', async () => {
    render(<App slug="bella" />)
    expect(screen.getByRole('status')).toBeInTheDocument()
    await screen.findAllByText('Bella Estética')
    expect(globalThis.fetch).toHaveBeenCalledWith(expect.stringMatching(/\/public\/sites\/bella$/))
  })

  it('renders services and prices from the database', async () => {
    render(<App slug="bella" />)
    expect(await screen.findByText('Masaje Relajante')).toBeInTheDocument()
    expect(screen.getByText('$35.000')).toBeInTheDocument()
    expect(screen.getByText('Av. Providencia 1234, Santiago')).toBeInTheDocument()
    expect(screen.getByText('¿Cómo pago?')).toBeInTheDocument()
  })

  it('uses WhatsApp as primary CTA and hides disabled Telegram', async () => {
    render(<App slug="bella" />)
    const links = await screen.findAllByRole('link', { name: /agenda tu hora por whatsapp/i })
    expect(links[0]).toHaveAttribute('href', expect.stringContaining('https://wa.me/56912345678?text='))
    expect(screen.queryByRole('link', { name: /telegram/i })).toBeNull()
  })

  it('applies company brand colours', async () => {
    render(<App slug="bella" />)
    await screen.findByText('Masaje Relajante')
    expect(document.documentElement.style.getPropertyValue('--brand-primary')).toBe('#0ea5e9')
    expect(document.getElementById('ld-business')?.textContent).toContain('Av. Providencia 1234')
  })

  it('shows an error when the tenant does not exist', async () => {
    mockFetch({}, false)
    render(<App slug="nope" />)
    await waitFor(() => expect(screen.getByText(/No pudimos cargar/)).toBeInTheDocument())
  })
})

describe('resolveSlug', () => {
  it('uses the first subdomain', () => {
    expect(resolveSlug('bella.ayudio.cl')).toBe('bella')
    expect(resolveSlug('www.ayudio.cl')).toBeNull()
    expect(resolveSlug('localhost')).toBeNull()
  })
})
