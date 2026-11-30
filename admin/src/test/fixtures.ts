import type { Booking, Branch, ChannelConfig, Company, Professional, Service, Slot, User } from '../api/types'

export const company: Company = {
  id: 'c1', slug: 'bella', name: 'Bella Estética', legal_name: null, tagline: null, description: null, timezone: 'America/Santiago',
  currency: 'CLP', locale: 'es-CL', contact_email: null, contact_phone: null, website: null, instagram_url: null,
  branding: { primary_color: '#db2777' }, bot_persona: null, cancel_min_hours: 24, late_cancel_fee_pct: 50,
  min_booking_notice_minutes: 60, booking_horizon_days: 60, slot_grid_minutes: 15, max_active_bookings_per_client: 3,
  voice_replies_enabled: true, require_client_email: true, admin_notification_email: null, active: true, has_calendar_credentials: false,
}
export const owner: User = { id: 'u1', email: 'admin@bella.example', full_name: 'Dueña', role: 'company_admin', company_id: 'c1', branch_id: null, active: true }
export const manager: User = { ...owner, id: 'u2', role: 'branch_manager', branch_id: 'b1', full_name: 'Encargada' }
export const platform: User = { ...owner, id: 'u0', role: 'platform_admin', company_id: null, full_name: 'Root' }
export const branch: Branch = { id: 'b1', name: 'Providencia', slug: 'providencia', address: 'Av. Providencia 1234', city: 'Santiago',
  phone: null, email: null, maps_url: null, directions: null, timezone: null, active: true, hours: [{ weekday: 0, start: '09:00:00', end: '19:00:00' }] }
export const service: Service = { id: 's1', name: 'Masaje Relajante', category: 'Masajes', description: null, duration_minutes: 60,
  buffer_minutes: 10, price: 35000, active: true }
export const pro: Professional = { id: 'p1', branch_id: 'b1', full_name: 'Carla Muñoz', email: 'carla@x.cl', phone: null, role_title: 'Masoterapeuta',
  specialties: null, bio: null, google_calendar_id: null, active: true, calendar_synced_at: null, calendar_sync_error: null,
  services: [{ service_id: 's1', price_override: null }], schedule: [{ weekday: 0, start: '09:00:00', end: '18:00:00' }] }
export const slots: Slot[] = ['10:00', '10:15'].map((t) => ({
  starts_at: `2026-12-07T${t}:00-03:00`, ends_at: `2026-12-07T11:00:00-03:00`, local_date: '2026-12-07', local_time: t,
  label: `lunes 7 de diciembre, ${t}`, professional_id: 'p1', professional_name: 'Carla Muñoz', branch_id: 'b1', branch_name: 'Providencia',
}))
export const booking: Booking = {
  id: 'bk1', code: 'ABCD2345', status: 'confirmed', channel: 'whatsapp', starts_at: '2030-12-07T13:00:00+00:00', ends_at: '2030-12-07T14:00:00+00:00',
  label: 'lunes 7 de diciembre, 10:00', local_date: '2030-12-07', local_time: '10:00', service: { id: 's1', name: 'Masaje Relajante', duration_minutes: 60 },
  professional: { id: 'p1', name: 'Carla Muñoz' }, branch: { id: 'b1', name: 'Providencia', address: null },
  client: { id: 'cl1', full_name: 'María Pérez', email: 'maria@x.cl', phone: '+569' }, price: 35000, currency: 'CLP', price_label: '$35.000',
  late_cancellation: false, cancellation_fee: 0, cancelled_at: null, cancel_reason: null, notes: null, calendar_synced: false,
  reminder_sent_at: null, client_confirmed_at: null, created_at: '2030-12-01T10:00:00Z',
}
export const channels: ChannelConfig[] = [
  { channel: 'whatsapp', enabled: true, ready: false, external_id: null, public_handle: null, has_credentials: false, credential_keys: [], settings: {} },
  { channel: 'telegram', enabled: false, ready: false, external_id: null, public_handle: null, has_credentials: false, credential_keys: [], settings: {} },
]

/** Routes every screen needs (override per test). */
export function baseRoutes(user: User = owner) {
  return {
    'GET /auth/me': user,
    'GET /admin/company': company,
    'GET /admin/stats': { days: 30, by_status: { confirmed: 3 }, by_channel: {}, revenue: 105000, cancellation_fees: 0, upcoming_confirmed: 3, open_handoffs: 0, currency: 'CLP' },
    'GET /admin/bookings': { items: [booking], total: 1 },
    'GET /admin/channels': channels,
    'GET /admin/calendar/status': { sync_enabled: true, oauth_available: true, connected: false, credential_type: null, account_email: null, connected_at: null, professionals: [] },
    'GET /admin/knowledge/status': { embedding_provider: 'hash', embedding_model: 'local', catalog_chunks: 10, document_chunks: 0, open_conflicts: 0 },
    'GET /admin/knowledge/conflicts': [],
    'GET /admin/handoffs': [],
    'GET /admin/branches': [branch],
    'GET /admin/services': [service],
    'GET /admin/professionals': [pro],
  }
}
