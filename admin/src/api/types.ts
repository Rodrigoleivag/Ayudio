// Shapes returned by core-service (see core-service/app/api/*.py)
export type Role = 'platform_admin' | 'company_admin' | 'branch_manager'

export interface User {
  id: string; email: string; full_name: string; role: Role
  company_id: string | null; branch_id: string | null; active: boolean
}

export interface Branding {
  primary_color?: string; secondary_color?: string; logo_url?: string | null; hero_image_url?: string | null; gallery?: string[]
}

export interface Company {
  id: string; slug: string; name: string; legal_name: string | null; tagline: string | null; description: string | null
  timezone: string; currency: string; locale: string; contact_email: string | null; contact_phone: string | null
  website: string | null; instagram_url: string | null; branding: Branding; bot_persona: string | null
  cancel_min_hours: number; late_cancel_fee_pct: number; min_booking_notice_minutes: number; booking_horizon_days: number
  slot_grid_minutes: number; max_active_bookings_per_client: number; voice_replies_enabled: boolean
  require_client_email: boolean; admin_notification_email: string | null; active: boolean; has_calendar_credentials: boolean
}

export interface TimeRange { weekday: number; start: string; end: string }

export interface Branch {
  id: string; name: string; slug: string; address: string | null; city: string | null; phone: string | null
  email: string | null; maps_url: string | null; directions: string | null; timezone: string | null; active: boolean
  hours: TimeRange[]
}

export interface Service {
  id: string; name: string; category: string; description: string | null; duration_minutes: number
  buffer_minutes: number; price: number; active: boolean
}

export interface Professional {
  id: string; branch_id: string; full_name: string; email: string | null; phone: string | null; role_title: string | null
  specialties: string | null; bio: string | null; google_calendar_id: string | null; active: boolean
  calendar_synced_at: string | null; calendar_sync_error: string | null
  services: { service_id: string; price_override: number | null }[]
  schedule: TimeRange[]
}

export interface ScheduleException {
  id: string; branch_id: string; professional_id: string | null; kind: 'block' | 'extra'
  starts_at: string; ends_at: string; reason: string | null; source: 'admin' | 'google'
}

export interface Faq { id: string; question: string; answer: string; position: number; active: boolean }

export interface Client {
  id: string; full_name: string | null; email: string | null; phone: string | null; whatsapp_id: string | null
  telegram_user_id: number | null; notes: string | null; created_at: string
}

export interface Booking {
  id: string; code: string; status: 'confirmed' | 'cancelled' | 'completed' | 'no_show'; channel: string
  starts_at: string; ends_at: string; label: string; local_date: string; local_time: string
  service: { id: string; name: string; duration_minutes: number }
  professional: { id: string; name: string }
  branch: { id: string; name: string; address: string | null }
  client: { id: string; full_name: string | null; email: string | null; phone: string | null }
  price: number; currency: string; price_label: string; late_cancellation: boolean; cancellation_fee: number
  cancelled_at: string | null; cancel_reason: string | null; notes: string | null; calendar_synced: boolean
  reminder_sent_at: string | null; client_confirmed_at: string | null; created_at: string
}

export interface Slot {
  starts_at: string; ends_at: string; local_date: string; local_time: string; label: string
  professional_id: string; professional_name: string; branch_id: string; branch_name: string
}

export interface ReminderTemplate {
  enabled: boolean; name: string; language: string; hours_before: number
  params: string[]; buttons: ('confirm' | 'reschedule' | 'cancel')[]
}

export interface ChannelConfig {
  channel: 'whatsapp' | 'telegram'; enabled: boolean; ready: boolean; external_id: string | null
  public_handle: string | null; has_credentials: boolean; credential_keys: string[]
  settings: { reminder_template?: ReminderTemplate }
}

export interface Handoff {
  id: string; client_id: string | null; channel: string; external_user_id: string; summary: string
  transcript: { role: string; text: string; at?: string; by?: string }[]; status: 'open' | 'closed'
  created_at: string; closed_at: string | null
}

export interface KnowledgeDocument {
  id: string; title: string; filename: string; content_type: string; size_bytes: number; branch_id: string | null
  status: 'pending' | 'processing' | 'ready' | 'failed'; error: string | null; chunk_count: number
  conflict_count: number; embedding_model: string | null; created_at: string; processed_at: string | null
  extraction_info: { pages?: number; ocr_pages?: number[]; ocr_engine?: string | null; ocr_confidence?: number | null; warnings?: string[] }
}

export interface Chunk { id: string; position: number; content: string; metadata: Record<string, unknown>; has_conflict: boolean }

export interface Conflict {
  id: string; document_id: string; service_id: string | null; kind: 'price_mismatch' | 'duration_mismatch'
  document_value: string; catalog_value: string; excerpt: string; status: 'open' | 'ignored' | 'resolved'; updated_at: string
}

export interface SearchResult {
  chunk_id: string; content: string; source: 'catalog' | 'document'; title: string; has_conflict: boolean
  score: number; similarity: number; metadata: Record<string, unknown>
}

export interface Stats {
  days: number; by_status: Record<string, number>; by_channel: Record<string, number>; revenue: number
  cancellation_fees: number; upcoming_confirmed: number; open_handoffs: number; currency: string
}

export interface CalendarStatus {
  sync_enabled: boolean; oauth_available: boolean; connected: boolean; credential_type: string | null
  account_email: string | null; connected_at: string | null
  professionals: { id: string; full_name: string; google_calendar_id: string | null; synced_at: string | null; sync_error: string | null }[]
}

export interface GoogleCalendarItem { id: string; summary: string; primary: boolean; access_role: string }
