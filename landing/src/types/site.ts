// Shape of GET /public/sites/{slug} (core-service). The database is the only source of truth.
export interface Branding {
  primary_color?: string
  secondary_color?: string
  logo_url?: string | null
  hero_image_url?: string | null
  gallery?: string[]
}

export interface Company {
  slug: string
  name: string
  tagline: string | null
  description: string | null
  contact_email: string | null
  contact_phone: string | null
  website: string | null
  instagram_url: string | null
  currency: string
  branding: Branding
}

export interface BranchHours { weekday: number; start: string; end: string }

export interface Branch {
  id: string
  name: string
  address: string | null
  city: string | null
  phone: string | null
  maps_url: string | null
  directions: string | null
  hours_text: string
  hours: BranchHours[]
}

export interface ServiceItem {
  id: string
  name: string
  description: string | null
  duration_minutes: number
  price: number
  price_max: number
  price_label: string
  bookable: boolean
}

export interface ServiceCategory { category: string; items: ServiceItem[] }
export interface Faq { question: string; answer: string }
export interface ChannelLink { enabled: boolean; url: string | null }

export interface Site {
  company: Company
  policies: { cancel_min_hours: number; late_cancel_fee_pct: number }
  branches: Branch[]
  services: ServiceCategory[]
  faqs: Faq[]
  contact_channels: { whatsapp: ChannelLink; telegram: ChannelLink }
}
