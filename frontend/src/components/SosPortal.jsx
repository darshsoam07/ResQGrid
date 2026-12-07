import React, { useCallback, useEffect, useState } from 'react'
import {
  AlertTriangle,
  Droplets,
  Flame,
  HeartPulse,
  LifeBuoy,
  MapPin,
  Users,
  WifiOff,
} from 'lucide-react'
import { createSOS } from '../lib/api'
import {
  enqueue,
  getQueue,
  newIdempotencyKey,
  retryFailedItem,
  setupAutoSync,
  syncQueue,
} from '../lib/offlineQueue'

const CATS = [
  { name: 'Flood', Icon: Droplets },
  { name: 'Medical', Icon: HeartPulse },
  { name: 'Trapped', Icon: AlertTriangle },
  { name: 'Fire', Icon: Flame },
]

const NEEDS = [
  ['medical', 'Medical'],
  ['food', 'Food'],
  ['power', 'Power'],
]

const STATUS_LABEL = { queued: 'Queued', syncing: 'Syncing', synced: 'Synced', failed: 'Failed' }

const inputClass =
  'w-full rounded-control border border-ink-hairline bg-ink-card px-3 py-2 text-sm text-ink-primary transition-colors duration-150 ease-out focus:border-ink-secondary focus:outline-none'

export default function SosPortal() {
  const [category, setCategory] = useState('Flood')
  const [headcount, setHeadcount] = useState(1)
  const [needs, setNeeds] = useState([])
  const [lat, setLat] = useState(20.5937)
  const [lon, setLon] = useState(78.9629)
  const [queueItems, setQueueItems] = useState([])
  const [lastSynced, setLastSynced] = useState(0)
  const [msg, setMsg] = useState('')
  const [online, setOnline] = useState(navigator.onLine)

  const refreshQueue = useCallback(async () => {
    try {
      setQueueItems(await getQueue())
    } catch {}
  }, [])

  useEffect(() => {
    refreshQueue()
    const up = () => setOnline(true)
    const dn = () => setOnline(false)
    window.addEventListener('online', up)
    window.addEventListener('offline', dn)
    const clean = setupAutoSync(createSOS, refreshQueue)
    const onSwSync = () => syncQueue(createFnSafe, refreshQueue)
    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.addEventListener('message', onSwMessage)
    }
    function onSwMessage(event) {
      if (event.data && event.data.type === 'resqgrid-sync') onSwSync()
    }
    const createFnSafe = createSOS
    const iv = setInterval(refreshQueue, 3000)
    return () => {
      window.removeEventListener('online', up)
      window.removeEventListener('offline', dn)
      if ('serviceWorker' in navigator) {
        navigator.serviceWorker.removeEventListener('message', onSwMessage)
      }
      clean()
      clearInterval(iv)
    }
  }, [refreshQueue])

  const locate = () => {
    if (navigator.geolocation) {
      navigator.geolocation.getCurrentPosition(
        (p) => {
          setLat(p.coords.latitude)
          setLon(p.coords.longitude)
        },
        () => setMsg('Geolocation denied — manual coords used'),
      )
    }
  }

  useEffect(() => {
    locate()
  }, [])

  const toggleNeed = (need) =>
    setNeeds((prev) => (prev.includes(need) ? prev.filter((n) => n !== need) : [...prev, need]))

  const submit = async () => {
    const idempotencyKey = newIdempotencyKey()
    const payload = { latitude: lat, longitude: lon, category, headcount, required_needs: needs }
    if (!navigator.onLine) {
      await enqueue({ ...payload, idempotency_key: idempotencyKey })
      await refreshQueue()
      setMsg('Offline — SOS queued')
      return
    }
    try {
      await createSOS(payload, { idempotencyKey })
      setLastSynced((n) => n + 1)
      setMsg('SOS sent successfully')
    } catch (err) {
      if (err && typeof err.status === 'number' && err.status >= 400 && err.status < 500 && err.status !== 408 && err.status !== 429) {
        setMsg(err.message || 'SOS submission failed')
        return
      }
      await enqueue({ ...payload, idempotency_key: idempotencyKey })
      await refreshQueue()
      setMsg('Network failed — SOS queued for sync')
    }
  }

  return (
    <div className="mx-auto w-full max-w-xl px-6 py-8">
      <h2 className="text-[28px] font-medium leading-tight">Citizen SOS Portal</h2>

      {!online && (
        <div className="mt-4 flex items-center gap-2 rounded-control border border-ink-hairline bg-ink-raised px-3 py-2 text-sm text-ink-secondary">
          <WifiOff size={18} strokeWidth={1.75} className="shrink-0 text-ink-muted" />
          <span>
            Offline — queue:{' '}
            <span className="font-mono tabular-nums">{queueItems.length}</span>
          </span>
        </div>
      )}

      <div className="my-6 grid grid-cols-2 gap-2">
        {CATS.map(({ name, Icon }) => (
          <button
            key={name}
            onClick={() => setCategory(name)}
            className={`flex flex-col items-center gap-2 rounded-card border p-4 text-sm transition-colors duration-150 ease-out ${
              category === name
                ? 'border-ink-primary bg-ink-primary font-medium text-white'
                : 'border-ink-hairline bg-ink-card text-ink-secondary hover:bg-ink-raised'
            }`}
          >
            <Icon
              size={18}
              strokeWidth={1.75}
              className={category === name ? 'text-white' : 'text-ink-muted'}
            />
            {name}
          </button>
        ))}
      </div>

      <div className="my-4 flex items-center gap-3">
        <span className="flex items-center gap-2 text-sm text-ink-secondary">
          <Users size={18} strokeWidth={1.75} className="text-ink-muted" />
          Headcount
        </span>
        <button
          onClick={() => setHeadcount(Math.max(1, headcount - 1))}
          className="rounded-control border border-ink-hairline bg-ink-card px-3 py-2 text-sm transition-colors duration-150 ease-out hover:bg-ink-raised"
        >
          -
        </button>
        <span className="min-w-8 text-center font-mono text-[15px] tabular-nums">
          {headcount}
        </span>
        <button
          onClick={() => setHeadcount(headcount + 1)}
          className="rounded-control border border-ink-hairline bg-ink-card px-3 py-2 text-sm transition-colors duration-150 ease-out hover:bg-ink-raised"
        >
          +
        </button>
      </div>

      <div className="my-4 flex flex-wrap items-center gap-2">
        <span className="text-sm text-ink-secondary">Needs</span>
        {NEEDS.map(([value, label]) => (
          <button
            key={value}
            onClick={() => toggleNeed(value)}
            aria-pressed={needs.includes(value)}
            className={`rounded-control border px-3 py-2 text-[13px] transition-colors duration-150 ease-out ${
              needs.includes(value)
                ? 'border-ink-primary bg-ink-primary font-medium text-white'
                : 'border-ink-hairline bg-ink-card text-ink-secondary hover:bg-ink-raised'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      <div className="flex gap-2">
        <input
          type="number"
          value={lat}
          onChange={(e) => setLat(parseFloat(e.target.value))}
          className={`${inputClass} font-mono tabular-nums`}
        />
        <input
          type="number"
          value={lon}
          onChange={(e) => setLon(parseFloat(e.target.value))}
          className={`${inputClass} font-mono tabular-nums`}
        />
        <button
          onClick={locate}
          aria-label="Use my location"
          className="shrink-0 rounded-control border border-ink-hairline bg-ink-card px-3 text-ink-secondary transition-colors duration-150 ease-out hover:bg-ink-raised"
        >
          <MapPin size={18} strokeWidth={1.75} />
        </button>
      </div>

      <button
        onClick={submit}
        className="mt-6 flex w-full items-center justify-center gap-2 rounded-control bg-signal py-4 text-[17px] font-medium text-white transition-colors duration-150 ease-out hover:bg-signal-hover"
      >
        <LifeBuoy size={18} strokeWidth={1.75} />
        Send SOS
      </button>

      {msg && <p className="mt-3 text-center text-sm text-ink-secondary">{msg}</p>}

      {(queueItems.length > 0 || lastSynced > 0) && (
        <div className="mt-4 flex flex-col gap-2">
          {lastSynced > 0 && (
            <p className="flex items-center justify-between rounded-control border border-ink-hairline bg-ink-card px-3 py-2 text-[13px] text-ink-secondary">
              <span>Direct SOS submissions</span>
              <span className="flex items-center gap-2 font-mono text-xs tabular-nums">
                <span aria-hidden="true" className="inline-block h-2 w-2 rounded-full bg-positive" />
                {STATUS_LABEL.synced} · {lastSynced}
              </span>
            </p>
          )}
          {queueItems.map((item) => (
            <div
              key={item.local_id}
              className="flex flex-col gap-1 rounded-control border border-ink-hairline bg-ink-card px-3 py-2 text-[13px] text-ink-secondary"
            >
              <div className="flex items-center justify-between gap-2">
                <span>
                  {item.category} ·{' '}
                  <span className="font-mono text-xs tabular-nums">
                    {Number(item.latitude).toFixed(4)}, {Number(item.longitude).toFixed(4)}
                  </span>
                </span>
                <span className="flex items-center gap-2 font-mono text-xs tabular-nums">
                  <span
                    aria-hidden="true"
                    className={`inline-block h-2 w-2 rounded-full ${
                      item.sync_status === 'failed'
                        ? 'bg-signal'
                        : item.sync_status === 'syncing'
                          ? 'bg-warning'
                          : 'bg-ink-muted'
                    }`}
                  />
                  {STATUS_LABEL[item.sync_status] || 'Queued'}
                  {item.attempts > 0 && item.sync_status !== 'failed' ? ` (${item.attempts})` : ''}
                  {item.sync_status === 'failed' && (
                    <button
                      type="button"
                      onClick={() => retryFailedItem(item.local_id, createSOS, refreshQueue)}
                      className="rounded border border-ink-hairline px-1.5 py-0.5 text-[11px] text-ink-primary hover:border-ink-secondary"
                    >
                      Retry
                    </button>
                  )}
                </span>
              </div>
              {item.sync_status === 'failed' && item.last_error && (
                <p className="text-[11px] text-signal">{item.last_error}</p>
              )}
            </div>
          ))}
        </div>
      )}

      <p className="mt-2 font-mono text-xs tabular-nums text-ink-muted">
        Queued offline: {queueItems.length}
      </p>
    </div>
  )
}
