import type { Site } from './types/site'

const API = (import.meta.env.VITE_CORE_API_URL as string | undefined) ?? 'http://localhost:8001'

/** Tenant slug: VITE_COMPANY_SLUG (single-tenant deploy) or the first subdomain (bella.ayudio.cl). */
export function resolveSlug(hostname: string = window.location.hostname): string | null {
  const fromEnv = import.meta.env.VITE_COMPANY_SLUG as string | undefined
  if (fromEnv) return fromEnv
  const parts = hostname.split('.')
  if (parts.length >= 3 && parts[0] !== 'www') return parts[0]
  return null
}

export async function fetchSite(slug: string): Promise<Site> {
  const res = await fetch(`${API}/public/sites/${encodeURIComponent(slug)}`)
  if (!res.ok) throw new Error(`site ${slug}: HTTP ${res.status}`)
  return (await res.json()) as Site
}

export function whatsappLink(site: Site, text = 'Hola, quiero agendar una hora'): string | null {
  const { whatsapp } = site.contact_channels
  if (!whatsapp.enabled || !whatsapp.url) return null
  return `${whatsapp.url}?text=${encodeURIComponent(text)}`
}

export function telegramLink(site: Site): string | null {
  const { telegram } = site.contact_channels
  return telegram.enabled && telegram.url ? `${telegram.url}?start=landing` : null
}
