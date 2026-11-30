import type { Site } from '../types/site'

export function Services({ site }: { site: Site }) {
  if (site.services.length === 0) return null
  return (
    <section id="servicios" className="bg-white" aria-labelledby="servicios-title">
      <div className="section-container">
        <h2 id="servicios-title" className="section-title">Servicios y precios</h2>
        <p className="section-subtitle">Precios vigentes. El pago se realiza en el local.</p>
        <div className="grid gap-8 md:grid-cols-2">
          {site.services.map((cat) => (
            <div key={cat.category} className="card">
              <h3 className="text-xl font-bold text-primary-700 mb-4">{cat.category}</h3>
              <ul className="divide-y divide-gray-100">
                {cat.items.map((s) => (
                  <li key={s.id} className="py-3 flex items-start justify-between gap-4">
                    <div>
                      <p className="font-medium text-gray-900">{s.name}</p>
                      {s.description && <p className="text-sm text-gray-500">{s.description}</p>}
                      <p className="text-xs text-gray-400 mt-1">{s.duration_minutes} min</p>
                    </div>
                    <span className="font-semibold text-gray-900 whitespace-nowrap">{s.price_label}</span>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
        <p className="text-center text-sm text-gray-500 mt-8">
          Cancela o reprograma sin costo hasta {site.policies.cancel_min_hours} h antes.
        </p>
      </div>
    </section>
  )
}
