import type { Site } from '../types/site'

export function Footer({ site }: { site: Site }) {
  return (
    <footer className="bg-gray-900 text-gray-400 text-sm">
      <div className="max-w-7xl mx-auto px-4 py-8 flex flex-col sm:flex-row justify-between gap-4">
        <p>© {new Date().getFullYear()} {site.company.name}</p>
        <p>Reservas con tecnología <span className="text-white font-medium">Ayudio</span></p>
      </div>
    </footer>
  )
}
