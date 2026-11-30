import type { Site } from '../types/site'
import { whatsappLink } from '../api'
import { WhatsAppIcon } from './Icons'

export function FloatingChat({ site }: { site: Site }) {
  const wa = whatsappLink(site)
  if (!wa) return null
  return (
    <a href={wa} target="_blank" rel="noopener noreferrer" aria-label="Abrir chat de WhatsApp"
      className="fixed bottom-6 right-6 z-50 rounded-full p-4 shadow-xl text-white bg-[#25D366] hover:scale-105 transition-transform animate-bounce-subtle">
      <WhatsAppIcon className="w-7 h-7" />
    </a>
  )
}
