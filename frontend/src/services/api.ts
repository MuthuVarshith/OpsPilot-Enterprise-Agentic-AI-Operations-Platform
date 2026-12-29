import type { Session } from '@/types/api'

export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string, readonly details?: unknown) {
    super(message)
  }
}

type Listener = (session: Session | null) => void

/**
 * The access token lives in memory only. The refresh token is an HttpOnly cookie that this code cannot read. It works
 * once, so refreshes are shared inside a tab and serialised between tabs.
 */
class ApiClient {
  private session: Session | null = null
  private refreshing: Promise<Session | null> | null = null
  private listeners = new Set<Listener>()

  subscribe(listener: Listener) {
    this.listeners.add(listener)
    return () => void this.listeners.delete(listener)
  }

  private set(session: Session | null) {
    this.session = session
    this.listeners.forEach((l) => l(session))
  }

  get token() {
    return this.session?.access_token ?? null
  }

  async login(email: string, password: string) {
    this.set(await this.send<Session>('POST', '/auth/login', { email, password }))
  }

  async logout() {
    await this.send('POST', '/auth/logout').catch(() => undefined)
    this.set(null)
  }

  refresh(): Promise<Session | null> {
    this.refreshing ??= this.renew().finally(() => (this.refreshing = null))
    return this.refreshing
  }

  private async renew(): Promise<Session | null> {
    const run = async () => {
      try {
        const session = await this.send<Session>('POST', '/auth/refresh')
        this.set(session)
        return session
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) {
          this.set(null)
          return null
        }
        throw error
      }
    }
    return navigator.locks ? await navigator.locks.request('opspilot-refresh', run) : run()
  }

  private async send<T>(method: string, path: string, body?: unknown): Promise<T> {
    const headers: Record<string, string> = {}
    if (this.token) headers.Authorization = `Bearer ${this.token}`
    const form = body instanceof FormData
    if (body !== undefined && !form) headers['Content-Type'] = 'application/json'
    let reply: Response
    try {
      reply = await fetch(`/api/v1${path}`, { method, headers, body: form ? body : body === undefined ? undefined : JSON.stringify(body) })
    } catch {
      throw new ApiError(0, 'offline', 'The server cannot be reached. Check your connection and try again.')
    }
    const text = await reply.text()
    const json = reply.headers.get('content-type')?.includes('json')
    if (reply.ok) return (json && text ? JSON.parse(text) : text) as T
    const error = json ? (JSON.parse(text) as { error?: { code: string; message: string; details?: unknown } }).error : undefined
    throw new ApiError(reply.status, error?.code ?? 'unavailable', error?.message ?? `The server answered with ${reply.status}. Try again in a moment.`, error?.details)
  }

  async request<T>(method: string, path: string, body?: unknown): Promise<T> {
    try {
      return await this.send<T>(method, path, body)
    } catch (error) {
      if (error instanceof ApiError && error.status === 401 && (await this.refresh())) return this.send<T>(method, path, body)
      throw error
    }
  }

  get = <T>(path: string) => this.request<T>('GET', path)
  post = <T>(path: string, body?: unknown) => this.request<T>('POST', path, body)
  patch = <T>(path: string, body: unknown) => this.request<T>('PATCH', path, body)
  put = <T>(path: string, body: unknown) => this.request<T>('PUT', path, body)
  delete = (path: string) => this.request<void>('DELETE', path)
}

export const api = new ApiClient()

export function query(params: Record<string, string | number | string[] | null | undefined>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (Array.isArray(value)) value.forEach((v) => search.append(key, v))
    else if (value !== undefined && value !== null && value !== '') search.set(key, String(value))
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

/** What to tell the person, including which fields were wrong. */
export function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    if (Array.isArray(error.details) && error.details.length) {
      return (error.details as { field: string; message: string }[]).map((d) => `${d.field}: ${d.message}`).join('. ')
    }
    return error.message
  }
  return error instanceof Error ? error.message : 'Something went wrong'
}
