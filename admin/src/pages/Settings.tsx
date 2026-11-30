import { useEffect, useRef, useState } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { del, get, patch, post, put } from '../api/client'
import { useAction, useBranches } from '../api/hooks'
import type { CalendarStatus, ChannelConfig, Company, Faq, ReminderTemplate, User } from '../api/types'
import { useAuth } from '../lib/auth'
import { ROLE_LABEL, dateTime } from '../lib/format'
import { Badge, Button, Card, ErrorBox, Input, Modal, PageHeader, Select, Spinner, Tabs, Textarea, Toggle } from '../ui'
import { th, td } from '../ui/table'

type Tab = 'company' | 'policies' | 'channels' | 'calendar' | 'users' | 'faqs'
const TABS: { id: Tab; label: string }[] = [
  { id: 'company', label: 'Empresa' }, { id: 'policies', label: 'Políticas y asistente' }, { id: 'channels', label: 'Canales' },
  { id: 'calendar', label: 'Google Calendar' }, { id: 'users', label: 'Usuarios' }, { id: 'faqs', label: 'Preguntas frecuentes' },
]

export default function Settings() {
  const { tab = 'company' } = useParams()
  const navigate = useNavigate()
  return (
    <>
      <PageHeader title="Configuración" />
      <Tabs<Tab> tabs={TABS} value={tab as Tab} onChange={(t) => navigate(`/settings/${t}`)} />
      {tab === 'company' && <CompanyTab />}
      {tab === 'policies' && <PoliciesTab />}
      {tab === 'channels' && <ChannelsTab />}
      {tab === 'calendar' && <CalendarTab />}
      {tab === 'users' && <UsersTab />}
      {tab === 'faqs' && <FaqsTab />}
    </>
  )
}

function useCompanySave(success = 'Cambios guardados') {
  const { refreshCompany } = useAuth()
  return useAction((body: Partial<Company>) => patch<Company>('/admin/company', body),
    { success, invalidate: [['company']], onSuccess: () => { void refreshCompany() } })
}

function CompanyTab() {
  const { company } = useAuth()
  const save = useCompanySave()
  const [f, setF] = useState(() => ({
    name: company?.name ?? '', tagline: company?.tagline ?? '', description: company?.description ?? '',
    contact_email: company?.contact_email ?? '', contact_phone: company?.contact_phone ?? '', website: company?.website ?? '',
    instagram_url: company?.instagram_url ?? '', timezone: company?.timezone ?? 'America/Santiago',
    primary_color: company?.branding.primary_color ?? '#db2777', secondary_color: company?.branding.secondary_color ?? '#7c3aed',
    logo_url: company?.branding.logo_url ?? '', hero_image_url: company?.branding.hero_image_url ?? '',
    gallery: (company?.branding.gallery ?? []).join('\n'),
  }))
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setF({ ...f, [k]: e.target.value })
  const submit = () => save.mutate({
    name: f.name, tagline: f.tagline || null, description: f.description || null, contact_email: f.contact_email || null,
    contact_phone: f.contact_phone || null, website: f.website || null, instagram_url: f.instagram_url || null, timezone: f.timezone,
    branding: { primary_color: f.primary_color, secondary_color: f.secondary_color, logo_url: f.logo_url || null,
      hero_image_url: f.hero_image_url || null, gallery: f.gallery.split('\n').map((s) => s.trim()).filter(Boolean) },
  })
  return (
    <form className="grid gap-6 lg:grid-cols-2" onSubmit={(e) => { e.preventDefault(); submit() }}>
      <Card title="Datos de la empresa">
        <div className="space-y-3">
          <Input label="Nombre" required value={f.name} onChange={set('name')} />
          <Input label="Frase" value={f.tagline} onChange={set('tagline')} />
          <Textarea label="Descripción" value={f.description} onChange={set('description')} />
          <div className="grid grid-cols-2 gap-3">
            <Input label="Email de contacto" type="email" value={f.contact_email} onChange={set('contact_email')} />
            <Input label="Teléfono" value={f.contact_phone} onChange={set('contact_phone')} />
            <Input label="Sitio web" value={f.website} onChange={set('website')} />
            <Input label="Instagram" value={f.instagram_url} onChange={set('instagram_url')} />
          </div>
          <Input label="Zona horaria" value={f.timezone} onChange={set('timezone')} hint="ej. America/Santiago" />
        </div>
      </Card>
      <Card title="Marca (sitio web y emails)">
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-3">
            <Input label="Color principal" type="color" value={f.primary_color} onChange={set('primary_color')} />
            <Input label="Color secundario" type="color" value={f.secondary_color} onChange={set('secondary_color')} />
          </div>
          <Input label="URL del logo" value={f.logo_url} onChange={set('logo_url')} />
          <Input label="URL imagen principal" value={f.hero_image_url} onChange={set('hero_image_url')} />
          <Textarea label="Galería (una URL por línea)" value={f.gallery} onChange={set('gallery')} />
          <div className="rounded-lg p-4 text-white" style={{ background: f.primary_color }}>Vista previa: <strong>{f.name}</strong></div>
        </div>
      </Card>
      <div className="lg:col-span-2 flex justify-end"><Button type="submit" disabled={save.isPending}>Guardar</Button></div>
    </form>
  )
}

function PoliciesTab() {
  const { company } = useAuth()
  const save = useCompanySave()
  const c = company!
  const [f, setF] = useState({
    cancel_min_hours: c.cancel_min_hours, late_cancel_fee_pct: c.late_cancel_fee_pct, min_booking_notice_minutes: c.min_booking_notice_minutes,
    booking_horizon_days: c.booking_horizon_days, slot_grid_minutes: c.slot_grid_minutes, max_active_bookings_per_client: c.max_active_bookings_per_client,
    require_client_email: c.require_client_email, voice_replies_enabled: c.voice_replies_enabled,
    admin_notification_email: c.admin_notification_email ?? '', bot_persona: c.bot_persona ?? '',
  })
  const num = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: Number(e.target.value) })
  return (
    <form className="grid gap-6 lg:grid-cols-2" onSubmit={(e) => { e.preventDefault(); save.mutate({ ...f, admin_notification_email: f.admin_notification_email || null, bot_persona: f.bot_persona || null }) }}>
      <Card title="Reservas y cancelaciones">
        <div className="grid grid-cols-2 gap-3">
          <Input label="Cancelar sin costo hasta (horas antes)" type="number" min={0} value={f.cancel_min_hours} onChange={num('cancel_min_hours')} />
          <Input label="Cargo por cancelación tardía (%)" type="number" min={0} max={100} value={f.late_cancel_fee_pct} onChange={num('late_cancel_fee_pct')} />
          <Input label="Anticipación mínima (minutos)" type="number" min={0} value={f.min_booking_notice_minutes} onChange={num('min_booking_notice_minutes')} />
          <Input label="Reservar hasta (días)" type="number" min={1} value={f.booking_horizon_days} onChange={num('booking_horizon_days')} />
          <Select label="Intervalo de horarios" value={String(f.slot_grid_minutes)} onChange={num('slot_grid_minutes')}
            options={[5, 10, 15, 20, 30, 60].map((m) => ({ value: String(m), label: `${m} minutos` }))} />
          <Input label="Máx. reservas activas por cliente" type="number" min={1} value={f.max_active_bookings_per_client} onChange={num('max_active_bookings_per_client')} />
        </div>
        <div className="mt-4 space-y-3">
          <Toggle label="Pedir email para reservar" hint="Necesario para enviar la confirmación con el evento de calendario." checked={f.require_client_email}
            onChange={(v) => setF({ ...f, require_client_email: v })} />
          <Input label="Email de avisos al equipo" type="email" value={f.admin_notification_email}
            onChange={(e) => setF({ ...f, admin_notification_email: e.target.value })} hint="Nuevas reservas, cancelaciones y derivaciones." />
        </div>
      </Card>
      <Card title="Asistente virtual">
        <div className="space-y-3">
          <Toggle label="Responder con audio a las notas de voz" checked={f.voice_replies_enabled} onChange={(v) => setF({ ...f, voice_replies_enabled: v })} />
          <Textarea label="Estilo de la asistente" value={f.bot_persona} onChange={(e) => setF({ ...f, bot_persona: e.target.value })}
            hint="ej. Trato de usted, tono elegante. Menciona que tenemos estacionamiento gratuito." />
        </div>
      </Card>
      <div className="lg:col-span-2 flex justify-end"><Button type="submit" disabled={save.isPending}>Guardar</Button></div>
    </form>
  )
}

const DEFAULT_TEMPLATE: ReminderTemplate = { enabled: false, name: 'recordatorio_cita', language: 'es', hours_before: 24,
  params: ['client_name', 'service', 'datetime', 'branch', 'code'], buttons: ['confirm', 'reschedule', 'cancel'] }
const PARAM_LABEL: Record<string, string> = { client_name: 'nombre', service: 'servicio', datetime: 'fecha y hora', branch: 'sucursal', professional: 'profesional', code: 'código' }

function ChannelsTab() {
  const channels = useQuery({ queryKey: ['channels'], queryFn: () => get<ChannelConfig[]>('/admin/channels') })
  if (channels.isLoading) return <Spinner />
  const wa = channels.data?.find((c) => c.channel === 'whatsapp')
  const tg = channels.data?.find((c) => c.channel === 'telegram')
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      {wa && <WhatsAppCard cfg={wa} />}
      {tg && <TelegramCard cfg={tg} />}
    </div>
  )
}

function ChannelStatus({ cfg }: { cfg: ChannelConfig }) {
  return cfg.ready ? <Badge color="green">Activo</Badge> : cfg.enabled ? <Badge color="yellow">Habilitado · falta configurar</Badge> : <Badge>Desactivado</Badge>
}

function WhatsAppCard({ cfg }: { cfg: ChannelConfig }) {
  const [f, setF] = useState({ enabled: cfg.enabled, external_id: cfg.external_id ?? '', public_handle: cfg.public_handle ?? '', access_token: '', app_secret: '' })
  const [tpl, setTpl] = useState<ReminderTemplate>({ ...DEFAULT_TEMPLATE, ...cfg.settings.reminder_template })
  const [testTo, setTestTo] = useState('')
  const save = useAction(() => put('/admin/channels/whatsapp', {
    enabled: f.enabled, external_id: f.external_id || null, public_handle: f.public_handle || null,
    ...(f.access_token || f.app_secret ? { credentials: { ...(f.access_token && { access_token: f.access_token }), ...(f.app_secret && { app_secret: f.app_secret }) } } : {}),
    settings: { reminder_template: tpl },
  }), { success: 'WhatsApp guardado', invalidate: [['channels']], onSuccess: () => setF((x) => ({ ...x, access_token: '', app_secret: '' })) })
  const test = useAction(() => post('/admin/channels/whatsapp/test-reminder', { to: testTo }), { success: 'Recordatorio de prueba enviado' })
  return (
    <Card title={<>WhatsApp <ChannelStatus cfg={cfg} /></>}>
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
        <Toggle label="Habilitado" checked={f.enabled} onChange={(v) => setF({ ...f, enabled: v })} />
        <Input label="Phone number ID (Meta)" value={f.external_id} onChange={(e) => setF({ ...f, external_id: e.target.value })} />
        <Input label="Número público" value={f.public_handle} onChange={(e) => setF({ ...f, public_handle: e.target.value })} hint="Se muestra en el sitio como botón de WhatsApp, ej. +56912345678" />
        <Input label="Access token" type="password" autoComplete="off" value={f.access_token} onChange={(e) => setF({ ...f, access_token: e.target.value })}
          placeholder={cfg.credential_keys.includes('access_token') ? '•••••• guardado (escribe para reemplazar)' : ''} />
        <Input label="App secret (solo si usan su propia app de Meta)" type="password" autoComplete="off" value={f.app_secret}
          onChange={(e) => setF({ ...f, app_secret: e.target.value })} placeholder={cfg.credential_keys.includes('app_secret') ? '•••••• guardado' : ''} />

        <fieldset className="space-y-3 rounded-lg bg-gray-50 p-4">
          <legend className="text-sm font-semibold">Recordatorios por WhatsApp</legend>
          <p className="text-xs text-gray-600">
            Meta exige una <strong>plantilla aprobada</strong> para escribir fuera de la ventana de 24 h. Crea en Meta una plantilla con
            {' '}{tpl.params.length} variables en este orden ({tpl.params.map((p, i) => `{{${i + 1}}} ${PARAM_LABEL[p]}`).join(', ')}) y
            {' '}{tpl.buttons.length} botones de respuesta rápida: “Confirmo asistencia”, “Cambiar hora”, “Cancelar”.
          </p>
          <Toggle label="Enviar recordatorios por WhatsApp" checked={tpl.enabled} onChange={(v) => setTpl({ ...tpl, enabled: v })} />
          <div className="grid grid-cols-3 gap-3">
            <Input label="Nombre de la plantilla" value={tpl.name} onChange={(e) => setTpl({ ...tpl, name: e.target.value })} />
            <Input label="Idioma" value={tpl.language} onChange={(e) => setTpl({ ...tpl, language: e.target.value })} />
            <Input label="Horas antes" type="number" min={2} max={72} value={tpl.hours_before} onChange={(e) => setTpl({ ...tpl, hours_before: Number(e.target.value) })} />
          </div>
          <div className="flex items-end gap-2">
            <div className="flex-1"><Input label="Enviar prueba a (WhatsApp)" value={testTo} onChange={(e) => setTestTo(e.target.value)} placeholder="+56912345678" /></div>
            <Button variant="secondary" disabled={!testTo || test.isPending || !cfg.ready} onClick={() => test.mutate(undefined)}>Enviar prueba</Button>
          </div>
        </fieldset>
        <div className="flex justify-end"><Button type="submit" disabled={save.isPending}>Guardar</Button></div>
      </form>
    </Card>
  )
}

function TelegramCard({ cfg }: { cfg: ChannelConfig }) {
  const [f, setF] = useState({ enabled: cfg.enabled, external_id: cfg.external_id ?? '', bot_token: '' })
  const save = useAction(() => put('/admin/channels/telegram', {
    enabled: f.enabled, external_id: f.external_id || null, public_handle: f.external_id ? `@${f.external_id.replace(/^@/, '')}` : null,
    ...(f.bot_token ? { credentials: { bot_token: f.bot_token } } : {}),
  }), { success: 'Telegram guardado', invalidate: [['channels']], onSuccess: () => setF((x) => ({ ...x, bot_token: '' })) })
  const register = useAction(() => post<{ url: string }>('/admin/channels/telegram/register-webhook'), { success: 'Webhook de Telegram registrado' })
  return (
    <Card title={<>Telegram <ChannelStatus cfg={cfg} /></>}>
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
        <Toggle label="Habilitado" checked={f.enabled} onChange={(v) => setF({ ...f, enabled: v })} />
        <Input label="Usuario del bot" value={f.external_id} onChange={(e) => setF({ ...f, external_id: e.target.value })} placeholder="MiSalonBot" />
        <Input label="Token de BotFather" type="password" autoComplete="off" value={f.bot_token} onChange={(e) => setF({ ...f, bot_token: e.target.value })}
          placeholder={cfg.has_credentials ? '•••••• guardado (escribe para reemplazar)' : ''} />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" disabled={!cfg.has_credentials || register.isPending} onClick={() => register.mutate(undefined)}>Registrar webhook</Button>
          <Button type="submit" disabled={save.isPending}>Guardar</Button>
        </div>
      </form>
    </Card>
  )
}

const CAL_ERRORS: Record<string, string> = {
  access_denied: 'Se canceló la autorización en Google.', no_refresh_token: 'Google no entregó acceso permanente; vuelve a intentarlo.',
  invalid_state: 'El enlace expiró; vuelve a intentarlo.', token_exchange: 'Google rechazó la autorización.', forbidden: 'Tu usuario no puede conectar esta empresa.',
}

function CalendarTab() {
  const { company, refreshCompany } = useAuth()
  const [params, setParams] = useSearchParams()
  const status = useQuery({ queryKey: ['calendar'], queryFn: () => get<CalendarStatus>('/admin/calendar/status') })
  const connect = useAction(() => get<{ authorization_url: string }>('/admin/calendar/oauth/start'),
    { onSuccess: (r) => { window.location.assign(r.authorization_url) } })
  const sync = useAction(() => post('/admin/calendar/sync'), { success: 'Sincronización en cola', invalidate: [['calendar']] })
  const disconnect = useAction(() => del('/admin/calendar'), { success: 'Google Calendar desconectado', invalidate: [['calendar'], ['exceptions']],
    onSuccess: () => { void refreshCompany() } })
  const result = params.get('calendar')
  const handled = useRef(false)
  useEffect(() => {
    if (result === 'connected' && !handled.current) {
      handled.current = true // refresh once after returning from Google
      void refreshCompany()
    }
  }, [result, refreshCompany])
  const s = status.data
  return (
    <div className="space-y-4">
      {result === 'connected' && <p role="status" className="rounded-lg bg-green-50 p-3 text-sm text-green-800">✅ Google Calendar conectado. Importando la disponibilidad…
        <button type="button" className="ml-2 underline" onClick={() => setParams({})}>ocultar</button></p>}
      {result === 'error' && <ErrorBox error={CAL_ERRORS[params.get('reason') ?? ''] ?? 'No se pudo conectar Google Calendar.'} />}
      {status.isLoading || !s ? <Spinner /> : (
        <>
          <Card title="Conexión">
            {!s.sync_enabled && <p className="mb-3 rounded-lg bg-amber-50 p-3 text-sm text-amber-900">La sincronización con Google está desactivada en la plataforma (CALENDAR_BACKEND).</p>}
            {s.connected ? (
              <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
                <p>Conectado como <strong>{s.account_email ?? 'cuenta de servicio'}</strong>{s.connected_at ? ` desde ${dateTime(s.connected_at, company?.timezone)}` : ''}</p>
                <div className="flex gap-2">
                  <Button variant="secondary" onClick={() => sync.mutate(undefined)}>Sincronizar ahora</Button>
                  <Button variant="danger" onClick={() => window.confirm('¿Desconectar Google Calendar?') && disconnect.mutate(undefined)}>Desconectar</Button>
                </div>
              </div>
            ) : (
              <div className="space-y-3 text-sm text-gray-600">
                <p>Conecta la cuenta de Google del salón. Cada reserva se escribirá en el calendario de la profesional y los eventos que ellas agenden en Google bloquearán su disponibilidad.</p>
                <Button disabled={!s.oauth_available || connect.isPending} onClick={() => connect.mutate(undefined)}>Conectar con Google</Button>
                {!s.oauth_available && <p className="text-xs">La plataforma aún no tiene configurado el acceso OAuth de Google.</p>}
              </div>
            )}
          </Card>
          <Card title="Calendarios por profesional">
            <table className="w-full">
              <thead><tr><th className={th}>Profesional</th><th className={th}>Calendario</th><th className={th}>Última sincronización</th></tr></thead>
              <tbody className="divide-y">
                {s.professionals.map((p) => (
                  <tr key={p.id}>
                    <td className={td}>{p.full_name}</td>
                    <td className={td}>{p.google_calendar_id ?? <span className="text-gray-400">Sin asignar (Equipo → Editar)</span>}</td>
                    <td className={td}>{p.sync_error ? <Badge color="red" >{p.sync_error.slice(0, 60)}</Badge> : p.synced_at ? dateTime(p.synced_at, company?.timezone) : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        </>
      )}
    </div>
  )
}

function UsersTab() {
  const users = useQuery({ queryKey: ['users'], queryFn: () => get<User[]>('/admin/users') })
  const branches = useBranches()
  const [creating, setCreating] = useState(false)
  const toggle = useAction((u: User) => patch(`/admin/users/${u.id}`, { active: !u.active }), { success: 'Usuario actualizado', invalidate: [['users']] })
  return (
    <Card title="Usuarios del panel" actions={<Button size="sm" onClick={() => setCreating(true)}>+ Usuario</Button>}>
      {users.isLoading ? <Spinner /> : (
        <table className="w-full">
          <thead><tr><th className={th}>Nombre</th><th className={th}>Email</th><th className={th}>Rol</th><th className={th}>Estado</th><th className={th} /></tr></thead>
          <tbody className="divide-y">
            {users.data?.map((u) => (
              <tr key={u.id}>
                <td className={td}>{u.full_name}</td><td className={td}>{u.email}</td>
                <td className={td}>{ROLE_LABEL[u.role]}{u.branch_id ? ` · ${branches.data?.find((b) => b.id === u.branch_id)?.name ?? ''}` : ''}</td>
                <td className={td}>{u.active ? <Badge color="green">Activo</Badge> : <Badge>Inactivo</Badge>}</td>
                <td className={`${td} text-right`}><Button size="sm" variant="secondary" onClick={() => toggle.mutate(u)}>{u.active ? 'Desactivar' : 'Activar'}</Button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {creating && <NewUser onClose={() => setCreating(false)} />}
    </Card>
  )
}

function NewUser({ onClose }: { onClose: () => void }) {
  const branches = useBranches()
  const [f, setF] = useState({ full_name: '', email: '', password: '', role: 'branch_manager', branch_id: '' })
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value })
  const save = useAction(() => post('/admin/users', { ...f, branch_id: f.role === 'branch_manager' ? f.branch_id : null }),
    { success: 'Usuario creado', invalidate: [['users']], onSuccess: onClose })
  return (
    <Modal title="Nuevo usuario" open onClose={onClose}>
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
        <Input label="Nombre" required value={f.full_name} onChange={set('full_name')} />
        <Input label="Email" type="email" required value={f.email} onChange={set('email')} />
        <Input label="Contraseña inicial" type="password" required minLength={10} value={f.password} onChange={set('password')} />
        <Select label="Rol" value={f.role} onChange={set('role')} options={[{ value: 'company_admin', label: 'Administrador (todo)' },
          { value: 'branch_manager', label: 'Encargada de sucursal' }]} />
        {f.role === 'branch_manager' && <Select label="Sucursal" required value={f.branch_id} onChange={set('branch_id')} placeholder="Elige…"
          options={(branches.data ?? []).map((b) => ({ value: b.id, label: b.name }))} />}
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button type="submit">Crear</Button></div>
      </form>
    </Modal>
  )
}

function FaqsTab() {
  const faqs = useQuery({ queryKey: ['faqs'], queryFn: () => get<Faq[]>('/admin/faqs') })
  const [editing, setEditing] = useState<Partial<Faq> | null>(null)
  const remove = useAction((id: string) => del(`/admin/faqs/${id}`), { success: 'Pregunta eliminada', invalidate: [['faqs']] })
  return (
    <Card title="Preguntas frecuentes" actions={<Button size="sm" onClick={() => setEditing({ question: '', answer: '', position: (faqs.data?.length ?? 0) + 1, active: true })}>+ Pregunta</Button>}>
      <p className="mb-3 text-sm text-gray-500">Se muestran en el sitio web y la asistente las usa para responder.</p>
      {faqs.isLoading ? <Spinner /> : (
        <ul className="divide-y">
          {faqs.data?.map((q) => (
            <li key={q.id} className="flex items-start justify-between gap-3 py-3">
              <div><p className="font-medium">{q.question} {!q.active && <Badge>Oculta</Badge>}</p><p className="text-sm text-gray-600">{q.answer}</p></div>
              <div className="flex gap-1">
                <Button size="sm" variant="secondary" onClick={() => setEditing(q)}>Editar</Button>
                <Button size="sm" variant="ghost" onClick={() => window.confirm('¿Eliminar?') && remove.mutate(q.id)}>Eliminar</Button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {editing && <FaqForm faq={editing} onClose={() => setEditing(null)} />}
    </Card>
  )
}

function FaqForm({ faq, onClose }: { faq: Partial<Faq>; onClose: () => void }) {
  const [f, setF] = useState({ question: faq.question ?? '', answer: faq.answer ?? '', position: faq.position ?? 0, active: faq.active ?? true })
  const save = useAction(() => (faq.id ? patch(`/admin/faqs/${faq.id}`, f) : post('/admin/faqs', f)),
    { success: 'Pregunta guardada', invalidate: [['faqs']], onSuccess: onClose })
  return (
    <Modal title={faq.id ? 'Editar pregunta' : 'Nueva pregunta'} open onClose={onClose}>
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
        <Input label="Pregunta" required value={f.question} onChange={(e) => setF({ ...f, question: e.target.value })} />
        <Textarea label="Respuesta" required value={f.answer} onChange={(e) => setF({ ...f, answer: e.target.value })} />
        <Toggle label="Visible" checked={f.active} onChange={(v) => setF({ ...f, active: v })} />
        <div className="flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button type="submit">Guardar</Button></div>
      </form>
    </Modal>
  )
}
