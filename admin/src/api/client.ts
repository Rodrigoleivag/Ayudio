/** HTTP client for core-service's admin API. */
const BASE = (import.meta.env.VITE_CORE_API_URL as string | undefined) ?? 'http://localhost:8001'
const TOKEN_KEY = 'ayudio_admin_token'
const COMPANY_KEY = 'ayudio_company_id' // platform admins choose a company to manage

export class ApiError extends Error {
  constructor(public status: number, message: string, public code?: string, public details?: unknown) {
    super(message)
  }
}

export const session = {
  get token() { return localStorage.getItem(TOKEN_KEY) },
  set token(v: string | null) { v ? localStorage.setItem(TOKEN_KEY, v) : localStorage.removeItem(TOKEN_KEY) },
  get companyId() { return localStorage.getItem(COMPANY_KEY) },
  set companyId(v: string | null) { v ? localStorage.setItem(COMPANY_KEY, v) : localStorage.removeItem(COMPANY_KEY) },
  clear() { this.token = null; this.companyId = null },
}

let onUnauthorized: () => void = () => {}
export function setUnauthorizedHandler(fn: () => void) { onUnauthorized = fn }

function messageFrom(body: unknown, status: number): { message: string; code?: string; details?: unknown } {
  if (body && typeof body === 'object') {
    const b = body as Record<string, unknown>
    if (typeof b.message === 'string') return { message: b.message, code: b.error as string, details: b.details }
    if (typeof b.detail === 'string') return { message: b.detail }
    if (Array.isArray(b.detail)) {
      const first = b.detail[0] as { msg?: string; loc?: unknown[] }
      const field = first?.loc?.slice(1).join('.')
      return { message: `Dato inválido${field ? ` (${field})` : ''}: ${first?.msg ?? ''}`, code: 'validation_error' }
    }
  }
  return { message: `Error ${status}` }
}

export type Query = Record<string, string | number | boolean | null | undefined>

export async function api<T = unknown>(
  method: string, path: string, opts: { body?: unknown; query?: Query; form?: FormData } = {},
): Promise<T> {
  const url = new URL(BASE + path)
  for (const [k, v] of Object.entries(opts.query ?? {})) {
    if (v !== undefined && v !== null && v !== '') url.searchParams.set(k, String(v))
  }
  const headers: Record<string, string> = {}
  if (session.token) headers.Authorization = `Bearer ${session.token}`
  if (session.companyId) headers['X-Company-Id'] = session.companyId
  let body: BodyInit | undefined
  if (opts.form) body = opts.form
  else if (opts.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(opts.body)
  }
  const res = await fetch(url.toString(), { method, headers, body })
  if (res.status === 204) return undefined as T
  const data = await res.json().catch(() => null)
  if (!res.ok) {
    if (res.status === 401 && session.token) onUnauthorized()
    const m = messageFrom(data, res.status)
    throw new ApiError(res.status, m.message, m.code, m.details)
  }
  return data as T
}

export const get = <T,>(path: string, query?: Query) => api<T>('GET', path, { query })
export const post = <T,>(path: string, body?: unknown) => api<T>('POST', path, { body })
export const patch = <T,>(path: string, body?: unknown) => api<T>('PATCH', path, { body })
export const put = <T,>(path: string, body?: unknown) => api<T>('PUT', path, { body })
export const del = <T,>(path: string) => api<T>('DELETE', path)
