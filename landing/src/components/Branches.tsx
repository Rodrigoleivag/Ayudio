import type { Site } from '../types/site'

const DAYS = ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo']

export function Branches({ site }: { site: Site }) {
  if (site.branches.length === 0) return null
  return (
    <section id="sucursales" className="bg-white" aria-labelledby="sucursales-title">
      <div className="section-container">
        <h2 id="sucursales-title" className="section-title">{site.branches.length > 1 ? 'Nuestras sucursales' : 'Dónde estamos'}</h2>
        <div className="grid gap-8 md:grid-cols-2">
          {site.branches.map((b) => (
            <article key={b.id} className="card">
              <h3 className="text-xl font-bold text-gray-900">{b.name}</h3>
              {b.address && <p className="mt-2 text-gray-700">{b.address}{b.city ? `, ${b.city}` : ''}</p>}
              {b.directions && <p className="text-sm text-gray-500 mt-1">{b.directions}</p>}
              {b.phone && <p className="text-sm mt-1"><a className="text-primary-700" href={`tel:${b.phone.replace(/\s/g, '')}`}>{b.phone}</a></p>}
              <table className="mt-4 w-full text-sm">
                <tbody>
                  {DAYS.map((day, wd) => {
                    const ranges = b.hours.filter((h) => h.weekday === wd)
                    return (
                      <tr key={day} className="border-t border-gray-100">
                        <th scope="row" className="py-1.5 text-left font-medium text-gray-600">{day}</th>
                        <td className="py-1.5 text-right text-gray-900">
                          {ranges.length ? ranges.map((r) => `${r.start}–${r.end}`).join(', ') : 'Cerrado'}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
              {b.maps_url && (
                <a href={b.maps_url} target="_blank" rel="noopener noreferrer" className="btn-secondary mt-4 py-2">Ver en el mapa</a>
              )}
            </article>
          ))}
        </div>
      </div>
    </section>
  )
}
