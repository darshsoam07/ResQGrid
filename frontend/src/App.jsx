import React, { useEffect, useState } from 'react'
import SosPortal from './components/SosPortal.jsx'
import CommandCenter from './components/CommandCenter.jsx'
import TelemetryPanel from './components/TelemetryPanel.jsx'
import AlertBanner from './components/AlertBanner.jsx'
import DisasterMap from './components/DisasterMap.jsx'
import { listAlerts, listShelters, listSOS } from './lib/api'
import { cacheShelters, getCachedShelters } from './lib/offlineQueue'

const TABS = [
  ['sos', 'Citizen SOS'],
  ['command', 'Command Center'],
  ['health', 'System Health'],
]

export default function App() {
  const [tab, setTab] = useState('sos')
  const [shelters, setShelters] = useState([])
  const [sos, setSos] = useState([])
  const [alerts, setAlerts] = useState([])
  const [online, setOnline] = useState(navigator.onLine)

  useEffect(() => {
    const up = () => setOnline(true)
    const dn = () => setOnline(false)
    window.addEventListener('online', up)
    window.addEventListener('offline', dn)
    return () => {
      window.removeEventListener('online', up)
      window.removeEventListener('offline', dn)
    }
  }, [])

  useEffect(() => {
    ;(async () => {
      try {
        const data = await listShelters()
        setShelters(data)
        cacheShelters(data).catch(() => {})
      } catch {
        // Offline: fall back to the IndexedDB shelter cache for the map.
        try {
          const cached = await getCachedShelters()
          if (cached.length) setShelters(cached)
        } catch {}
      }
      try {
        setSos(await listSOS())
      } catch {}
      try {
        setAlerts(await listAlerts())
      } catch {}
    })()
  }, [tab])

  return (
    <div className="min-h-screen bg-ink-page">
      <header className="bg-night text-night-text">
        <div className="mx-auto flex max-w-app flex-wrap items-center justify-between gap-4 px-6 py-4">
          <div className="flex items-center gap-4">
            <h1 className="text-[17px] font-medium leading-none">ResQGrid</h1>
            <span className="flex items-center gap-2 text-[13px] text-night-secondary">
              <span
                aria-hidden="true"
                className={`inline-block h-2 w-2 rounded-full ${online ? 'bg-positive' : 'bg-negative'}`}
              />
              {online ? 'Online' : 'Offline'}
            </span>
            <span className="hidden font-mono text-xs tabular-nums text-night-muted sm:inline">
              20.5937 N · 78.9629 E
            </span>
          </div>
          <nav className="flex gap-2">
            {TABS.map(([key, label]) => (
              <button
                key={key}
                onClick={() => setTab(key)}
                className={`rounded-control px-3 py-2 text-sm transition-colors duration-150 ease-out ${
                  tab === key
                    ? 'bg-night-text font-medium text-night'
                    : 'text-night-secondary hover:bg-night-step hover:text-night-text'
                }`}
              >
                {label}
              </button>
            ))}
          </nav>
        </div>
      </header>

      <AlertBanner />

      {tab === 'sos' && (
        <>
          <SosPortal />
          <div className="mx-auto max-w-app px-6 pb-8">
            <DisasterMap shelters={shelters} sosList={sos} alerts={alerts} />
          </div>
        </>
      )}

      {tab === 'command' && (
        <>
          <CommandCenter />
          <div className="mx-auto max-w-app px-6 pb-8">
            <DisasterMap shelters={shelters} sosList={sos} alerts={alerts} />
          </div>
        </>
      )}

      {tab === 'health' && <TelemetryPanel />}
    </div>
  )
}
