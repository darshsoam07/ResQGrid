import React, { useEffect, useState } from 'react'
import { AlertTriangle } from 'lucide-react'
import { listAlerts } from '../lib/api'

export default function AlertBanner() {
  const [alerts, setAlerts] = useState([])

  useEffect(() => {
    let es
    const load = async () => {
      try {
        setAlerts(await listAlerts())
      } catch {}
    }
    load()
    const iv = setInterval(load, 10000)
    try {
      es = new EventSource('/api/v1/alerts/stream')
      const onAlert = (ev) => {
        try {
          const incoming = JSON.parse(ev.data)
          if (incoming && incoming.id) {
            setAlerts((prev) => [incoming, ...prev.filter((item) => item.id !== incoming.id)])
            return
          }
        } catch {}
        load()
      }
      es.addEventListener('alert', onAlert)
      es.onmessage = onAlert
    } catch {}
    return () => {
      clearInterval(iv)
      if (es) es.close()
    }
  }, [])

  if (!alerts.length) return null

  const a = alerts[0]

  return (
    <div className="bg-signal text-white">
      <div className="mx-auto flex max-w-app items-center justify-center gap-2 px-6 py-3 text-center text-sm">
        <AlertTriangle size={18} strokeWidth={1.75} className="shrink-0" />
        <span>
          <span className="font-medium">{a.title}</span>: {a.message}{' '}
          <span className="font-mono text-xs tabular-nums">
            ({alerts.length} active alerts)
          </span>
        </span>
      </div>
    </div>
  )
}
