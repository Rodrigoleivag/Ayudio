import type { Site } from '../types/site'

export function Gallery({ site }: { site: Site }) {
  const images = site.company.branding.gallery ?? []
  if (images.length === 0) return null
  return (
    <section id="galeria" className="bg-gray-50" aria-labelledby="galeria-title">
      <div className="section-container">
        <h2 id="galeria-title" className="section-title">Nuestro espacio</h2>
        <div className="grid grid-cols-2 md:grid-cols-3 gap-4 mt-8">
          {images.map((src, i) => (
            <img key={src} src={src} alt={`${site.company.name} — foto ${i + 1}`} loading="lazy"
              className="rounded-2xl aspect-square object-cover w-full" />
          ))}
        </div>
      </div>
    </section>
  )
}
