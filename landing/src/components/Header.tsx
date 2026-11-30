import type { Site } from '../types/site'
import { whatsappLink } from '../api'

export function Header({ site }: { site: Site }) {
  const { company } = site
  const wa = whatsappLink(site)
  return (
    <header className="fixed top-0 inset-x-0 z-40 bg-white/95 backdrop-blur border-b border-gray-100">
      <nav className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 h-16 flex items-center justify-between" aria-label="Navegación principal">
        <a href="#inicio" className="flex items-center gap-2">
          {company.branding.logo_url ? (
            <img src={company.branding.logo_url} alt={company.name} className="h-9 w-auto" />
          ) : (
            <span className="text-2xl font-bold text-primary-700">{company.name}</span>
          )}
        </a>
        <div className="hidden md:flex items-center gap-8 text-gray-600 font-medium">
          <a href="#servicios" className="hover:text-primary-600">Servicios</a>
          {site.branches.length > 0 && <a href="#sucursales" className="hover:text-primary-600">{site.branches.length > 1 ? 'Sucursales' : 'Ubicación'}</a>}
          {site.faqs.length > 0 && <a href="#preguntas" className="hover:text-primary-600">Preguntas</a>}
          <a href="#contacto" className="hover:text-primary-600">Contacto</a>
        </div>
        {wa && <a href={wa} target="_blank" rel="noopener noreferrer" className="btn-primary hidden sm:inline-flex py-2">Agendar</a>}
      </nav>
    </header>
  )
}
