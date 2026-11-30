import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { get, post } from '../api/client'
import { useAction, useBranches, useProfessionals, useServices } from '../api/hooks'
import type { Booking, Client, Slot } from '../api/types'
import { useAuth } from '../lib/auth'
import { CHANNEL_LABEL, STATUS_LABEL, addDays, dateTime, longDay, money, todayIn } from '../lib/format'
import { Badge, Button, Card, Empty, ErrorBox, Input, Modal, PageHeader, Select, Spinner, Textarea } from '../ui'

const STATUS_COLOR = { confirmed: 'green', cancelled: 'gray', completed: 'blue', no_show: 'red' } as const

export default function Agenda() {
  const { company, user } = useAuth()
  const tz = company?.timezone ?? 'America/Santiago'
  const [day, setDay] = useState(todayIn(tz))
  const [branch, setBranch] = useState(user?.role === 'branch_manager' ? user.branch_id ?? '' : '')
  const [showCancelled, setShowCancelled] = useState(false)
  const [selected, setSelected] = useState<Booking | null>(null)
  const [creating, setCreating] = useState(false)
  const branches = useBranches()
  const pros = useProfessionals()
  const bookings = useQuery({
    queryKey: ['bookings', 'day', day, branch],
    queryFn: () => get<{ items: Booking[] }>('/admin/bookings', { day, branch_id: branch || undefined, limit: 500 }),
  })

  const items = (bookings.data?.items ?? []).filter((b) => showCancelled || b.status !== 'cancelled')
  const columns = useMemo(() => {
    const visiblePros = (pros.data ?? []).filter((p) => !branch || p.branch_id === branch)
    return visiblePros.map((p) => ({ pro: p, bookings: items.filter((b) => b.professional.id === p.id) }))
  }, [pros.data, items, branch])

  return (
    <>
      <PageHeader title="Agenda" subtitle={longDay(day)} actions={<Button onClick={() => setCreating(true)}>+ Nueva reserva</Button>} />
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <div className="flex gap-1">
          <Button variant="secondary" aria-label="Día anterior" onClick={() => setDay(addDays(day, -1))}>‹</Button>
          <Button variant="secondary" onClick={() => setDay(todayIn(tz))}>Hoy</Button>
          <Button variant="secondary" aria-label="Día siguiente" onClick={() => setDay(addDays(day, 1))}>›</Button>
        </div>
        <div className="w-44"><Input label="Fecha" type="date" value={day} onChange={(e) => e.target.value && setDay(e.target.value)} /></div>
        {user?.role !== 'branch_manager' && (
          <div className="w-52">
            <Select label="Sucursal" value={branch} onChange={(e) => setBranch(e.target.value)} placeholder="Todas"
              options={(branches.data ?? []).map((b) => ({ value: b.id, label: b.name }))} />
          </div>
        )}
        <label className="flex items-center gap-2 pb-2 text-sm text-gray-600">
          <input type="checkbox" checked={showCancelled} onChange={(e) => setShowCancelled(e.target.checked)} /> Mostrar canceladas
        </label>
      </div>
      <ErrorBox error={bookings.error} />
      {bookings.isLoading || pros.isLoading ? <Spinner /> : columns.length === 0 ? <Empty>No hay profesionales activas.</Empty> : (
        <div className="grid gap-4" style={{ gridTemplateColumns: `repeat(${Math.min(columns.length, 4)}, minmax(220px, 1fr))` }}>
          {columns.map(({ pro, bookings: list }) => (
            <Card key={pro.id} title={<span>{pro.full_name} <span className="text-xs font-normal text-gray-500">({list.filter((b) => b.status !== 'cancelled').length})</span></span>}>
              {list.length === 0 ? <p className="text-sm text-gray-400">Sin reservas</p> : (
                <ul className="space-y-2">
                  {list.map((b) => (
                    <li key={b.id}>
                      <button type="button" onClick={() => setSelected(b)}
                        className={`w-full rounded-lg border p-3 text-left text-sm hover:border-brand-300 ${b.status === 'cancelled' ? 'border-dashed opacity-60' : 'border-gray-200'}`}>
                        <div className="flex items-center justify-between">
                          <span className="font-semibold">{b.local_time}</span>
                          <Badge color={STATUS_COLOR[b.status]}>{STATUS_LABEL[b.status]}</Badge>
                        </div>
                        <p className="mt-1 text-gray-900">{b.service.name}</p>
                        <p className="text-gray-500">{b.client.full_name ?? 'Cliente'} {b.client_confirmed_at && <span title="Confirmó asistencia">✔️</span>}</p>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          ))}
        </div>
      )}
      {selected && <BookingDetail booking={selected} tz={tz} onClose={() => setSelected(null)} />}
      {/* mounted on open so it starts from the day/branch currently shown in the agenda */}
      {creating && <NewBooking open onClose={() => setCreating(false)} defaultDay={day} defaultBranch={branch} />}
    </>
  )
}

function SlotPicker({ serviceId, branchId, professionalId, day, value, onPick }: {
  serviceId: string; branchId?: string; professionalId?: string; day: string; value: Slot | null; onPick: (s: Slot) => void
}) {
  const slots = useQuery({
    queryKey: ['availability', serviceId, branchId, professionalId, day],
    queryFn: () => get<Slot[]>('/admin/availability', { service_id: serviceId, date_from: day, branch_id: branchId || undefined,
      professional_id: professionalId || undefined }),
    enabled: !!serviceId && !!day,
  })
  if (!serviceId) return <p className="text-sm text-gray-500">Elige un servicio para ver horarios.</p>
  if (slots.isLoading) return <Spinner label="Buscando horarios…" />
  if (slots.error) return <ErrorBox error={slots.error} />
  const unique = (slots.data ?? []).filter((s, i, arr) => professionalId || arr.findIndex((x) => x.starts_at === s.starts_at) === i)
  if (unique.length === 0) return <p className="text-sm text-gray-500">No hay horarios disponibles ese día.</p>
  return (
    <div role="group" aria-label="Horarios disponibles" className="flex max-h-48 flex-wrap gap-2 overflow-y-auto">
      {unique.map((s) => (
        <button key={s.starts_at + s.professional_id} type="button" onClick={() => onPick(s)}
          className={`rounded-lg border px-3 py-1.5 text-sm ${value?.starts_at === s.starts_at && value.professional_id === s.professional_id ? 'border-brand-600 bg-brand-50 text-brand-700' : 'border-gray-300 hover:border-brand-400'}`}
          title={`${s.professional_name} · ${s.branch_name}`}>
          {s.local_time}{professionalId ? '' : ` · ${s.professional_name.split(' ')[0]}`}
        </button>
      ))}
    </div>
  )
}

function NewBooking({ open, onClose, defaultDay, defaultBranch }: { open: boolean; onClose: () => void; defaultDay: string; defaultBranch: string }) {
  const services = useServices()
  const branches = useBranches()
  const pros = useProfessionals()
  const [serviceId, setServiceId] = useState('')
  const [branchId, setBranchId] = useState(defaultBranch)
  const [proId, setProId] = useState('')
  const [day, setDay] = useState(defaultDay)
  const [slot, setSlot] = useState<Slot | null>(null)
  const [q, setQ] = useState('')
  const [client, setClient] = useState<Client | null>(null)
  const [newClient, setNewClient] = useState({ full_name: '', phone: '', email: '' })
  const [notes, setNotes] = useState('')
  const found = useQuery({ queryKey: ['clients', q], queryFn: () => get<Client[]>('/admin/clients', { q, limit: 5 }), enabled: q.length >= 2 })
  const availablePros = (pros.data ?? []).filter((p) => (!branchId || p.branch_id === branchId) && (!serviceId || p.services.some((s) => s.service_id === serviceId)))
  const reset = () => { setSlot(null); setClient(null); setQ(''); setNotes(''); setNewClient({ full_name: '', phone: '', email: '' }) }
  const create = useAction(() => post<Booking>('/admin/bookings', {
    service_id: serviceId, starts_at: slot!.starts_at, professional_id: slot!.professional_id, branch_id: slot!.branch_id,
    notes: notes || null,
    ...(client ? { client_id: client.id } : { client_full_name: newClient.full_name, client_phone: newClient.phone || null, client_email: newClient.email || null }),
  }), { success: 'Reserva creada', invalidate: [['bookings'], ['stats']], onSuccess: () => { reset(); onClose() } })
  const canSave = slot && (client || newClient.full_name.trim())

  return (
    <Modal title="Nueva reserva" open={open} onClose={onClose} wide>
      <div className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2">
          <Select label="Servicio" value={serviceId} onChange={(e) => { setServiceId(e.target.value); setSlot(null) }} placeholder="Elige…"
            options={(services.data ?? []).map((s) => ({ value: s.id, label: `${s.name} (${s.duration_minutes} min · ${money(s.price)})` }))} />
          <Input label="Día" type="date" value={day} onChange={(e) => { setDay(e.target.value); setSlot(null) }} />
          <Select label="Sucursal" value={branchId} onChange={(e) => { setBranchId(e.target.value); setSlot(null) }} placeholder="Cualquiera"
            options={(branches.data ?? []).map((b) => ({ value: b.id, label: b.name }))} />
          <Select label="Profesional" value={proId} onChange={(e) => { setProId(e.target.value); setSlot(null) }} placeholder="Cualquiera disponible"
            options={availablePros.map((p) => ({ value: p.id, label: p.full_name }))} />
        </div>
        <div>
          <p className="mb-2 text-sm font-medium text-gray-700">Horario</p>
          <SlotPicker serviceId={serviceId} branchId={branchId} professionalId={proId} day={day} value={slot} onPick={setSlot} />
          {slot && <p className="mt-2 text-sm text-brand-700">Seleccionado: {slot.label} con {slot.professional_name} ({slot.branch_name})</p>}
        </div>
        <div className="rounded-lg bg-gray-50 p-3">
          <p className="mb-2 text-sm font-medium text-gray-700">Cliente</p>
          {client ? (
            <div className="flex items-center justify-between text-sm">
              <span>{client.full_name} · {client.phone ?? client.whatsapp_id ?? ''} · {client.email ?? ''}</span>
              <Button size="sm" variant="ghost" onClick={() => setClient(null)}>Cambiar</Button>
            </div>
          ) : (
            <div className="space-y-3">
              <Input label="Buscar cliente existente" placeholder="Nombre, teléfono o email" value={q} onChange={(e) => setQ(e.target.value)} />
              {found.data && found.data.length > 0 && (
                <ul className="divide-y rounded-lg border bg-white text-sm">
                  {found.data.map((c) => (
                    <li key={c.id}><button type="button" className="w-full px-3 py-2 text-left hover:bg-brand-50" onClick={() => setClient(c)}>
                      {c.full_name ?? 'Sin nombre'} · {c.phone ?? c.whatsapp_id ?? ''} · {c.email ?? ''}</button></li>
                  ))}
                </ul>
              )}
              <p className="text-xs text-gray-500">…o registra una clienta nueva:</p>
              <div className="grid gap-3 sm:grid-cols-3">
                <Input label="Nombre" value={newClient.full_name} onChange={(e) => setNewClient({ ...newClient, full_name: e.target.value })} />
                <Input label="Teléfono" value={newClient.phone} onChange={(e) => setNewClient({ ...newClient, phone: e.target.value })} />
                <Input label="Email (confirmación)" type="email" value={newClient.email} onChange={(e) => setNewClient({ ...newClient, email: e.target.value })} />
              </div>
            </div>
          )}
        </div>
        <Textarea label="Notas internas" value={notes} onChange={(e) => setNotes(e.target.value)} />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>Cancelar</Button>
          <Button disabled={!canSave || create.isPending} onClick={() => create.mutate(undefined)}>Crear reserva</Button>
        </div>
      </div>
    </Modal>
  )
}

function BookingDetail({ booking: b, tz, onClose }: { booking: Booking; tz: string; onClose: () => void }) {
  const [mode, setMode] = useState<'view' | 'reschedule' | 'cancel'>('view')
  const [day, setDay] = useState(b.local_date)
  const [slot, setSlot] = useState<Slot | null>(null)
  const [reason, setReason] = useState('')
  const [waive, setWaive] = useState(false)
  const inv = { invalidate: [['bookings'], ['stats']], onSuccess: onClose }
  const reschedule = useAction(() => post(`/admin/bookings/${b.id}/reschedule`, { starts_at: slot!.starts_at, professional_id: slot!.professional_id }),
    { success: 'Reserva reprogramada', ...inv })
  const cancel = useAction(() => post(`/admin/bookings/${b.id}/cancel`, { reason: reason || null, waive_fee: waive }),
    { success: 'Reserva cancelada', ...inv })
  const setStatus = useAction((status: 'completed' | 'no_show') => post(`/admin/bookings/${b.id}/status`, { status }),
    { success: 'Estado actualizado', ...inv })
  const isPast = new Date(b.starts_at) < new Date()
  const active = b.status === 'confirmed'

  return (
    <Modal title={`Reserva ${b.code}`} open onClose={onClose} wide>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm">
        <dt className="text-gray-500">Servicio</dt><dd>{b.service.name} ({b.service.duration_minutes} min)</dd>
        <dt className="text-gray-500">Fecha</dt><dd>{b.label}</dd>
        <dt className="text-gray-500">Profesional</dt><dd>{b.professional.name} · {b.branch.name}</dd>
        <dt className="text-gray-500">Cliente</dt><dd>{b.client.full_name ?? '—'} · {b.client.phone ?? ''} · {b.client.email ?? ''}</dd>
        <dt className="text-gray-500">Precio</dt><dd>{b.price_label}{b.cancellation_fee ? ` · cargo cancelación ${money(b.cancellation_fee, b.currency)}` : ''}</dd>
        <dt className="text-gray-500">Estado</dt><dd><Badge color={STATUS_COLOR[b.status]}>{STATUS_LABEL[b.status]}</Badge> <span className="text-gray-500">vía {CHANNEL_LABEL[b.channel] ?? b.channel}</span></dd>
        <dt className="text-gray-500">Recordatorio</dt><dd>{b.reminder_sent_at ? dateTime(b.reminder_sent_at, tz) : 'Pendiente'}{b.client_confirmed_at ? ' · asistencia confirmada ✔️' : ''}</dd>
        <dt className="text-gray-500">Google Calendar</dt><dd>{b.calendar_synced ? 'Sincronizada' : 'No sincronizada'}</dd>
        {b.cancel_reason && <><dt className="text-gray-500">Motivo</dt><dd>{b.cancel_reason}</dd></>}
        {b.notes && <><dt className="text-gray-500">Notas</dt><dd className="whitespace-pre-line">{b.notes}</dd></>}
      </dl>

      {mode === 'reschedule' && (
        <div className="mt-5 space-y-3 rounded-lg bg-gray-50 p-4">
          <div className="w-48"><Input label="Nuevo día" type="date" value={day} onChange={(e) => { setDay(e.target.value); setSlot(null) }} /></div>
          <SlotPicker serviceId={b.service.id} branchId={b.branch.id} day={day} value={slot} onPick={setSlot} />
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setMode('view')}>Volver</Button>
            <Button disabled={!slot || reschedule.isPending} onClick={() => reschedule.mutate(undefined)}>Confirmar cambio</Button>
          </div>
        </div>
      )}
      {mode === 'cancel' && (
        <div className="mt-5 space-y-3 rounded-lg bg-red-50 p-4">
          <Input label="Motivo" value={reason} onChange={(e) => setReason(e.target.value)} />
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={waive} onChange={(e) => setWaive(e.target.checked)} /> No aplicar cargo por cancelación tardía</label>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setMode('view')}>Volver</Button>
            <Button variant="danger" disabled={cancel.isPending} onClick={() => cancel.mutate(undefined)}>Cancelar reserva</Button>
          </div>
        </div>
      )}
      {mode === 'view' && (
        <div className="mt-6 flex flex-wrap justify-end gap-2">
          {active && !isPast && <Button variant="secondary" onClick={() => setMode('reschedule')}>Reprogramar</Button>}
          {active && !isPast && <Button variant="danger" onClick={() => setMode('cancel')}>Cancelar</Button>}
          {isPast && b.status !== 'cancelled' && (
            <>
              <Button variant="secondary" onClick={() => setStatus.mutate('completed')}>Marcar realizada</Button>
              <Button variant="secondary" onClick={() => setStatus.mutate('no_show')}>No asistió</Button>
            </>
          )}
        </div>
      )}
    </Modal>
  )
}
