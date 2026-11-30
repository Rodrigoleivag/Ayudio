import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { get, patch } from '../api/client'
import { useAction } from '../api/hooks'
import type { Booking, Client } from '../api/types'
import { STATUS_LABEL, dateTime } from '../lib/format'
import { Badge, Button, Card, Empty, Input, Modal, PageHeader, Spinner, Textarea } from '../ui'
import { th, td } from '../ui/table'

export default function Clients() {
  const [q, setQ] = useState('')
  const [open, setOpen] = useState<Client | null>(null)
  const clients = useQuery({ queryKey: ['clients', q], queryFn: () => get<Client[]>('/admin/clients', { q, limit: 100 }) })
  return (
    <>
      <PageHeader title="Clientes" />
      <div className="mb-4 max-w-sm"><Input label="Buscar" placeholder="Nombre, teléfono o email" value={q} onChange={(e) => setQ(e.target.value)} /></div>
      <Card>
        {clients.isLoading ? <Spinner /> : clients.data?.length === 0 ? <Empty>Sin resultados.</Empty> : (
          <table className="w-full">
            <thead><tr><th className={th}>Nombre</th><th className={th}>Teléfono</th><th className={th}>Email</th><th className={th}>Canal</th><th className={th}>Alta</th><th className={th} /></tr></thead>
            <tbody className="divide-y">
              {clients.data?.map((c) => (
                <tr key={c.id}>
                  <td className={td}>{c.full_name ?? <span className="text-gray-400">Sin nombre</span>}</td>
                  <td className={td}>{c.phone ?? c.whatsapp_id}</td>
                  <td className={td}>{c.email}</td>
                  <td className={td}>{c.whatsapp_id ? <Badge color="green">WhatsApp</Badge> : c.telegram_user_id ? <Badge color="blue">Telegram</Badge> : <Badge>Local</Badge>}</td>
                  <td className={td}>{dateTime(c.created_at)}</td>
                  <td className={`${td} text-right`}><Button size="sm" variant="secondary" onClick={() => setOpen(c)}>Ver</Button></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      {open && <ClientDetail client={open} onClose={() => setOpen(null)} />}
    </>
  )
}

function ClientDetail({ client, onClose }: { client: Client; onClose: () => void }) {
  const [f, setF] = useState({ full_name: client.full_name ?? '', email: client.email ?? '', phone: client.phone ?? '', notes: client.notes ?? '' })
  const history = useQuery({ queryKey: ['bookings', 'client', client.id],
    queryFn: () => get<{ items: Booking[] }>('/admin/bookings', { client_id: client.id, limit: 50 }) })
  const save = useAction(() => patch(`/admin/clients/${client.id}`, { full_name: f.full_name || null, email: f.email || null,
    phone: f.phone || null, notes: f.notes || null }), { success: 'Cliente actualizado', invalidate: [['clients']], onSuccess: onClose })
  return (
    <Modal title={client.full_name ?? 'Cliente'} open onClose={onClose} wide>
      <div className="grid gap-3 sm:grid-cols-3">
        <Input label="Nombre" value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} />
        <Input label="Teléfono" value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} />
        <Input label="Email" type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} />
      </div>
      <div className="mt-3"><Textarea label="Notas internas" value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} /></div>
      <h3 className="mb-2 mt-5 text-sm font-semibold">Historial de reservas</h3>
      {history.isLoading ? <Spinner /> : history.data?.items.length === 0 ? <p className="text-sm text-gray-500">Sin reservas.</p> : (
        <ul className="divide-y text-sm">
          {history.data?.items.map((b) => <li key={b.id} className="flex justify-between py-1.5"><span>{b.label} · {b.service.name}</span><Badge>{STATUS_LABEL[b.status]}</Badge></li>)}
        </ul>
      )}
      <div className="mt-5 flex justify-end gap-2"><Button variant="secondary" onClick={onClose}>Cerrar</Button><Button onClick={() => save.mutate(undefined)}>Guardar</Button></div>
    </Modal>
  )
}
