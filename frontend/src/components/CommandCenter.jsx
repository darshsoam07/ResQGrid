import React, { useCallback, useEffect, useRef, useState } from 'react'
import { LogIn, LogOut } from 'lucide-react'
import {
  assignUnit,
  broadcastAlert,
  currentAccessToken,
  fetchMe,
  getRecommendations,
  getStoredUser,
  listAlerts,
  listAudit,
  listSOS,
  login,
  logout,
  updateSOSStatus,
} from '../lib/api'

const SEVERITY_ORDER = { critical: 0, high: 1, medium: 2, low: 3 }

const SEVERITY_DOT = {
  critical: 'bg-signal',
  high: 'bg-warning',
  medium: 'bg-info',
  low: 'bg-positive',
}

const PAGE_SIZE = 20

const inputClass =
  'w-full rounded-control border border-ink-hairline bg-ink-card px-3 py-2 text-sm text-ink-primary transition-colors duration-150 ease-out focus:border-ink-secondary focus:outline-none'

const actionButtonClass =
  'rounded-control px-3 py-2 text-[13px] transition-colors duration-150 ease-out'

function errorText(e) {
  if (!e) return ''
  const base = e.message || 'Request failed'
  return e.requestId ? `${base} (request ${e.requestId})` : base
}

export default function CommandCenter() {
  const [feed, setFeed] = useState([])
  const [user, setUser] = useState(getStoredUser())
  const [credentials, setCredentials] = useState({ email: '', password: '' })
  const [severityFilter, setSeverityFilter] = useState('')
  const [statusFilter, setStatusFilter] = useState('')
  const [page, setPage] = useState(0)
  const [hasNext, setHasNext] = useState(false)
  const [error, setError] = useState('')
  const [units, setUnits] = useState({})
  const [recs, setRecs] = useState({})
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
  const [auditLogs, setAuditLogs] = useState([])
  const [auditEntity, setAuditEntity] = useState('')
  const lastAlertIdRef = useRef(null)

  const loadAudit = useCallback(async () => {
    if (!user || (user.role !== 'RESPONDER' && user.role !== 'ADMIN')) {
      setAuditLogs([])
      return
    }
    try {
      const params = { limit: 15 }
      if (auditEntity) params.entity = auditEntity
      setAuditLogs(await listAudit(params))
    } catch {}
  }, [user, auditEntity])

  useEffect(() => {
    loadAudit()
  }, [loadAudit])

  const load = useCallback(async () => {
    try {
      const params = { limit: PAGE_SIZE, offset: page * PAGE_SIZE }
      if (severityFilter) params.severity = severityFilter
      if (statusFilter) params.status = statusFilter
      const d = await listSOS(params)
      setFeed(
        [...d].sort((a, b) => SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity]),
      )
      setHasNext(d.length === PAGE_SIZE)
      setError('')
    } catch (e) {
      setError(errorText(e))
    }
  }, [page, severityFilter, statusFilter])

  useEffect(() => {
    load()
    const iv = setInterval(load, 5000)
    return () => clearInterval(iv)
  }, [load, loadAudit, user?.id])

  // Resilient WebSocket: exponential backoff reconnect (1s doubling to a
  // 30s cap) and, on reconnect, a ?since= catch-up so alerts broadcast
  // during the drop are not missed.
  useEffect(() => {
    let ws
    let timer
    let attempt = 0
    let closed = false

    const catchUp = async () => {
      try {
        const params = lastAlertIdRef.current ? { since: lastAlertIdRef.current } : {}
        const alerts = await listAlerts(params)
        if (alerts.length) {
          lastAlertIdRef.current = alerts[0].id
          load()
        }
      } catch {}
    }

    const connect = () => {
      if (closed) return
      try {
        const token = currentAccessToken()
        const qs = token ? `?scope=responder&token=${encodeURIComponent(token)}` : ''
        ws = new WebSocket(
          `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/alerts${qs}`,
        )
        ws.onopen = () => {
          const wasReconnect = attempt > 0
          attempt = 0
          if (wasReconnect) catchUp()
        }
        ws.onmessage = (event) => {
          try {
            const data = JSON.parse(event.data)
            if (data.type === 'ping') {
              ws.send('pong')
              return
            }
            if (data.type === 'alert' && data.id) lastAlertIdRef.current = data.id
          } catch {}
          load()
          loadAudit()
        }
        ws.onclose = () => {
          if (closed) return
          attempt += 1
          const delay = Math.min(1000 * 2 ** (attempt - 1), 30000)
          timer = setTimeout(connect, delay)
        }
        ws.onerror = () => {
          try {
            ws.close()
          } catch {}
        }
      } catch {
        attempt += 1
        timer = setTimeout(connect, Math.min(1000 * 2 ** (attempt - 1), 30000))
      }
    }
    connect()
    return () => {
      closed = true
      clearTimeout(timer)
      if (ws) ws.close()
    }
  }, [load, loadAudit, user?.id])

  useEffect(() => {
    if (user) {
      fetchMe()
        .then(setUser)
        .catch(() => {})
    }
    const onCleared = () => setUser(null)
    window.addEventListener('resqgrid-auth-cleared', onCleared)
    return () => window.removeEventListener('resqgrid-auth-cleared', onCleared)
  }, [])

  const signIn = async (e) => {
    e.preventDefault()
    try {
      const data = await login(credentials.email, credentials.password)
      setUser(data.user)
      setError('')
      load()
    } catch (err) {
      setError(errorText(err))
    }
  }

  const signOut = () => {
    logout()
    setUser(null)
  }

  const act = async (id, s) => {
    try {
      await updateSOSStatus(id, s)
      setError('')
      load()
    } catch (e) {
      setError(errorText(e))
    }
  }

  const assign = async (id) => {
    const unit = (units[id] || '').trim()
    if (!unit) return
    try {
      await assignUnit(id, unit)
      setError('')
      load()
    } catch (e) {
      setError(errorText(e))
    }
  }

  const showRecs = async (id) => {
    try {
      const data = await getRecommendations(id)
      setRecs((prev) => ({ ...prev, [id]: data }))
      setError('')
    } catch (e) {
      setError(errorText(e))
    }
  }

  const send = async (e) => {
    e.preventDefault()
    try {
      await broadcastAlert(form)
      setError('')
      setForm({ ...form, title: '', message: '' })
    } catch (err) {
      setError(errorText(err))
    }
  }

  return (
    <div className="mx-auto max-w-app px-6 py-8">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <h2 className="text-[28px] font-medium leading-tight">Command Center</h2>
        {user ? (
          <div className="flex items-center gap-3 text-sm text-ink-secondary">
            <span>
              {user.email} · <span className="font-mono text-[13px]">{user.role}</span>
            </span>
            <button
              onClick={signOut}
              className={`${actionButtonClass} flex items-center gap-2 border border-ink-hairline bg-ink-card text-ink-primary hover:bg-ink-raised`}
            >
              <LogOut size={18} strokeWidth={1.75} />
              Sign out
            </button>
          </div>
        ) : (
          <form onSubmit={signIn} className="flex flex-wrap items-center gap-2">
            <input
              type="email"
              required
              placeholder="Responder email"
              aria-label="Responder email"
              className={`${inputClass} w-52`}
              value={credentials.email}
              onChange={(e) => setCredentials({ ...credentials, email: e.target.value })}
            />
            <input
              type="password"
              required
              placeholder="Password"
              aria-label="Password"
              className={`${inputClass} w-40`}
              value={credentials.password}
              onChange={(e) => setCredentials({ ...credentials, password: e.target.value })}
            />
            <button
              className={`${actionButtonClass} flex items-center gap-2 bg-ink-primary font-medium text-white hover:bg-night-step`}
            >
              <LogIn size={18} strokeWidth={1.75} />
              Sign in
            </button>
          </form>
        )}
      </div>

      {error && (
        <div
          role="alert"
          className="mt-4 rounded-control border border-ink-hairline bg-ink-raised px-3 py-2 text-sm text-ink-primary"
        >
          {error}
        </div>
      )}

      <div className="mt-6 flex flex-wrap items-center gap-2">
        <select
          aria-label="Severity filter"
          className={`${inputClass} w-44`}
          value={severityFilter}
          onChange={(e) => {
            setSeverityFilter(e.target.value)
            setPage(0)
          }}
        >
          <option value="">All severities</option>
          <option value="critical">Critical</option>
          <option value="high">High</option>
          <option value="medium">Medium</option>
          <option value="low">Low</option>
        </select>
        <select
          aria-label="Status filter"
          className={`${inputClass} w-44`}
          value={statusFilter}
          onChange={(e) => {
            setStatusFilter(e.target.value)
            setPage(0)
          }}
        >
          <option value="">All statuses</option>
          <option value="pending">Pending</option>
          <option value="acknowledged">Acknowledged</option>
          <option value="dispatched">Dispatched</option>
          <option value="resolved">Resolved</option>
          <option value="false_alarm">False alarm</option>
        </select>
        <span className="flex items-center gap-2 text-sm text-ink-secondary">
          <button
            onClick={() => setPage((p) => Math.max(0, p - 1))}
            disabled={page === 0}
            className={`${actionButtonClass} border border-ink-hairline bg-ink-card text-ink-primary hover:bg-ink-raised disabled:opacity-50`}
          >
            Previous
          </button>
          <span className="font-mono text-xs tabular-nums">Page {page + 1}</span>
          <button
            onClick={() => setPage((p) => p + 1)}
            disabled={!hasNext}
            className={`${actionButtonClass} border border-ink-hairline bg-ink-card text-ink-primary hover:bg-ink-raised disabled:opacity-50`}
          >
            Next
          </button>
        </span>
      </div>

      <div className="mt-6 grid gap-6 md:grid-cols-2">
        <div className="flex flex-col gap-3">
          {feed.map((t) => (
            <div
              key={t.id}
              className="rounded-card border border-ink-hairline bg-ink-card p-5 shadow-card"
            >
              <div className="flex items-start justify-between gap-4">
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
                    {t.duplicate_count > 0 && (
                      <span className="font-mono text-xs tabular-nums text-ink-muted">
                        {t.duplicate_count + 1} reports
                      </span>
                    )}
                  </p>
                  <p className="mt-2 font-mono text-xs tabular-nums text-ink-muted">
                    {t.latitude}, {t.longitude} · {t.status}
                    {t.assigned_unit ? ` · Unit ${t.assigned_unit}` : ''}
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

              <div className="mt-3 flex flex-wrap items-center gap-2">
                <input
                  placeholder="Unit name"
                  aria-label="Unit name"
                  className={`${inputClass} w-36`}
                  value={units[t.id] || ''}
                  onChange={(e) => setUnits({ ...units, [t.id]: e.target.value })}
                />
                <button
                  onClick={() => assign(t.id)}
                  className={`${actionButtonClass} border border-ink-hairline bg-ink-card text-ink-primary hover:bg-ink-raised`}
                >
                  Assign unit
                </button>
                <button
                  onClick={() => showRecs(t.id)}
                  className={`${actionButtonClass} border border-ink-hairline bg-ink-card text-ink-primary hover:bg-ink-raised`}
                >
                  Shelter matches
                </button>
              </div>

              {recs[t.id] && (
                <div className="mt-3 flex flex-col gap-2">
                  {recs[t.id].length === 0 && (
                    <p className="text-[13px] text-ink-secondary">
                      No shelter with free capacity supports all required needs
                    </p>
                  )}
                  {recs[t.id].map((r) => (
                    <p
                      key={r.shelter_id}
                      className="flex items-center justify-between rounded-control border border-ink-hairline bg-ink-raised px-3 py-2 text-[13px] text-ink-secondary"
                    >
                      <span className="text-ink-primary">{r.name}</span>
                      <span className="font-mono text-xs tabular-nums">
                        {r.distance_km} km · {r.eta_minutes} min · {r.available_capacity} free
                      </span>
                    </p>
                  ))}
                </div>
              )}
            </div>
          ))}
          {feed.length === 0 && (
            <p className="text-sm text-ink-secondary">No SOS reports match the current filters</p>
          )}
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
            onChange={(e) => setForm({ ...form, radius_km: parseFloat(e.target.value) })}
          />
          <button className="w-full rounded-control bg-ink-primary py-2 font-medium text-white transition-colors duration-150 ease-out hover:bg-night-step">
            Broadcast
          </button>
          {!user && (
            <p className="text-[13px] text-ink-muted">
              Sign in as a responder or admin to broadcast when authentication is required
            </p>
          )}
        </form>
      </div>

      {user && (user.role === 'RESPONDER' || user.role === 'ADMIN') && (
        <div className="mt-6 rounded-panel border border-ink-hairline bg-ink-card p-6 shadow-card">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-[15px] font-medium">Audit Trail</h3>
            <div className="flex items-center gap-2">
              <select
                aria-label="Filter audit by entity"
                className={`${inputClass} !w-auto`}
                value={auditEntity}
                onChange={(e) => setAuditEntity(e.target.value)}
              >
                <option value="">All entities</option>
                <option value="sos_ticket">sos_ticket</option>
                <option value="shelter">shelter</option>
                <option value="alert">alert</option>
                <option value="auth">auth</option>
                <option value="auth_session">auth_session</option>
              </select>
              <button
                type="button"
                onClick={loadAudit}
                className={`${actionButtonClass} border border-ink-hairline bg-ink-raised text-ink-primary hover:border-ink-secondary`}
              >
                Refresh
              </button>
            </div>
          </div>
          {auditLogs.length === 0 ? (
            <p className="text-sm text-ink-secondary">No audit events recorded yet.</p>
          ) : (
            <div className="flex flex-col divide-y divide-ink-hairline text-xs">
              {auditLogs.map((entry) => (
                <div key={entry.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                  <div>
                    <span className="font-mono font-medium text-ink-primary">{entry.action}</span>{' '}
                    <span className="text-ink-secondary">
                      ({entry.entity}
                      {entry.entity_id ? ` · ${entry.entity_id.slice(0, 8)}` : ''})
                    </span>{' '}
                    <span className="text-ink-muted">by {entry.actor}</span>
                  </div>
                  <span className="font-mono tabular-nums text-ink-muted">
                    {entry.created_at ? new Date(entry.created_at).toLocaleTimeString() : ''}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
