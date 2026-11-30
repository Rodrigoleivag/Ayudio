import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { get } from '../api/client'
import type { Booking, CalendarStatus, ChannelConfig, Stats } from '../api/types'
import { useAuth } from '../lib/auth'
import { CHANNEL_LABEL, STATUS_LABEL, money, todayIn } from '../lib/format'
import { Badge, Card, Empty, PageHeader, Spinner } from '../ui'

function Stat({ label, value, to }: { label: string; value: string | number; to?: string }) {
  const body = (
    <div className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
      <p className="text-sm text-gray-500">{label}</p>
      <p className="mt-1 text-2xl font-bold text-gray-900">{value}</p>
    </div>
  )
  return to ? <Link to={to} className="block hover:opacity-90">{body}</Link> : body
}

export default function Dashboard() {
  const { company, isCompanyAdmin } = useAuth()
  const tz = company?.timezone ?? 'America/Santiago'
  const today = todayIn(tz)
  const stats = useQuery({ queryKey: ['stats'], queryFn: () => get<Stats>('/admin/stats', { days: 30 }) })
  const agenda = useQuery({ queryKey: ['bookings', 'day', today], queryFn: () => get<{ items: Booking[] }>('/admin/bookings', { day: today }) })
  const channels = useQuery({ queryKey: ['channels'], queryFn: () => get<ChannelConfig[]>('/admin/channels'), enabled: isCompanyAdmin })
  const calendar = useQuery({ queryKey: ['calendar'], queryFn: () => get<CalendarStatus>('/admin/calendar/status'), enabled: isCompanyAdmin })
  const conflicts = useQuery({ queryKey: ['knowledge', 'status'], queryFn: () => get<{ open_conflicts: number }>('/admin/knowledge/status'), enabled: isCompanyAdmin })

  const s = stats.data
  const todays = (agenda.data?.items ?? []).filter((b) => b.status !== 'cancelled')
  return (
    <>
      <PageHeader title={`Hola 👋`} subtitle={`Resumen de ${company?.name ?? ''} · últimos 30 días`} />
      {stats.isLoading ? <Spinner /> : s && (
        <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-4">
          <Stat label="Próximas reservas" value={s.upcoming_confirmed} to="/agenda" />
          <Stat label="Ingresos (30 días)" value={money(s.revenue, s.currency)} />
          <Stat label="Cancelaciones" value={s.by_status.cancelled ?? 0} />
          <Stat label="Conversaciones con persona" value={s.open_handoffs} to="/handoffs" />
        </div>
      )}
      <div className="grid gap-6 lg:grid-cols-3">
        <Card title={`Agenda de hoy (${todays.length})`} className="lg:col-span-2" actions={<Link className="text-sm text-brand-700" to="/agenda">Ver agenda</Link>}>
          {agenda.isLoading ? <Spinner /> : todays.length === 0 ? <Empty>No hay reservas hoy.</Empty> : (
            <ul className="divide-y">
              {todays.map((b) => (
                <li key={b.id} className="flex items-center justify-between py-2 text-sm">
                  <span><span className="font-semibold">{b.local_time}</span> · {b.service.name} · {b.client.full_name ?? 'Cliente'}</span>
                  <span className="text-gray-500">{b.professional.name} <Badge color={b.status === 'confirmed' ? 'green' : 'gray'}>{STATUS_LABEL[b.status]}</Badge></span>
                </li>
              ))}
            </ul>
          )}
        </Card>
        {isCompanyAdmin && (
          <Card title="Estado de la plataforma">
            <ul className="space-y-3 text-sm">
              {channels.data?.map((c) => (
                <li key={c.channel} className="flex justify-between">
                  <span>{CHANNEL_LABEL[c.channel]}</span>
                  {c.ready ? <Badge color="green">Activo</Badge> : c.enabled ? <Badge color="yellow">Falta configurar</Badge> : <Badge>Desactivado</Badge>}
                </li>
              ))}
              <li className="flex justify-between">
                <span>Google Calendar</span>
                {calendar.data?.connected ? <Badge color="green">Conectado</Badge> : <Badge>No conectado</Badge>}
              </li>
              <li className="flex justify-between">
                <span>Conflictos de conocimiento</span>
                <Link to="/knowledge">{conflicts.data?.open_conflicts ? <Badge color="red">{conflicts.data.open_conflicts} por revisar</Badge> : <Badge color="green">Sin conflictos</Badge>}</Link>
              </li>
            </ul>
            <Link to="/settings" className="mt-4 inline-block text-sm text-brand-700">Ir a configuración →</Link>
          </Card>
        )}
      </div>
    </>
  )
}
