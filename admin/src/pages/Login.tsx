import { useState, type FormEvent } from 'react'
import { useAuth } from '../lib/auth'
import { Button, ErrorBox, Input } from '../ui'

export default function Login() {
  const { login } = useAuth()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await login(email, password)
    } catch (err) {
      setError(err)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-gradient-to-br from-brand-50 to-white p-4">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-2xl bg-white p-8 shadow-lg" aria-label="Iniciar sesión">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wide text-brand-600">Ayudio</p>
          <h1 className="text-2xl font-bold text-gray-900">Panel de administración</h1>
        </div>
        <Input label="Email" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} />
        <Input label="Contraseña" type="password" autoComplete="current-password" required value={password}
          onChange={(e) => setPassword(e.target.value)} />
        <ErrorBox error={error} />
        <Button type="submit" className="w-full" disabled={busy}>{busy ? 'Ingresando…' : 'Ingresar'}</Button>
      </form>
    </div>
  )
}
