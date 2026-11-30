import type { Site } from '../types/site'
import { ChatCtas } from './ChatCtas'

export function Hero({ site }: { site: Site }) {
  const { company } = site
  const hero = company.branding.hero_image_url
  return (
    <section id="inicio" className="pt-28 pb-16 bg-gradient-to-b from-primary-50 to-white">
      <div className="max-w-5xl mx-auto px-4 text-center">
        <h1 className="text-4xl sm:text-5xl font-extrabold text-gray-900 text-balance">{company.name}</h1>
        {company.tagline && <p className="mt-4 text-xl text-primary-700 font-semibold">{company.tagline}</p>}
        {company.description && <p className="mt-4 text-lg text-gray-600 max-w-3xl mx-auto">{company.description}</p>}
        <div className="mt-8"><ChatCtas site={site} /></div>
        <p className="mt-3 text-sm text-gray-500">Agenda 24/7 con nuestra asistente: disponibilidad real y confirmación inmediata.</p>
        {hero && <img src={hero} alt="" className="mt-10 mx-auto rounded-3xl shadow-lg max-h-96 object-cover w-full" />}
      </div>
    </section>
  )
}
