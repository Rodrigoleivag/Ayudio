import { NavLink, Outlet, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { get } from './api/client'
import type { Conflict, Handoff } from './api/types'
import { useAuth } from './lib/auth'
import { ROLE_LABEL } from './lib/format'

interface NavItem { to: string; label: string; icon: string; adminOnly?: boolean }

const NAV: NavItem[] = [
  { to: '/', label: 'Inicio', icon: '🏠' },
  { to: '/agenda', label: 'Agenda', icon: '📅' },
  { to: '/clients', label: 'Clientes', icon: '👥' },
  { to: '/handoffs', label: 'Conversaciones', icon: '💬' },
  { to: '/services', label: 'Servicios', icon: '💅' },
  { to: '/staff', label: 'Equipo', icon: '👩‍💼' },
  { to: '/schedule', label: 'Bloqueos y horas extra', icon: '⏱️' },
  { to: '/branches', label: 'Sucursales', icon: '📍' },
  { to: '/knowledge', label: 'Base de conocimiento', icon: '📚' },
  { to: '/settings', label: 'Configuración', icon: '⚙️', adminOnly: true },
]

export default function Layout() {
  const { user, company, logout, isCompanyAdmin, isPlatform, selectCompany } = useAuth()
  const navigate = useNavigate()
  const handoffs = useQuery({ queryKey: ['handoffs', 'open'], queryFn: () => get<Handoff[]>('/admin/handoffs'), refetchInterval: 30_000 })
  const conflicts = useQuery({
    queryKey: ['conflicts', 'open'], queryFn: () => get<Conflict[]>('/admin/knowledge/conflicts'),
    enabled: isCompanyAdmin, refetchInterval: 60_000,
  })
  const counters: Record<string, number> = {
    '/handoffs': handoffs.data?.length ?? 0,
    '/knowledge': conflicts.data?.length ?? 0,
  }
  return (
    <div className="flex min-h-screen">
      <aside className="hidden w-64 flex-shrink-0 flex-col border-r border-gray-200 bg-white md:flex">
        <div className="border-b px-5 py-4">
          <p className="text-xs font-semibold uppercase tracking-wide text-brand-600">Ayudio</p>
          <p className="truncate text-lg font-bold text-gray-900" title={company?.name}>{company?.name}</p>
        </div>
        <nav aria-label="Principal" className="flex-1 space-y-0.5 p-3">
          {NAV.filter((n) => !n.adminOnly || isCompanyAdmin).map((n) => (
            <NavLink key={n.to} to={n.to} end={n.to === '/'}
              className={({ isActive }) => `flex items-center justify-between rounded-lg px-3 py-2 text-sm font-medium ${isActive ? 'bg-brand-50 text-brand-700' : 'text-gray-600 hover:bg-gray-50'}`}>
              <span><span aria-hidden="true" className="mr-2">{n.icon}</span>{n.label}</span>
              {counters[n.to] ? <span className="rounded-full bg-brand-600 px-2 text-xs text-white">{counters[n.to]}</span> : null}
            </NavLink>
          ))}
        </nav>
        <div className="border-t p-4 text-sm">
          <p className="truncate font-medium text-gray-900">{user?.full_name}</p>
          <p className="text-xs text-gray-500">{user ? ROLE_LABEL[user.role] : ''}</p>
          <div className="mt-3 flex flex-wrap gap-3 text-xs">
            {isPlatform && (
              <button type="button" className="text-brand-700 hover:underline"
                onClick={async () => { await selectCompany(null); navigate('/platform') }}>Cambiar empresa</button>
            )}
            <button type="button" className="text-gray-500 hover:underline" onClick={logout}>Cerrar sesión</button>
          </div>
        </div>
      </aside>
      <main className="min-w-0 flex-1 p-4 sm:p-8">
        <Outlet />
      </main>
    </div>
  )
}
