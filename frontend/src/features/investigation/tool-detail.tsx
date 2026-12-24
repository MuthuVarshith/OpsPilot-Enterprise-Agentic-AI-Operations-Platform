import { useState } from 'react'
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Arguments, Json, ModeTag, StatusTag } from '@/components/common'
import { Select } from '@/components/ui/form'
import { duration, formatClock, label, metricName, metricValue } from '@/lib/utils'
import type { ToolRun } from '@/types/api'

type Point = { timestamp: string } & Record<string, number | string>

export function MetricChart({ points }: { points: Point[] }) {
  const names = Object.keys(points[0] ?? {}).filter((k) => typeof points[0]?.[k] === 'number')
  const change = (k: string) => {
    const values = points.map((p) => Number(p[k]))
    return (Math.max(...values) - Math.min(...values)) / (Math.max(...values.map(Math.abs)) || 1)
  }
  const [metric, setMetric] = useState(() => (['error_rate_percent', 'cpu_percent', 'unauthorized_rate_percent'].find((k) => names.includes(k) && change(k) > 0.5) ?? names[0] ?? ''))
  if (!names.length) return null
  return (
    <div className="grid gap-2">
      <Select aria-label="Metric" value={metric} onChange={(e) => setMetric(e.target.value)} className="w-auto justify-self-start">
        {names.map((n) => <option key={n} value={n}>{metricName(n)}</option>)}
      </Select>
      <div className="h-44" role="img" aria-label={`${metricName(metric)} from ${metricValue(metric, Number(points[0]?.[metric]))} to ${metricValue(metric, Number(points.at(-1)?.[metric]))}`}>
        <ResponsiveContainer>
          <LineChart data={points} margin={{ top: 6, right: 8, left: 0, bottom: 0 }}>
            <CartesianGrid stroke="var(--border)" vertical={false} />
            <XAxis dataKey="timestamp" tickFormatter={(t: string) => new Date(t).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })} minTickGap={50} tick={{ fill: 'var(--muted-foreground)', fontSize: 12 }} stroke="var(--border)" />
            <YAxis width={44} tick={{ fill: 'var(--muted-foreground)', fontSize: 12 }} axisLine={false} tickLine={false} />
            <Tooltip labelFormatter={(t) => formatClock(String(t))} formatter={(v) => [metricValue(metric, Number(v)), metricName(metric)]}
              contentStyle={{ background: 'var(--surface)', border: '1px solid var(--border)', color: 'var(--foreground)' }} itemStyle={{ color: 'var(--foreground)' }} />
            <Line type="linear" dataKey={metric} stroke="var(--chart-1)" strokeWidth={2} dot={false} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  )
}

export function ToolDetail({ tool }: { tool: ToolRun }) {
  const points = tool.tool === 'query_metrics' && Array.isArray(tool.output?.points) ? (tool.output.points as Point[]) : []
  return (
    <article className="grid gap-3" aria-label={`Result ${tool.ref}`}>
      <div className="flex flex-wrap items-center gap-2">
        <h3>{tool.ref} {label(tool.tool)}</h3>
        <StatusTag status={tool.status} />
        {tool.mode && <ModeTag mode={tool.mode} />}
      </div>
      <p className="text-sm text-muted-foreground">
        {formatClock(tool.started_at)}{tool.duration_ms != null && `, took ${duration(tool.duration_ms)}`}{tool.attempts > 1 && `, ${tool.attempts} attempts`}{tool.adapter && `, from the ${tool.adapter} adapter`}
      </p>
      {tool.error && <p className="bg-critical-soft px-3 py-2 text-sm text-critical">{tool.error}</p>}
      <section className="grid gap-1.5"><h4 className="text-sm font-medium">What was asked</h4><Arguments value={tool.arguments} /></section>
      {points.length > 1 && <MetricChart key={tool.id} points={points} />}
      {tool.output && <section className="grid gap-1.5"><h4 className="text-sm font-medium">What came back</h4><Json value={tool.output} /></section>}
    </article>
  )
}
