import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { AppRoutes, Providers } from './App'
import { session } from './api/client'
import { baseRoutes, booking, company, manager, platform, slots } from './test/fixtures'
import { error, mockApi } from './test/mockApi'

function renderApp(path = '/') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <Providers client={client}>
      <MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><AppRoutes /></MemoryRouter>
    </Providers>,
  )
}

beforeEach(() => { localStorage.clear() })
afterEach(() => { cleanup(); vi.restoreAllMocks() })

describe('authentication', () => {
  it('logs in and lands on the dashboard', async () => {
    const api = mockApi({ ...baseRoutes(), 'POST /auth/login': { access_token: 'jwt-1', user: baseRoutes()['GET /auth/me'] } })
    renderApp()
    await userEvent.type(screen.getByLabelText('Email'), 'admin@bella.example')
    await userEvent.type(screen.getByLabelText('Contraseña'), 'secret-password')
    await userEvent.click(screen.getByRole('button', { name: 'Ingresar' }))
    expect(await screen.findByText('Bella Estética')).toBeInTheDocument()
    expect(session.token).toBe('jwt-1')
    expect(api.find('POST', '/auth/login')[0].body).toEqual({ email: 'admin@bella.example', password: 'secret-password' })
    expect(api.find('GET', '/admin/company')[0].headers.Authorization).toBe('Bearer jwt-1')
    expect(screen.getByRole('link', { name: /Configuración/ })).toBeInTheDocument()
    expect(await screen.findByText('Próximas reservas')).toBeInTheDocument()
  })

  it('shows the server error on bad credentials', async () => {
    mockApi({ 'POST /auth/login': () => error(401, { detail: 'Credenciales inválidas' }) })
    renderApp()
    await userEvent.type(screen.getByLabelText('Email'), 'x@y.cl')
    await userEvent.type(screen.getByLabelText('Contraseña'), 'nope')
    await userEvent.click(screen.getByRole('button', { name: 'Ingresar' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Credenciales inválidas')
  })

  it('branch managers do not see company settings', async () => {
    session.token = 't'
    mockApi(baseRoutes(manager))
    renderApp('/services')
    expect(await screen.findByRole('heading', { name: 'Servicios' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Configuración/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /Nuevo servicio/ })).toBeNull()
  })

  it('platform admins pick a company and requests are scoped with X-Company-Id', async () => {
    session.token = 't'
    const api = mockApi({ ...baseRoutes(platform), 'GET /platform/companies': [company] })
    renderApp()
    await userEvent.click(await screen.findByRole('button', { name: 'Administrar' }))
    expect(await screen.findByRole('link', { name: /Inicio/ })).toBeInTheDocument()
    await waitFor(() => expect(api.find('GET', '/admin/stats').length).toBeGreaterThan(0))
    expect(api.find('GET', '/admin/stats')[0].headers['X-Company-Id']).toBe('c1')
  })
})

describe('catalog', () => {
  it('creates a service', async () => {
    session.token = 't'
    const api = mockApi({ ...baseRoutes(), 'POST /admin/services': { id: 's2' } })
    renderApp('/services')
    await userEvent.click(await screen.findByRole('button', { name: '+ Nuevo servicio' }))
    const dialog = screen.getByRole('dialog', { name: 'Nuevo servicio' })
    await userEvent.type(within(dialog).getByLabelText('Nombre'), 'Uñas Gel')
    await userEvent.type(within(dialog).getByLabelText('Categoría'), 'Uñas')
    await userEvent.clear(within(dialog).getByLabelText('Precio (CLP)'))
    await userEvent.type(within(dialog).getByLabelText('Precio (CLP)'), '25000')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar' }))
    await waitFor(() => expect(api.find('POST', '/admin/services')).toHaveLength(1))
    expect(api.find('POST', '/admin/services')[0].body).toMatchObject({ name: 'Uñas Gel', category: 'Uñas', price: 25000, duration_minutes: 60 })
  })
})

describe('agenda', () => {
  it('creates a booking from real availability for a new client', async () => {
    session.token = 't'
    const api = mockApi({ ...baseRoutes(), 'GET /admin/availability': slots, 'GET /admin/clients': [], 'POST /admin/bookings': booking })
    renderApp('/agenda')
    expect(await screen.findByText('María Pérez')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '+ Nueva reserva' }))
    const dialog = screen.getByRole('dialog', { name: 'Nueva reserva' })
    await within(dialog).findByRole('option', { name: /Masaje Relajante/ }) // services load when the dialog opens
    await userEvent.selectOptions(within(dialog).getByLabelText('Servicio'), 's1')
    const group = await within(dialog).findByRole('group', { name: 'Horarios disponibles' })
    await userEvent.click(within(group).getByRole('button', { name: /10:15/ }))
    await userEvent.type(within(dialog).getByLabelText('Nombre'), 'Ana Nueva')
    await userEvent.type(within(dialog).getByLabelText('Email (confirmación)'), 'ana@x.cl')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Crear reserva' }))
    await waitFor(() => expect(api.find('POST', '/admin/bookings')).toHaveLength(1))
    expect(api.find('POST', '/admin/bookings')[0].body).toMatchObject({
      service_id: 's1', starts_at: '2026-12-07T10:15:00-03:00', professional_id: 'p1', branch_id: 'b1',
      client_full_name: 'Ana Nueva', client_email: 'ana@x.cl',
    })
    expect(api.find('GET', '/admin/bookings')[0].query.day).toMatch(/^\d{4}-\d{2}-\d{2}$/)
  })

  it('cancels a booking waiving the fee', async () => {
    session.token = 't'
    const api = mockApi({ ...baseRoutes(), 'POST /admin/bookings/:id/cancel': { ...booking, status: 'cancelled' } })
    renderApp('/agenda')
    await userEvent.click(await screen.findByText('María Pérez'))
    const dialog = screen.getByRole('dialog', { name: 'Reserva ABCD2345' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancelar' }))
    await userEvent.type(within(dialog).getByLabelText('Motivo'), 'Enfermedad')
    await userEvent.click(within(dialog).getByLabelText(/No aplicar cargo/))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancelar reserva' }))
    await waitFor(() => expect(api.find('POST', '/admin/bookings/bk1/cancel')).toHaveLength(1))
    expect(api.find('POST', '/admin/bookings/bk1/cancel')[0].body).toEqual({ reason: 'Enfermedad', waive_fee: true })
  })
})

describe('settings', () => {
  it('saves WhatsApp credentials and the reminder template (secrets only when typed)', async () => {
    session.token = 't'
    const api = mockApi({ ...baseRoutes(), 'PUT /admin/channels/whatsapp': {} })
    renderApp('/settings/channels')
    await userEvent.type(await screen.findByLabelText('Phone number ID (Meta)'), 'PN-1')
    await userEvent.type(screen.getByLabelText('Access token'), 'EAAG-token')
    await userEvent.click(screen.getByRole('switch', { name: 'Enviar recordatorios por WhatsApp' }))
    const save = screen.getAllByRole('button', { name: 'Guardar' })[0]
    await userEvent.click(save)
    await waitFor(() => expect(api.find('PUT', '/admin/channels/whatsapp')).toHaveLength(1))
    const body = api.find('PUT', '/admin/channels/whatsapp')[0].body as { external_id: string; credentials: unknown; settings: { reminder_template: unknown } }
    expect(body.external_id).toBe('PN-1')
    expect(body.credentials).toEqual({ access_token: 'EAAG-token' })
    expect(body.settings.reminder_template).toMatchObject({ enabled: true, name: 'recordatorio_cita', hours_before: 24,
      buttons: ['confirm', 'reschedule', 'cancel'] })
  })

  it('starts the Google OAuth flow and shows the connected notice on return', async () => {
    session.token = 't'
    const assign = vi.fn()
    vi.spyOn(window, 'location', 'get').mockReturnValue({ ...window.location, assign } as Location)
    mockApi({ ...baseRoutes(), 'GET /admin/calendar/oauth/start': { authorization_url: 'https://accounts.google.com/o/oauth2/v2/auth?x=1' } })
    renderApp('/settings/calendar?calendar=connected')
    expect(await screen.findByText(/Google Calendar conectado/)).toBeInTheDocument()
    await userEvent.click(await screen.findByRole('button', { name: 'Conectar con Google' }))
    await waitFor(() => expect(assign).toHaveBeenCalledWith('https://accounts.google.com/o/oauth2/v2/auth?x=1'))
  })
})

describe('knowledge base', () => {
  it('uploads a document and accepts a conflict', async () => {
    session.token = 't'
    const doc = { id: 'd1', title: 'Guía', filename: 'guia.pdf', content_type: 'application/pdf', size_bytes: 2048, branch_id: null,
      status: 'ready', error: null, chunk_count: 2, conflict_count: 1, embedding_model: 'local', created_at: '2026-11-28T10:00:00Z',
      processed_at: null, extraction_info: { pages: 2, ocr_pages: [2], ocr_engine: 'tesseract', ocr_confidence: 91.5, warnings: [] } }
    const api = mockApi({
      ...baseRoutes(),
      'GET /admin/knowledge/documents': [doc],
      'POST /admin/knowledge/documents': { ...doc, status: 'pending' },
      'GET /admin/knowledge/documents/:id': { ...doc, chunks: [{ id: 'k1', position: 0, content: 'Masaje Relajante | Precio: $32.000', metadata: { page: 2, ocr: true }, has_conflict: true }],
        conflicts: [{ id: 'x1', document_id: 'd1', service_id: 's1', kind: 'price_mismatch', document_value: '$32.000', catalog_value: '$35.000',
          excerpt: 'Masaje Relajante | Precio: $32.000', status: 'open', updated_at: '' }] },
      'POST /admin/knowledge/conflicts/:id/ignore': {},
    })
    renderApp('/knowledge')
    const file = new File(['%PDF-1.4'], 'lista.pdf', { type: 'application/pdf' })
    await userEvent.upload(await screen.findByLabelText('Archivo'), file)
    await userEvent.click(screen.getByRole('button', { name: 'Subir' }))
    await waitFor(() => expect(api.find('POST', '/admin/knowledge/documents')).toHaveLength(1))
    const form = api.find('POST', '/admin/knowledge/documents')[0].body as FormData
    expect((form.get('file') as File).name).toBe('lista.pdf')

    await userEvent.click(screen.getByRole('button', { name: 'Ver' }))
    const dialog = await screen.findByRole('dialog', { name: 'Guía' })
    expect(within(dialog).getByText(/OCR \(tesseract\) en págs. 2/)).toBeInTheDocument()
    expect(within(dialog).getByText('$35.000')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Aceptar documento' }))
    await waitFor(() => expect(api.find('POST', '/admin/knowledge/conflicts/x1/ignore')).toHaveLength(1))
  })
})

describe('handoffs', () => {
  it('replies to a client and closes the conversation', async () => {
    session.token = 't'
    const h = { id: 'h1', client_id: 'cl1', channel: 'whatsapp', external_user_id: '56911112222', summary: 'Reclamo por tinte',
      transcript: [{ role: 'user', text: 'Quedó muy oscuro' }], status: 'open', created_at: '2026-11-28T10:00:00Z', closed_at: null }
    const api = mockApi({ ...baseRoutes(), 'GET /admin/handoffs': [h], 'POST /admin/handoffs/:id/reply': h, 'POST /admin/handoffs/:id/close': h })
    renderApp('/handoffs')
    expect(await screen.findByText('Quedó muy oscuro')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Responder por el mismo canal'), 'Hola, te llamo en 5 minutos')
    await userEvent.click(screen.getByRole('button', { name: 'Enviar' }))
    await waitFor(() => expect(api.find('POST', '/admin/handoffs/h1/reply')).toHaveLength(1))
    expect(api.find('POST', '/admin/handoffs/h1/reply')[0].body).toEqual({ text: 'Hola, te llamo en 5 minutos' })
    await userEvent.click(screen.getByRole('button', { name: 'Cerrar y reactivar asistente' }))
    await waitFor(() => expect(api.find('POST', '/admin/handoffs/h1/close')).toHaveLength(1))
  })
})

describe('WhatsAppText', () => {
  it('renders *bold* without injecting HTML', async () => {
    const { WhatsAppText } = await import('./ui/WhatsAppText')
    const { container } = render(<WhatsAppText text={'Soy la asistente de *Bella* <img src=x onerror=alert(1)>'} />)
    expect(container.querySelector('strong')?.textContent).toBe('Bella')
    expect(container.querySelector('img')).toBeNull()
  })
})
