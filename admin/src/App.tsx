import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import Layout from './Layout'
import { AuthProvider, useAuth } from './lib/auth'
import Agenda from './pages/Agenda'
import Branches from './pages/Branches'
import Clients from './pages/Clients'
import Dashboard from './pages/Dashboard'
import Handoffs from './pages/Handoffs'
import Knowledge from './pages/Knowledge'
import Login from './pages/Login'
import Platform from './pages/Platform'
import Schedule from './pages/Schedule'
import Services from './pages/Services'
import Settings from './pages/Settings'
import Staff from './pages/Staff'
import { Spinner, ToastProvider } from './ui'

function AppRoutes() {
  const { user, company, loading, isPlatform, isCompanyAdmin } = useAuth()
  if (loading) return <Spinner />
  if (!user) return <Login />
  if (isPlatform && !company) {
    return <Routes><Route path="*" element={<Platform />} /></Routes>
  }
  if (!company) return <Spinner />
  return (
    <Routes>
      <Route path="/platform" element={isPlatform ? <Platform /> : <Navigate to="/" />} />
      <Route element={<Layout />}>
        <Route index element={<Dashboard />} />
        <Route path="agenda" element={<Agenda />} />
        <Route path="clients" element={<Clients />} />
        <Route path="handoffs" element={<Handoffs />} />
        <Route path="services" element={<Services />} />
        <Route path="staff" element={<Staff />} />
        <Route path="schedule" element={<Schedule />} />
        <Route path="branches" element={<Branches />} />
        <Route path="knowledge" element={<Knowledge />} />
        <Route path="settings/:tab?" element={isCompanyAdmin ? <Settings /> : <Navigate to="/" />} />
        <Route path="*" element={<Navigate to="/" />} />
      </Route>
    </Routes>
  )
}

export function Providers({ children, client }: { children: React.ReactNode; client?: QueryClient }) {
  const qc = client ?? new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false, staleTime: 15_000 } } })
  return (
    <QueryClientProvider client={qc}>
      <ToastProvider>
        <AuthProvider>{children}</AuthProvider>
      </ToastProvider>
    </QueryClientProvider>
  )
}

export default function App() {
  return (
    <Providers>
      <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <AppRoutes />
      </BrowserRouter>
    </Providers>
  )
}

export { AppRoutes }
