import type { Site } from '../types/site'
import { telegramLink, whatsappLink } from '../api'
import { TelegramIcon, WhatsAppIcon } from './Icons'

/** WhatsApp is the primary channel; Telegram is shown only when the company enabled it. */
export function ChatCtas({ site, compact = false }: { site: Site; compact?: boolean }) {
  const wa = whatsappLink(site)
  const tg = telegramLink(site)
  if (!wa && !tg) {
    return site.company.contact_phone ? (
      <a href={`tel:${site.company.contact_phone.replace(/\s/g, '')}`} className="btn-primary">
        Llámanos: {site.company.contact_phone}
      </a>
    ) : null
  }
  return (
    <div className={`flex flex-wrap gap-3 ${compact ? '' : 'justify-center'}`}>
      {wa && (
        <a href={wa} target="_blank" rel="noopener noreferrer" className="btn-primary" aria-label="Agenda tu hora por WhatsApp">
          <WhatsAppIcon className="w-5 h-5 mr-2" /> Agenda por WhatsApp
        </a>
      )}
      {tg && (
        <a href={tg} target="_blank" rel="noopener noreferrer" className="btn-secondary" aria-label="Escríbenos por Telegram">
          <TelegramIcon className="w-5 h-5 mr-2" /> Telegram
        </a>
      )}
    </div>
  )
}
