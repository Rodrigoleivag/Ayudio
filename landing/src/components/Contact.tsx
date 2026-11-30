import type { Site } from '../types/site'
import { ChatCtas } from './ChatCtas'

export function Contact({ site }: { site: Site }) {
  const { company } = site
  return (
    <section id="contacto" className="bg-white" aria-labelledby="contacto-title">
      <div className="section-container text-center">
        <h2 id="contacto-title" className="section-title">¿Hablamos?</h2>
        <p className="section-subtitle">Nuestra asistente responde al instante, y si lo necesitas te conecta con una persona del equipo.</p>
        <ChatCtas site={site} />
        <div className="mt-10 flex flex-wrap justify-center gap-8 text-gray-600">
          {company.contact_phone && <a href={`tel:${company.contact_phone.replace(/\s/g, '')}`}>{company.contact_phone}</a>}
          {company.contact_email && <a href={`mailto:${company.contact_email}`}>{company.contact_email}</a>}
          {company.instagram_url && <a href={company.instagram_url} target="_blank" rel="noopener noreferrer">Instagram</a>}
        </div>
      </div>
    </section>
  )
}
