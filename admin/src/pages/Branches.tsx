import { useState } from 'react'
import { patch, post, put } from '../api/client'
import { useAction, useBranches } from '../api/hooks'
import type { Branch, TimeRange } from '../api/types'
import { useAuth } from '../lib/auth'
import { WEEKDAYS, normalizeHours } from '../lib/format'
import { Badge, Button, Card, ErrorBox, Input, Modal, PageHeader, Spinner, Textarea, Toggle } from '../ui'
import { WeeklyHours } from '../ui/WeeklyHours'

export default function Branches() {
  const { isCompanyAdmin } = useAuth()
  const branches = useBranches()
  const [editing, setEditing] = useState<Branch | 'new' | null>(null)
  return (
    <>
      <PageHeader title="Sucursales" actions={isCompanyAdmin && <Button onClick={() => setEditing('new')}>+ Nueva sucursal</Button>} />
      {branches.isLoading ? <Spinner /> : <ErrorBox error={branches.error} />}
      <div className="grid gap-4 md:grid-cols-2">
        {branches.data?.map((b) => (
          <Card key={b.id} title={<>{b.name} {!b.active && <Badge>Inactiva</Badge>}</>}
            actions={<Button size="sm" variant="secondary" onClick={() => setEditing(b)}>Editar</Button>}>
            <p className="text-sm text-gray-700">{b.address ?? 'Sin dirección'}{b.city ? `, ${b.city}` : ''}</p>
            <p className="text-sm text-gray-500">{b.phone}</p>
            <ul className="mt-3 space-y-0.5 text-sm">
              {WEEKDAYS.map((d, wd) => {
                const r = b.hours.filter((h) => h.weekday === wd)
                return <li key={d} className="flex justify-between"><span className="text-gray-500">{d}</span>
                  <span>{r.length ? r.map((h) => `${h.start.slice(0, 5)}–${h.end.slice(0, 5)}`).join(', ') : 'Cerrado'}</span></li>
              })}
            </ul>
          </Card>
        ))}
      </div>
      {editing && <BranchForm branch={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />}
    </>
  )
}

function BranchForm({ branch, onClose }: { branch: Branch | null; onClose: () => void }) {
  const [f, setF] = useState({ name: branch?.name ?? '', slug: branch?.slug ?? '', address: branch?.address ?? '',
    city: branch?.city ?? '', phone: branch?.phone ?? '', maps_url: branch?.maps_url ?? '', directions: branch?.directions ?? '',
    active: branch?.active ?? true })
  const [hours, setHours] = useState<TimeRange[]>(branch?.hours ?? [])
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setF({ ...f, [k]: e.target.value })
  const info = { name: f.name, address: f.address || null, city: f.city || null, phone: f.phone || null,
    maps_url: f.maps_url || null, directions: f.directions || null, active: f.active }
  const save = useAction(async () => {
    if (!branch) return post('/admin/branches', { ...info, slug: f.slug, hours: normalizeHours(hours) })
    await patch(`/admin/branches/${branch.id}`, info)
    return put(`/admin/branches/${branch.id}/hours`, normalizeHours(hours))
  }, { success: 'Sucursal guardada', invalidate: [['branches']], onSuccess: onClose })
  return (
    <Modal title={branch ? `Editar · ${branch.name}` : 'Nueva sucursal'} open onClose={onClose} wide>
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="Nombre" required value={f.name} onChange={set('name')} />
          {!branch && <Input label="Identificador" required pattern="[a-z0-9-]+" value={f.slug} onChange={set('slug')} hint="minúsculas y guiones" />}
          <Input label="Dirección" value={f.address} onChange={set('address')} />
          <Input label="Ciudad" value={f.city} onChange={set('city')} />
          <Input label="Teléfono" value={f.phone} onChange={set('phone')} />
          <Input label="Link Google Maps" value={f.maps_url} onChange={set('maps_url')} />
        </div>
        <Textarea label="Cómo llegar" value={f.directions} onChange={set('directions')} />
        <Toggle label="Activa" checked={f.active} onChange={(v) => setF({ ...f, active: v })} />
        <fieldset><legend className="mb-2 text-sm font-semibold">Horario de atención</legend><WeeklyHours value={hours} onChange={setHours} /></fieldset>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>Cancelar</Button>
          <Button type="submit" disabled={save.isPending}>Guardar</Button>
        </div>
      </form>
    </Modal>
  )
}
