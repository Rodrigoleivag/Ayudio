import { useState } from 'react'
import { patch, post } from '../api/client'
import { useAction, useServices } from '../api/hooks'
import type { Service } from '../api/types'
import { useAuth } from '../lib/auth'
import { money } from '../lib/format'
import { Badge, Button, Card, ErrorBox, Input, Modal, PageHeader, Spinner, Textarea, Toggle } from '../ui'
import { th, td } from '../ui/table'

const EMPTY = { name: '', category: '', description: '', duration_minutes: 60, buffer_minutes: 10, price: 0, active: true }

export default function Services() {
  const { isCompanyAdmin } = useAuth()
  const [showInactive, setShowInactive] = useState(false)
  const services = useServices(showInactive)
  const [editing, setEditing] = useState<Partial<Service> | null>(null)
  const byCategory = (services.data ?? []).reduce<Record<string, Service[]>>((acc, s) => ({ ...acc, [s.category]: [...(acc[s.category] ?? []), s] }), {})
  return (
    <>
      <PageHeader title="Servicios" subtitle="Precios y duraciones vigentes: el sitio web, la asistente y la base de conocimiento usan estos datos."
        actions={isCompanyAdmin && <Button onClick={() => setEditing(EMPTY)}>+ Nuevo servicio</Button>} />
      <div className="mb-4"><Toggle label="Mostrar inactivos" checked={showInactive} onChange={setShowInactive} /></div>
      {services.isLoading ? <Spinner /> : <ErrorBox error={services.error} />}
      <div className="space-y-6">
        {Object.entries(byCategory).map(([cat, list]) => (
          <Card key={cat} title={cat}>
            <table className="w-full">
              <thead><tr><th className={th}>Servicio</th><th className={th}>Duración</th><th className={th}>Limpieza</th><th className={th}>Precio</th><th className={th} /></tr></thead>
              <tbody className="divide-y">
                {list.map((s) => (
                  <tr key={s.id}>
                    <td className={td}><span className="font-medium text-gray-900">{s.name}</span> {!s.active && <Badge>Inactivo</Badge>}
                      {s.description && <p className="text-xs text-gray-500">{s.description}</p>}</td>
                    <td className={td}>{s.duration_minutes} min</td>
                    <td className={td}>{s.buffer_minutes} min</td>
                    <td className={td}>{money(s.price)}</td>
                    <td className={`${td} text-right`}>{isCompanyAdmin && <Button size="sm" variant="secondary" onClick={() => setEditing(s)}>Editar</Button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        ))}
      </div>
      {editing && <ServiceForm initial={editing} onClose={() => setEditing(null)} />}
    </>
  )
}

function ServiceForm({ initial, onClose }: { initial: Partial<Service>; onClose: () => void }) {
  const [f, setF] = useState({ ...EMPTY, ...initial, description: initial.description ?? '' })
  const num = (k: 'duration_minutes' | 'buffer_minutes' | 'price') => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: Number(e.target.value) })
  const body = { name: f.name, category: f.category, description: f.description || null, duration_minutes: f.duration_minutes,
    buffer_minutes: f.buffer_minutes, price: f.price, active: f.active }
  const save = useAction(() => (initial.id ? patch(`/admin/services/${initial.id}`, body) : post('/admin/services', body)),
    { success: 'Servicio guardado', invalidate: [['services']], onSuccess: onClose })
  return (
    <Modal title={initial.id ? 'Editar servicio' : 'Nuevo servicio'} open onClose={onClose}>
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
        <Input label="Nombre" required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
        <Input label="Categoría" required value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })} hint="ej. Masajes, Uñas, Color" />
        <Textarea label="Descripción" value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} />
        <div className="grid grid-cols-3 gap-3">
          <Input label="Duración (min)" type="number" min={5} required value={f.duration_minutes} onChange={num('duration_minutes')} />
          <Input label="Limpieza (min)" type="number" min={0} value={f.buffer_minutes} onChange={num('buffer_minutes')} hint="Tiempo bloqueado después" />
          <Input label="Precio (CLP)" type="number" min={0} required value={f.price} onChange={num('price')} />
        </div>
        <Toggle label="Activo (visible y reservable)" checked={f.active} onChange={(v) => setF({ ...f, active: v })} />
        <div className="flex justify-end gap-2 pt-2">
          <Button variant="secondary" onClick={onClose}>Cancelar</Button>
          <Button type="submit" disabled={save.isPending}>Guardar</Button>
        </div>
      </form>
    </Modal>
  )
}
