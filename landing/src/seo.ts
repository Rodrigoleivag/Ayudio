import type { Site } from './types/site'

const SCHEMA_DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']

/** schema.org JSON-LD generated from the database (no hard-coded business data in index.html). */
export function buildJsonLd(site: Site): object {
  return {
    '@context': 'https://schema.org',
    '@type': 'BeautySalon',
    name: site.company.name,
    description: site.company.description ?? undefined,
    telephone: site.company.contact_phone ?? undefined,
    email: site.company.contact_email ?? undefined,
    url: typeof window !== 'undefined' ? window.location.origin : undefined,
    currenciesAccepted: site.company.currency,
    department: site.branches.map((b) => ({
      '@type': 'BeautySalon',
      name: `${site.company.name} ${b.name}`,
      address: { '@type': 'PostalAddress', streetAddress: b.address ?? undefined, addressLocality: b.city ?? undefined },
      telephone: b.phone ?? undefined,
      openingHoursSpecification: b.hours.map((h) => ({
        '@type': 'OpeningHoursSpecification', dayOfWeek: SCHEMA_DAYS[h.weekday], opens: h.start, closes: h.end,
      })),
    })),
  }
}

export function injectJsonLd(site: Site): void {
  const id = 'ld-business'
  document.getElementById(id)?.remove()
  const el = document.createElement('script')
  el.type = 'application/ld+json'
  el.id = id
  el.textContent = JSON.stringify(buildJsonLd(site))
  document.head.appendChild(el)
}
