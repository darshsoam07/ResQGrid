import React, { useEffect, useState } from 'react'
import { getTelemetry, simulateSurge } from '../lib/api'

export default function TelemetryPanel() {
  const [data, setData] = useState(null)
  const [result, setResult] = useState('')

  const load = async () => {
    try {
      setData(await getTelemetry())
    } catch (e) {
      setResult('Telemetry unavailable: ' + e.message)
    }
  }

  useEffect(() => {
    load()
    const iv = setInterval(load, 5000)
    return () => clearInterval(iv)
  }, [])

  const surge = async () => {
    const r = await simulateSurge({ virtual_users: 500, duration_s: 10 })
    setResult(JSON.stringify(r))
    load()
  }

  if (!data) {
    return (
      <div className="mx-auto max-w-app px-6 py-8 text-sm text-ink-secondary">
        Loading telemetry…
      </div>
    )
  }

  const stats = [
    ['Pods', data.pod_count],
    ['p95 Latency ms', data.p95_latency_ms],
    ['Queue Depth', data.queue_depth],
    ['Uptime s', data.uptime_s],
  ]

  return (
    <div className="mx-auto max-w-app px-6 py-8">
      <h2 className="text-[28px] font-medium leading-tight">System Health</h2>

      <div className="mt-6 grid grid-cols-2 gap-4 md:grid-cols-4">
        {stats.map(([label, val]) => (
          <div
            key={label}
            className="rounded-card border border-ink-hairline bg-ink-card p-5 shadow-card"
          >
            <p className="text-[13px] text-ink-secondary">{label}</p>
            <p className="mt-2 font-mono text-[32px] font-medium leading-none tabular-nums">
              {val}
            </p>
          </div>
        ))}
      </div>

      <p className="mt-4 flex flex-wrap items-center gap-2 text-sm text-ink-secondary">
        <span>DB:</span>
        <span
          aria-hidden="true"
          className={`inline-block h-2 w-2 rounded-full ${
            data.postgres_healthy ? 'bg-positive' : 'bg-negative'
          }`}
        />
        <span>{data.postgres_healthy ? 'Healthy' : 'Down'}</span>
        <span aria-hidden="true" className="text-ink-muted">
          ·
        </span>
        <span>
          Redis: <span className="font-mono text-[13px]">{data.redis_mode}</span>
        </span>
        <span aria-hidden="true" className="text-ink-muted">
          ·
        </span>
        <span>
          Status: <span className="font-mono text-[13px]">{data.status}</span>
        </span>
        <span aria-hidden="true" className="text-ink-muted">
          ·
        </span>
        <span>
          Broadcast: <span className="font-mono text-[13px]">{data.broadcast_mode}</span>
        </span>
      </p>

      <button
        onClick={surge}
        className="mt-6 rounded-control bg-ink-primary px-6 py-3 font-medium text-white transition-colors duration-150 ease-out hover:bg-night-step"
      >
        Simulate Traffic Surge
      </button>

      {result && (
        <pre className="mt-4 overflow-auto rounded-card border border-ink-hairline bg-ink-raised p-4 font-mono text-xs tabular-nums text-ink-secondary">
          {result}
        </pre>
      )}
    </div>
  )
}
