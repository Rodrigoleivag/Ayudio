import { useEffect, useState } from 'react'
import { fetchSite, resolveSlug } from './api'
import { applyBranding } from './theme'
import { injectJsonLd } from './seo'
import type { Site } from './types/site'
import { Header } from './components/Header'
import { Hero } from './components/Hero'
import { Services } from './components/Services'
import { Gallery } from './components/Gallery'
import { Branches } from './components/Branches'
import { FAQ } from './components/FAQ'
import { Contact } from './components/Contact'
import { Footer } from './components/Footer'
import { FloatingChat } from './components/FloatingChat'

type State = { status: 'loading' } | { status: 'error'; message: string } | { status: 'ready'; site: Site }

export default function App({ slug = resolveSlug() }: { slug?: string | null }) {
  const [state, setState] = useState<State>({ status: 'loading' })

  useEffect(() => {
    if (!slug) {
      setState({ status: 'error', message: 'No se indicó la empresa (subdominio o VITE_COMPANY_SLUG).' })
      return
    }
    let cancelled = false
    fetchSite(slug)
      .then((site) => {
        if (cancelled) return
        applyBranding(site.company.branding)
        injectJsonLd(site)
        document.title = `${site.company.name}${site.company.tagline ? ' — ' + site.company.tagline : ''}`
        setState({ status: 'ready', site })
      })
      .catch(() => !cancelled && setState({ status: 'error', message: 'No pudimos cargar la información. Intenta de nuevo.' }))
    return () => { cancelled = true }
  }, [slug])

  if (state.status === 'loading') {
    return (
      <div className="min-h-screen flex items-center justify-center" role="status">
        <div className="w-10 h-10 border-4 border-primary-500 border-t-transparent rounded-full animate-spin" />
        <span className="sr-only">Cargando…</span>
      </div>
    )
  }
  if (state.status === 'error') {
    return <div className="min-h-screen flex items-center justify-center text-gray-600 p-8 text-center">{state.message}</div>
  }
  const { site } = state
  return (
    <div className="min-h-screen bg-white">
      <Header site={site} />
      <main>
        <Hero site={site} />
        <Services site={site} />
        <Gallery site={site} />
        <Branches site={site} />
        <FAQ site={site} />
        <Contact site={site} />
      </main>
      <Footer site={site} />
      <FloatingChat site={site} />
    </div>
  )
}
