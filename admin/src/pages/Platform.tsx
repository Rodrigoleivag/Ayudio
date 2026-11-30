import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { get, patch, post } from '../api/client'
import { useAction } from '../api/hooks'
import type { Company } from '../api/types'
import { useAuth } from '../lib/auth'
import { Badge, Button, Card, ErrorBox, Input, Modal, PageHeader, Spinner } from '../ui'
import { th, td } from '../ui/table'

const DEFAULT_HOURS = [0, 1, 2, 3, 4].map((weekday) => ({ weekday, start: '09:00', end: '19:00' }))
  .concat([{ weekday: 5, start: '09:00', end: '14:00' }])

export default function Platform() {
  const { selectCompany, logout, user } = useAuth()
  const navigate = useNavigate()
  const companies = useQuery({ queryKey: ['platform', 'companies'], queryFn: () => get<Company[]>('/platform/companies') })
  const [creating, setCreating] = useState(false)
  const toggle = useAction((c: Company) => patch(`/platform/companies/${c.id}`, { active: !c.active }),
    { success: 'Empresa actualizada', invalidate: [['platform', 'companies']] })

  const enter = async (c: Company) => { await selectCompany(c.id); navigate('/') }
  return (
    <div className="mx-auto max-w-5xl p-8">
      <PageHeader title="Empresas" subtitle={`Plataforma Ayudio · ${user?.email}`}
        actions={<><Button onClick={() => setCreating(true)}>Nueva empresa</Button><Button variant="ghost" onClick={logout}>Salir</Button></>} />
      <Card>
        {companies.isLoading ? <Spinner /> : <ErrorBox error={companies.error} />}
        <table className="w-full">
          <thead><tr><th className={th}>Empresa</th><th className={th}>Slug</th><th className={th}>Estado</th><th className={th} /></tr></thead>
          <tbody className="divide-y">
            {companies.data?.map((c) => (
              <tr key={c.id}>
                <td className={td}><span className="font-medium text-gray-900">{c.name}</span></td>
                <td className={td}>{c.slug}</td>
                <td className={td}>{c.active ? <Badge color="green">Activa</Badge> : <Badge color="gray">Inactiva</Badge>}</td>
                <td className={`${td} space-x-2 text-right`}>
                  <Button size="sm" onClick={() => enter(c)}>Administrar</Button>
                  <Button size="sm" variant="secondary" onClick={() => toggle.mutate(c)}>{c.active ? 'Desactivar' : 'Activar'}</Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
      <CreateCompany open={creating} onClose={() => setCreating(false)} />
    </div>
  )
}

function CreateCompany({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [f, setF] = useState({ name: '', slug: '', timezone: 'America/Santiago', admin_email: '', admin_full_name: '',
    admin_password: '', branch_name: 'Casa matriz', branch_address: '' })
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value })
  const create = useAction(() => post('/platform/companies', {
    name: f.name, slug: f.slug, timezone: f.timezone, admin_email: f.admin_email, admin_full_name: f.admin_full_name,
    admin_password: f.admin_password,
    first_branch: { name: f.branch_name, slug: f.branch_name.toLowerCase().normalize('NFD').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'principal',
      address: f.branch_address || null, hours: DEFAULT_HOURS },
  }), { success: 'Empresa creada', invalidate: [['platform', 'companies']], onSuccess: onClose })
  return (
    <Modal title="Nueva empresa" open={open} onClose={onClose}>
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); create.mutate(undefined) }}>
        <div className="grid grid-cols-2 gap-3">
          <Input label="Nombre" required value={f.name} onChange={set('name')} />
          <Input label="Slug (subdominio)" required pattern="[a-z0-9-]+" value={f.slug} onChange={set('slug')} hint="ej. glow → glow.ayudio.cl" />
        </div>
        <Input label="Zona horaria" value={f.timezone} onChange={set('timezone')} />
        <div className="grid grid-cols-2 gap-3">
          <Input label="Sucursal inicial" value={f.branch_name} onChange={set('branch_name')} />
          <Input label="Dirección" value={f.branch_address} onChange={set('branch_address')} />
        </div>
        <p className="text-xs text-gray-500">Horario inicial: lunes a viernes 09:00–19:00 y sábado 09:00–14:00 (editable luego).</p>
        <h3 className="pt-2 text-sm font-semibold">Administrador de la empresa</h3>
        <div className="grid grid-cols-2 gap-3">
          <Input label="Nombre completo" required value={f.admin_full_name} onChange={set('admin_full_name')} />
          <Input label="Email" type="email" required value={f.admin_email} onChange={set('admin_email')} />
        </div>
        <Input label="Contraseña inicial" type="password" required minLength={10} value={f.admin_password} onChange={set('admin_password')} />
        <div className="flex justify-end gap-2 pt-2">
          <Button variant="secondary" onClick={onClose}>Cancelar</Button>
          <Button type="submit" disabled={create.isPending}>Crear empresa</Button>
        </div>
      </form>
    </Modal>
  )
}
