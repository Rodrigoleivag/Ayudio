import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { del, get, post } from '../api/client'
import { useAction, useBranches, useProfessionals } from '../api/hooks'
import type { ScheduleException } from '../api/types'
import { useAuth } from '../lib/auth'
import { dateTime, todayIn } from '../lib/format'
import { Badge, Button, Card, Empty, ErrorBox, Input, Modal, PageHeader, Select, Spinner } from '../ui'
import { th, td } from '../ui/table'

export default function Schedule() {
  const { company } = useAuth()
  const tz = company?.timezone ?? 'America/Santiago'
  const branches = useBranches()
  const pros = useProfessionals()
  const [creating, setCreating] = useState(false)
  const list = useQuery({
    queryKey: ['exceptions'],
    queryFn: () => get<ScheduleException[]>('/admin/exceptions', { date_from: new Date(Date.now() - 86_400_000).toISOString() }),
  })
  const remove = useAction((id: string) => del(`/admin/exceptions/${id}`), { success: 'Eliminado', invalidate: [['exceptions']] })
  const who = (e: ScheduleException) =>
    e.professional_id ? pros.data?.find((p) => p.id === e.professional_id)?.full_name ?? 'Profesional'
      : `Toda la sucursal ${branches.data?.find((b) => b.id === e.branch_id)?.name ?? ''}`
  return (
    <>
      <PageHeader title="Bloqueos y horas extra" subtitle="Feriados, vacaciones, capacitaciones y horarios excepcionales de atención."
        actions={<Button onClick={() => setCreating(true)}>+ Agregar</Button>} />
      <Card>
        {list.isLoading ? <Spinner /> : <ErrorBox error={list.error} />}
        {list.data?.length === 0 ? <Empty>No hay bloqueos ni horas extra próximas.</Empty> : (
          <table className="w-full">
            <thead><tr><th className={th}>Tipo</th><th className={th}>Quién</th><th className={th}>Desde</th><th className={th}>Hasta</th><th className={th}>Motivo</th><th className={th} /></tr></thead>
            <tbody className="divide-y">
              {list.data?.map((e) => (
                <tr key={e.id}>
                  <td className={td}>{e.kind === 'block' ? <Badge color="red">Bloqueo</Badge> : <Badge color="green">Horas extra</Badge>}</td>
                  <td className={td}>{who(e)}</td>
                  <td className={td}>{dateTime(e.starts_at, tz)}</td>
                  <td className={td}>{dateTime(e.ends_at, tz)}</td>
                  <td className={td}>{e.reason} {e.source === 'google' && <Badge color="blue">Google Calendar</Badge>}</td>
                  <td className={`${td} text-right`}>
                    {e.source === 'admin'
                      ? <Button size="sm" variant="ghost" onClick={() => window.confirm('¿Eliminar?') && remove.mutate(e.id)}>Eliminar</Button>
                      : <span className="text-xs text-gray-400">se sincroniza</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      {creating && <ExceptionForm onClose={() => setCreating(false)} tz={tz} />}
    </>
  )
}

function ExceptionForm({ onClose, tz }: { onClose: () => void; tz: string }) {
  const branches = useBranches()
  const pros = useProfessionals()
  const today = todayIn(tz)
  const [f, setF] = useState({ kind: 'block', branch_id: branches.data?.[0]?.id ?? '', professional_id: '',
    starts_at: `${today}T09:00`, ends_at: `${today}T19:00`, reason: '' })
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value })
  const firstBranch = branches.data?.[0]?.id
  useEffect(() => { if (!f.branch_id && firstBranch) setF((x) => ({ ...x, branch_id: firstBranch })) }, [f.branch_id, firstBranch])
  const branchPros = (pros.data ?? []).filter((p) => p.branch_id === f.branch_id)
  const save = useAction(() => post('/admin/exceptions', { ...f, professional_id: f.professional_id || null, reason: f.reason || null }),
    { success: 'Guardado', invalidate: [['exceptions'], ['availability']], onSuccess: onClose })
  return (
    <Modal title="Agregar bloqueo u horas extra" open onClose={onClose}>
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
        <Select label="Tipo" value={f.kind} onChange={set('kind')} options={[
          { value: 'block', label: 'Bloqueo (no se puede reservar)' }, { value: 'extra', label: 'Horas extra (atención excepcional)' }]} />
        <Select label="Sucursal" value={f.branch_id} onChange={set('branch_id')} options={(branches.data ?? []).map((b) => ({ value: b.id, label: b.name }))} />
        <Select label="Profesional" value={f.professional_id} onChange={set('professional_id')}
          placeholder={f.kind === 'block' ? 'Toda la sucursal' : 'Elige…'} options={branchPros.map((p) => ({ value: p.id, label: p.full_name }))} />
        <div className="grid grid-cols-2 gap-3">
          <Input label="Desde" type="datetime-local" required value={f.starts_at} onChange={set('starts_at')} />
          <Input label="Hasta" type="datetime-local" required value={f.ends_at} onChange={set('ends_at')} />
        </div>
        <Input label="Motivo" value={f.reason} onChange={set('reason')} placeholder="ej. Feriado, vacaciones, capacitación" />
        <p className="text-xs text-gray-500">Horas en la zona horaria de la sucursal.</p>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>Cancelar</Button>
          <Button type="submit" disabled={save.isPending || (f.kind === 'extra' && !f.professional_id)}>Guardar</Button>
        </div>
      </form>
    </Modal>
  )
}
