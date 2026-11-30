import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { get, post } from '../api/client'
import { useAction } from '../api/hooks'
import type { Handoff } from '../api/types'
import { useAuth } from '../lib/auth'
import { CHANNEL_LABEL, dateTime } from '../lib/format'
import { Badge, Button, Card, Empty, PageHeader, Spinner, Tabs, Textarea } from '../ui'
import { WhatsAppText } from '../ui/WhatsAppText'

export default function Handoffs() {
  const { company } = useAuth()
  const [status, setStatus] = useState<'open' | 'closed'>('open')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const list = useQuery({ queryKey: ['handoffs', status], queryFn: () => get<Handoff[]>('/admin/handoffs', { status }), refetchInterval: 15_000 })
  const selected = list.data?.find((h) => h.id === selectedId) ?? list.data?.[0]
  return (
    <>
      <PageHeader title="Conversaciones con persona" subtitle="Cuando la clienta pide hablar con alguien, la asistente se silencia y la conversación aparece aquí." />
      <Tabs tabs={[{ id: 'open', label: 'Abiertas' }, { id: 'closed', label: 'Cerradas' }]} value={status} onChange={(s) => { setStatus(s); setSelectedId(null) }} />
      {list.isLoading ? <Spinner /> : list.data?.length === 0 ? <Empty>No hay conversaciones {status === 'open' ? 'abiertas' : 'cerradas'}.</Empty> : (
        <div className="grid gap-4 lg:grid-cols-3">
          <ul className="space-y-2">
            {list.data?.map((h) => (
              <li key={h.id}>
                <button type="button" onClick={() => setSelectedId(h.id)}
                  className={`w-full rounded-lg border bg-white p-3 text-left text-sm ${selected?.id === h.id ? 'border-brand-500' : 'border-gray-200'}`}>
                  <div className="flex justify-between"><Badge color={h.channel === 'whatsapp' ? 'green' : 'blue'}>{CHANNEL_LABEL[h.channel] ?? h.channel}</Badge>
                    <span className="text-xs text-gray-500">{dateTime(h.created_at, company?.timezone)}</span></div>
                  <p className="mt-1 line-clamp-2 text-gray-800">{h.summary}</p>
                  <p className="text-xs text-gray-500">{h.external_user_id}</p>
                </button>
              </li>
            ))}
          </ul>
          {selected && <Conversation key={selected.id} handoff={selected} />}
        </div>
      )}
    </>
  )
}

function Conversation({ handoff: h }: { handoff: Handoff }) {
  const [text, setText] = useState('')
  const reply = useAction(() => post(`/admin/handoffs/${h.id}/reply`, { text }), {
    success: 'Mensaje enviado', invalidate: [['handoffs']], onSuccess: () => setText('') })
  const close = useAction(() => post(`/admin/handoffs/${h.id}/close`), { success: 'Conversación cerrada: la asistente vuelve a responder', invalidate: [['handoffs']] })
  return (
    <Card className="lg:col-span-2" title={`Cliente ${h.external_user_id}`}
      actions={h.status === 'open' && <Button size="sm" variant="secondary" onClick={() => close.mutate(undefined)}>Cerrar y reactivar asistente</Button>}>
      <p className="mb-4 rounded-lg bg-amber-50 p-3 text-sm text-amber-900"><strong>Motivo:</strong> {h.summary}</p>
      <ol className="mb-4 max-h-96 space-y-2 overflow-y-auto" aria-label="Transcripción">
        {h.transcript.map((m, i) => (
          <li key={i} className={`max-w-[80%] rounded-lg px-3 py-2 text-sm ${m.role === 'user' ? 'bg-gray-100' : m.role === 'staff' ? 'ml-auto bg-brand-600 text-white' : 'ml-auto bg-brand-50'}`}>
            <span className="block text-[10px] uppercase opacity-70">{m.role === 'user' ? 'Cliente' : m.role === 'staff' ? (m.by ?? 'Equipo') : 'Asistente'}</span>
            <WhatsAppText text={m.text} />
          </li>
        ))}
      </ol>
      {h.status === 'open' && (
        <form onSubmit={(e) => { e.preventDefault(); if (text.trim()) reply.mutate(undefined) }} className="space-y-2">
          <Textarea label="Responder por el mismo canal" value={text} onChange={(e) => setText(e.target.value)} />
          <p className="text-xs text-gray-500">WhatsApp permite mensajes libres hasta 24 h después del último mensaje de la clienta.</p>
          <div className="flex justify-end"><Button type="submit" disabled={!text.trim() || reply.isPending}>Enviar</Button></div>
        </form>
      )}
    </Card>
  )
}
