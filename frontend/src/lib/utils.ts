import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

const NAMES: Record<string, string> = { infra_agent: 'infrastructure agent', nvidia: 'NVIDIA', run_tests_in_sandbox: 'run tests in the sandbox', update_service_config: 'change service configuration' }

/** "awaiting_approval" becomes "Awaiting approval". */
export function label(value: string | null | undefined): string {
  if (!value) return 'Not set'
  const text = (NAMES[value] ?? value).replaceAll('_', ' ').replace(/\bapi\b/, 'API')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

export function duration(ms: number | null | undefined): string {
  if (ms == null) return 'No data'
  if (ms < 1000) return `${Math.round(ms)} ms`
  const s = ms / 1000
  if (s < 60) return `${s < 10 ? s.toFixed(1) : Math.round(s)} s`
  const m = s / 60
  if (m < 60) return `${Math.floor(m)} min ${Math.round(s % 60)} s`
  const h = m / 60
  return h < 48 ? `${Math.floor(h)} h ${Math.round(m % 60)} min` : `${Math.round(h / 24)} days`
}

const dateTime = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' })
const clock = new Intl.DateTimeFormat(undefined, { timeStyle: 'medium', hourCycle: 'h23' })
const relative = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' })

export const formatDate = (iso: string) => dateTime.format(new Date(iso))
export const formatClock = (iso: string) => clock.format(new Date(iso))

export function ago(iso: string, now = Date.now()): string {
  const seconds = (new Date(iso).getTime() - now) / 1000
  const units: [Intl.RelativeTimeFormatUnit, number][] = [['day', 86400], ['hour', 3600], ['minute', 60]]
  for (const [unit, size] of units) {
    if (Math.abs(seconds) >= size) return relative.format(Math.round(seconds / size), unit)
  }
  return relative.format(Math.round(seconds), 'second')
}

export const percent = (value: number) => `${Math.round(value * 100)}%`

export function argumentsText(args: Record<string, unknown>): string {
  if (args.edits && args.title) return String(args.title)
  return Object.entries(args)
    .filter(([, v]) => v != null)
    .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(', ') : String(v)}`)
    .join(', ')
}

/** The rule engine marks its text with "[mock]". Pages show that as one tag per section instead. */
export const withoutMockPrefix = (text: string) => text.replaceAll('[mock] ', '')

const METRICS: Record<string, [string, string]> = {
  error_rate_percent: ['Error rate', '%'], latency_p95_ms: ['Latency, 95th percentile', 'ms'], cpu_percent: ['CPU', '%'],
  memory_percent: ['Memory', '%'], requests_per_second: ['Requests', '/s'], unauthorized_rate_percent: ['Rejected sign-ins', '%'],
  db_pool_in_use: ['Database connections in use', ''], db_pool_size: ['Database connections allowed', ''], replicas: ['Replicas', ''],
  jwks_cache_age_seconds: ['Signing key cache age', 's'],
}
export const metricName = (key: string) => METRICS[key]?.[0] ?? label(key)
export function metricValue(key: string, value: number | undefined): string {
  if (value === undefined) return 'No data'
  const unit = METRICS[key]?.[1] ?? ''
  const text = value.toLocaleString(undefined, { maximumFractionDigits: value < 10 ? 2 : value < 100 ? 1 : 0 })
  return unit === '%' ? `${text}%` : unit ? `${text} ${unit}` : text
}
