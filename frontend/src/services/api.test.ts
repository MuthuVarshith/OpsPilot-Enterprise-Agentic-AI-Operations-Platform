import { beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, errorText, query } from './api'

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
const session = { access_token: 'new', expires_in: 900, user: { id: '1', permissions: [] } }
const expired = () => json({ error: { code: 'unauthenticated', message: 'Sign in again' } }, 401)
let calls: [string, RequestInit][]

function server(handler: (path: string, init: RequestInit) => Response) {
  calls = []
  vi.stubGlobal('fetch', vi.fn(async (path: string, init: RequestInit) => { calls.push([path, init]); return handler(path, init) }))
}
beforeEach(() => vi.stubGlobal('navigator', { ...navigator, locks: undefined }))

it('refreshes once when several requests find the token expired, then repeats them', async () => {
  server((path, init) => path.endsWith('/refresh') ? json(session) : (init.headers as Record<string, string>).Authorization === 'Bearer new' ? json({ path }) : expired())
  const results = await Promise.all([api.get('/a'), api.get('/b'), api.get('/c')])
  expect(results).toHaveLength(3)
  expect(calls.filter(([p]) => p.endsWith('/refresh'))).toHaveLength(1)
})

it('signs out when the refresh is refused', async () => {
  server(() => expired())
  const seen: unknown[] = []
  const stop = api.subscribe((s) => seen.push(s))
  await expect(api.get('/a')).rejects.toMatchObject({ status: 401 })
  expect(seen).toEqual([null])
  expect(api.token).toBeNull()
  stop()
})

it('reports a server that cannot be reached in plain words', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
  await expect(api.get('/a')).rejects.toThrow('The server cannot be reached')
})

it('names the fields that were wrong', () => {
  expect(errorText(new ApiError(422, 'invalid', 'Invalid input', [{ field: 'title', message: 'too short' }]))).toBe('title: too short')
})

it('builds query strings without empty values', () => {
  expect(query({ q: 'a b', status: ['open', 'closed'], service: '', limit: 5, x: null })).toBe('?q=a+b&status=open&status=closed&limit=5')
})
