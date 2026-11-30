import { vi } from 'vitest'

type Handler = (req: { url: URL; body: unknown; headers: Record<string, string> }) => unknown | Promise<unknown>
export interface Call { method: string; path: string; query: Record<string, string>; body: unknown; headers: Record<string, string> }

/** Tiny fetch mock: routes by "METHOD /path" (path params as :x), records every call. */
export function mockApi(routes: Record<string, Handler | object>) {
  const calls: Call[] = []
  const table = Object.entries(routes).map(([key, h]) => {
    const [method, pattern] = key.split(' ')
    const re = new RegExp('^' + pattern.replace(/:[a-z_]+/gi, '[^/]+') + '$')
    return { method, re, h }
  })
  const fetchMock = vi.fn(async (input: string, init: RequestInit = {}) => {
    const url = new URL(input)
    const method = (init.method ?? 'GET').toUpperCase()
    const headers = (init.headers ?? {}) as Record<string, string>
    let body: unknown = init.body
    if (typeof init.body === 'string') body = JSON.parse(init.body)
    calls.push({ method, path: url.pathname, query: Object.fromEntries(url.searchParams), body, headers })
    const route = table.find((r) => r.method === method && r.re.test(url.pathname))
    if (!route) return new Response(JSON.stringify({ detail: `no mock for ${method} ${url.pathname}` }), { status: 404 })
    const out = typeof route.h === 'function' ? await (route.h as Handler)({ url, body, headers }) : route.h
    if (out instanceof Response) return out
    if (out === undefined) return new Response(null, { status: 204 })
    return new Response(JSON.stringify(out), { status: 200, headers: { 'Content-Type': 'application/json' } })
  })
  globalThis.fetch = fetchMock as unknown as typeof fetch
  return {
    calls,
    find: (method: string, path: string) => calls.filter((c) => c.method === method && c.path === path),
  }
}

export const error = (status: number, body: object) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
