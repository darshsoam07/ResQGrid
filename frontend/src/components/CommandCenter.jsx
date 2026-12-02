import React, { useEffect, useState } from 'react'
import { listSOS, updateSOSStatus, broadcastAlert } from '../lib/api'

const SEVERITY_ORDER = { critical: 0, high: 1, medium: 2, low: 3 }

const SEVERITY_DOT = {
  critical: 'bg-signal',
  high: 'bg-warning',
  medium: 'bg-info',
  low: 'bg-positive',
}

const inputClass =
  'w-full rounded-control border border-ink-hairline bg-ink-card px-3 py-2 text-sm text-ink-primary transition-colors duration-150 ease-out focus:border-ink-secondary focus:outline-none'

const actionButtonClass =
  'rounded-control px-3 py-2 text-[13px] transition-colors duration-150 ease-out'

export default function CommandCenter() {
  const [feed, setFeed] = useState([])
  const [form, setForm] = useState({
    title: '',
    message: '',
    category: 'Flood',
    severity: 'high',
    radius_km: 10,
    latitude: 20.59,
    longitude: 78.96,
    region: 'central',
  })

  const load = async () => {
    try {
      const d = await listSOS()
      setFeed(
        [...d].sort(
          (a, b) => SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity],
        ),
      )
    } catch {}
  }

  useEffect(() => {
    load()
    const iv = setInterval(load, 5000)
    let ws
    try {
      ws = new WebSocket(
        `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/alerts`,
      )
      ws.onmessage = load
    } catch {}
    return () => {
      clearInterval(iv)
      if (ws) ws.close()
    }
  }, [])

  const act = async (id, s) => {
    await updateSOSStatus(id, s)
    load()
  }

  const send = async (e) => {
    e.preventDefault()
    await broadcastAlert(form)
    alert('Broadcast sent')
  }

  return (
    <div className="mx-auto max-w-app px-6 py-8">
      <h2 className="text-[28px] font-medium leading-tight">Command Center</h2>

      <div className="mt-6 grid gap-6 md:grid-cols-2">
        <div className="flex flex-col gap-3">
          {feed.map((t) => (
            <div
              key={t.id}
              className="flex items-start justify-between gap-4 rounded-card border border-ink-hairline bg-ink-card p-5 shadow-card"
            >
              <div>
                <p className="flex items-center gap-2 text-[15px]">
                  <span
                    aria-hidden="true"
                    className={`inline-block h-2 w-2 shrink-0 rounded-full ${
                      SEVERITY_DOT[t.severity] || 'bg-ink-muted'
                    }`}
                  />
                  <span className="font-medium">{t.category}</span>
                  <span className="text-ink-secondary">{t.severity}</span>
                  <span className="font-mono tabular-nums text-ink-secondary">
                    {t.headcount} people
                  </span>
                </p>
                <p className="mt-2 font-mono text-xs tabular-nums text-ink-muted">
                  {t.latitude}, {t.longitude} · {t.status}
                </p>
              </div>
              <div className="flex shrink-0 flex-col gap-2">
                <button
                  onClick={() => act(t.id, 'acknowledged')}
                  className={`${actionButtonClass} border border-ink-hairline bg-ink-raised text-ink-primary hover:bg-ink-card`}
                >
                  Ack
                </button>
                <button
                  onClick={() => act(t.id, 'dispatched')}
                  className={`${actionButtonClass} bg-ink-primary font-medium text-white hover:bg-night-step`}
                >
                  Dispatch
                </button>
                <button
                  onClick={() => act(t.id, 'resolved')}
                  className={`${actionButtonClass} flex items-center gap-2 border border-ink-hairline bg-ink-raised text-ink-primary hover:bg-ink-card`}
                >
                  <span
                    aria-hidden="true"
                    className="inline-block h-2 w-2 rounded-full bg-positive"
                  />
                  Resolve
                </button>
              </div>
            </div>
          ))}
        </div>

        <form
          onSubmit={send}
          className="flex h-fit flex-col gap-3 rounded-panel border border-ink-hairline bg-ink-card p-6 shadow-card"
        >
          <h3 className="text-[15px] font-medium">Broadcast Geo-fenced Alert</h3>
          <input
            placeholder="Title"
            className={inputClass}
            value={form.title}
            onChange={(e) => setForm({ ...form, title: e.target.value })}
          />
          <textarea
            placeholder="Message"
            className={inputClass}
            value={form.message}
            onChange={(e) => setForm({ ...form, message: e.target.value })}
          />
          <label className="text-[13px] text-ink-secondary" htmlFor="radius-km">
            Radius km
          </label>
          <input
            id="radius-km"
            type="number"
            className={`${inputClass} font-mono tabular-nums`}
            value={form.radius_km}
            onChange={(e) =>
              setForm({ ...form, radius_km: parseFloat(e.target.value) })
            }
          />
          <button
            className="w-full rounded-control bg-ink-primary py-2 font-medium text-white transition-colors duration-150 ease-out hover:bg-night-step"
          >
            Broadcast
          </button>
        </form>
      </div>
    </div>
  )
}
