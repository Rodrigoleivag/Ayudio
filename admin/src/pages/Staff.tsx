import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { get, patch, post, put } from '../api/client'
import { useAction, useBranches, useProfessionals, useServices } from '../api/hooks'
import type { CalendarStatus, GoogleCalendarItem, Professional, TimeRange } from '../api/types'
import { useAuth } from '../lib/auth'
import { dateTime, money, normalizeHours } from '../lib/format'
import { Badge, Button, Card, ErrorBox, Input, Modal, PageHeader, Select, Spinner, Textarea, Toggle } from '../ui'
import { WeeklyHours } from '../ui/WeeklyHours'

export default function Staff() {
  const { company, user } = useAuth()
  const [showInactive, setShowInactive] = useState(false)
  const pros = useProfessionals(showInactive)
  const branches = useBranches()
  const [editing, setEditing] = useState<Professional | 'new' | null>(null)
  const branchName = (id: string) => branches.data?.find((b) => b.id === id)?.name ?? ''
  return (
    <>
      <PageHeader title="Equipo" subtitle="Profesionales, sus servicios, precios, horarios y calendario."
        actions={<Button onClick={() => setEditing('new')}>+ Nueva profesional</Button>} />
      <div className="mb-4"><Toggle label="Mostrar inactivas" checked={showInactive} onChange={setShowInactive} /></div>
      {pros.isLoading ? <Spinner /> : <ErrorBox error={pros.error} />}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {pros.data?.map((p) => (
          <Card key={p.id}>
            <div className="flex items-start justify-between">
              <div>
                <p className="font-semibold text-gray-900">{p.full_name} {!p.active && <Badge>Inactiva</Badge>}</p>
                <p className="text-sm text-gray-500">{p.role_title ?? 'Profesional'} · {branchName(p.branch_id)}</p>
              </div>
              <Button size="sm" variant="secondary" onClick={() => setEditing(p)}>Editar</Button>
            </div>
            <p className="mt-2 text-sm text-gray-600">{p.services.length} servicios · {p.schedule.length} tramos semanales</p>
            <p className="text-xs text-gray-500">{p.email ?? 'sin email'} · {p.phone ?? 'sin teléfono'}</p>
            {p.google_calendar_id && (
              <p className="mt-2 text-xs">{p.calendar_sync_error
                ? <Badge color="red">Error de calendario</Badge>
                : <Badge color="green">Google Calendar · {p.calendar_synced_at ? dateTime(p.calendar_synced_at, company?.timezone) : 'pendiente'}</Badge>}</p>
            )}
          </Card>
        ))}
      </div>
      {editing && <ProfessionalEditor pro={editing === 'new' ? null : editing} onClose={() => setEditing(null)}
        defaultBranch={user?.branch_id ?? branches.data?.[0]?.id ?? ''} />}
    </>
  )
}

function ProfessionalEditor({ pro, onClose, defaultBranch }: { pro: Professional | null; onClose: () => void; defaultBranch: string }) {
  const { isCompanyAdmin } = useAuth()
  const branches = useBranches()
  const services = useServices()
  const calendar = useQuery({ queryKey: ['calendar'], queryFn: () => get<CalendarStatus>('/admin/calendar/status'), enabled: isCompanyAdmin })
  const calendars = useQuery({ queryKey: ['calendar', 'list'], queryFn: () => get<GoogleCalendarItem[]>('/admin/calendar/calendars'),
    enabled: !!calendar.data?.connected, retry: false })
  const [f, setF] = useState({
    full_name: pro?.full_name ?? '', email: pro?.email ?? '', phone: pro?.phone ?? '', role_title: pro?.role_title ?? '',
    specialties: pro?.specialties ?? '', bio: pro?.bio ?? '', branch_id: pro?.branch_id ?? defaultBranch,
    google_calendar_id: pro?.google_calendar_id ?? '', active: pro?.active ?? true,
  })
  const [links, setLinks] = useState<Record<string, number | null>>(
    Object.fromEntries((pro?.services ?? []).map((s) => [s.service_id, s.price_override])))
  const [schedule, setSchedule] = useState<TimeRange[]>(pro?.schedule ?? [])
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value })
  const profile = { ...f, email: f.email || null, phone: f.phone || null, role_title: f.role_title || null,
    specialties: f.specialties || null, bio: f.bio || null, google_calendar_id: f.google_calendar_id || null }
  const serviceLinks = Object.entries(links).map(([service_id, price_override]) => ({ service_id, price_override }))
  const save = useAction(async () => {
    if (!pro) return post('/admin/professionals', { ...profile, services: serviceLinks, schedule: normalizeHours(schedule) })
    await patch(`/admin/professionals/${pro.id}`, profile)
    await put(`/admin/professionals/${pro.id}/services`, serviceLinks)
    return put(`/admin/professionals/${pro.id}/schedule`, normalizeHours(schedule))
  }, { success: 'Profesional guardada', invalidate: [['professionals'], ['calendar']], onSuccess: onClose })

  return (
    <Modal title={pro ? `Editar · ${pro.full_name}` : 'Nueva profesional'} open onClose={onClose} wide>
      <form className="space-y-5" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="Nombre completo" required value={f.full_name} onChange={set('full_name')} />
          <Select label="Sucursal" value={f.branch_id} onChange={set('branch_id')} options={(branches.data ?? []).map((b) => ({ value: b.id, label: b.name }))} />
          <Input label="Email (recibe sus reservas)" type="email" value={f.email} onChange={set('email')} />
          <Input label="Teléfono" value={f.phone} onChange={set('phone')} />
          <Input label="Cargo" placeholder="ej. Colorista senior" value={f.role_title} onChange={set('role_title')} />
          <Input label="Especialidades" value={f.specialties} onChange={set('specialties')} />
        </div>
        <Textarea label="Presentación (la asistente puede mencionarla)" value={f.bio} onChange={set('bio')} />
        {calendar.data?.connected ? (
          <Select label="Calendario de Google" value={f.google_calendar_id} onChange={set('google_calendar_id')} placeholder="Sin calendario"
            hint="Las reservas se escriben aquí y los eventos ocupados bloquean su disponibilidad."
            options={(calendars.data ?? []).map((c) => ({ value: c.id, label: `${c.summary}${c.primary ? ' (principal)' : ''}` }))} />
        ) : (
          <Input label="ID de calendario de Google" value={f.google_calendar_id} onChange={set('google_calendar_id')}
            hint="Conecta Google Calendar en Configuración para elegirlo de una lista." />
        )}
        <Toggle label="Activa" checked={f.active} onChange={(v) => setF({ ...f, active: v })} />

        <fieldset>
          <legend className="mb-2 text-sm font-semibold text-gray-900">Servicios que realiza</legend>
          <div className="max-h-64 space-y-1 overflow-y-auto rounded-lg border p-3">
            {(services.data ?? []).map((s) => {
              const on = s.id in links
              return (
                <div key={s.id} className="flex items-center justify-between gap-3 text-sm">
                  <label className="flex items-center gap-2">
                    <input type="checkbox" checked={on} onChange={(e) => {
                      const next = { ...links }
                      if (e.target.checked) next[s.id] = null
                      else delete next[s.id]
                      setLinks(next)
                    }} />
                    {s.name} <span className="text-gray-400">({money(s.price)})</span>
                  </label>
                  {on && (
                    <input aria-label={`Precio especial ${s.name}`} type="number" min={0} placeholder="Precio especial"
                      value={links[s.id] ?? ''} className="w-36 rounded border border-gray-300 px-2 py-1 text-sm"
                      onChange={(e) => setLinks({ ...links, [s.id]: e.target.value === '' ? null : Number(e.target.value) })} />
                  )}
                </div>
              )
            })}
          </div>
          <p className="mt-1 text-xs text-gray-500">Deja el precio especial vacío para usar el precio del servicio.</p>
        </fieldset>

        <fieldset>
          <legend className="mb-2 text-sm font-semibold text-gray-900">Horario semanal</legend>
          <WeeklyHours value={schedule} onChange={setSchedule} />
          <p className="mt-1 text-xs text-gray-500">Se cruza con el horario de la sucursal. Vacaciones y horas extra se registran en “Bloqueos y horas extra”.</p>
        </fieldset>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>Cancelar</Button>
          <Button type="submit" disabled={save.isPending}>Guardar</Button>
        </div>
      </form>
    </Modal>
  )
}
