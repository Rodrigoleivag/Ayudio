import type { Site } from '../types/site'

export function FAQ({ site }: { site: Site }) {
  if (site.faqs.length === 0) return null
  return (
    <section id="preguntas" className="bg-gray-50" aria-labelledby="faq-title">
      <div className="section-container max-w-3xl">
        <h2 id="faq-title" className="section-title">Preguntas frecuentes</h2>
        <div className="space-y-3 mt-8">
          {site.faqs.map((f) => (
            <details key={f.question} className="card group">
              <summary className="cursor-pointer font-semibold text-gray-900 list-none flex justify-between">
                {f.question}<span className="text-primary-600 group-open:rotate-45 transition-transform">+</span>
              </summary>
              <p className="mt-3 text-gray-600 whitespace-pre-line">{f.answer}</p>
            </details>
          ))}
        </div>
      </div>
    </section>
  )
}
