const BASE = (import.meta.env && import.meta.env.VITE_API_BASE) || ''

const ACCESS_KEY = 'resqgrid_access_token'
const REFRESH_KEY = 'resqgrid_refresh_token'
const USER_KEY = 'resqgrid_user'
const REFRESH_LOCK_NAME = 'resqgrid_token_refresh'
const AUTH_CHANNEL_NAME = 'resqgrid_auth'

let refreshPromise = null
let authChannel = null

function notifyAuthCleared() {
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    try {
      window.dispatchEvent(new CustomEvent('resqgrid-auth-cleared'))
    } catch {}
  }
}

function getAuthChannel() {
  if (authChannel) return authChannel
  if (typeof BroadcastChannel === 'undefined') return null
  try {
    authChannel = new BroadcastChannel(AUTH_CHANNEL_NAME)
    authChannel.onmessage = (event) => {
      const type = event && event.data ? event.data.type : null
      if (type === 'logout' || type === 'session_revoked') {
        clearTokens()
        notifyAuthCleared()
      }
    }
  } catch {
    authChannel = null
  }
  return authChannel
}

function broadcastAuthEvent(type) {
  const ch = getAuthChannel()
  if (!ch) return
  try {
    // Only non-sensitive event names are broadcast; never raw JWTs or refresh tokens.
    ch.postMessage({ type })
  } catch {}
}

export function closeAuthChannel() {
  if (authChannel) {
    try {
      authChannel.close()
    } catch {}
    authChannel = null
  }
}

export function getAccessToken() {
  try {
    return localStorage.getItem(ACCESS_KEY)
  } catch {
    return null
  }
}

export function getRefreshToken() {
  try {
    return localStorage.getItem(REFRESH_KEY)
  } catch {
    return null
  }
}

export function getStoredUser() {
  try {
    return JSON.parse(localStorage.getItem(USER_KEY) || 'null')
  } catch {
    return null
  }
}

export function storeTokens({ access_token, refresh_token, user }) {
  try {
    if (access_token) localStorage.setItem(ACCESS_KEY, access_token)
    if (refresh_token) localStorage.setItem(REFRESH_KEY, refresh_token)
    if (user) localStorage.setItem(USER_KEY, JSON.stringify(user))
  } catch {}
}

export function clearTokens() {
  try {
    localStorage.removeItem(ACCESS_KEY)
    localStorage.removeItem(REFRESH_KEY)
    localStorage.removeItem(USER_KEY)
  } catch {}
}

export class ApiError extends Error {
  constructor(status, body) {
    const err = body && body.error ? body.error : null
    super(err ? err.message : `API ${status}`)
    this.status = status
    this.code = err ? err.code : 'http_error'
    this.requestId = err ? err.request_id : null
    this.details = err ? err.details : null
  }
}

async function rawFetch(path, opts = {}) {
  const headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) }
  const token = getAccessToken()
  if (token && !opts.skipAuth) headers.Authorization = `Bearer ${token}`
  return fetch(`${BASE}${path}`, { ...opts, headers })
}

async function executeRefreshUnderWebLock(initialRefresh) {
  const locks = typeof navigator !== 'undefined' ? navigator.locks : null
  if (!locks || typeof locks.request !== 'function') {
    // Fail-closed fallback when Web Locks API is unavailable: never fire an
    // uncoordinated refresh that could trigger cross-tab reuse revocation.
    clearTokens()
    broadcastAuthEvent('session_revoked')
    notifyAuthCleared()
    return false
  }

  return locks.request(REFRESH_LOCK_NAME, async () => {
    const latestRefresh = getRefreshToken()
    const latestAccess = getAccessToken()
    if (!latestRefresh) {
      clearTokens()
      notifyAuthCleared()
      return false
    }
    if (latestRefresh !== initialRefresh && latestAccess) {
      // Another tab completed rotation while we waited for the lock.
      return true
    }

    try {
      const res = await fetch(`${BASE}/api/v1/auth/refresh`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: latestRefresh }),
      })
      if (!res.ok) {
        clearTokens()
        broadcastAuthEvent('session_revoked')
        notifyAuthCleared()
        return false
      }
      storeTokens(await res.json())
      broadcastAuthEvent('refresh_completed')
      return true
    } catch {
      clearTokens()
      broadcastAuthEvent('session_revoked')
      notifyAuthCleared()
      return false
    }
  })
}

async function tryRefresh() {
  getAuthChannel()
  if (refreshPromise) return refreshPromise

  refreshPromise = (async () => {
    const initialRefresh = getRefreshToken()
    if (!initialRefresh) {
      clearTokens()
      notifyAuthCleared()
      return false
    }
    return executeRefreshUnderWebLock(initialRefresh)
  })().finally(() => {
    refreshPromise = null
  })

  return refreshPromise
}

export async function apiFetch(path, opts = {}) {
  getAuthChannel()
  let res = await rawFetch(path, opts)
  if (
    res.status === 401 &&
    !opts.skipAuth &&
    !opts._retried &&
    path !== '/api/v1/auth/refresh' &&
    path !== '/api/v1/auth/logout'
  ) {
    // Single-flight transparent refresh: retry the original request at most once.
    if (await tryRefresh()) {
      res = await rawFetch(path, { ...opts, _retried: true })
    }
  }
  if (!res.ok) {
    let body = null
    try {
      body = await res.json()
    } catch {}
    throw new ApiError(res.status, body)
  }
  if (res.status === 204) return null
  return res.json()
}

function qs(params = {}) {
  const entries = Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== '')
  if (!entries.length) return ''
  return `?${entries.map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join('&')}`
}

export const createSOS = (data, opts = {}) =>
  apiFetch('/api/v1/sos', {
    method: 'POST',
    body: JSON.stringify(data),
    headers: opts.idempotencyKey ? { 'Idempotency-Key': opts.idempotencyKey } : {},
  })

export const listSOS = (params) => apiFetch(`/api/v1/sos${qs({ limit: 100, ...params })}`)

export const listShelters = (params) => apiFetch(`/api/v1/shelters${qs({ limit: 100, ...params })}`)

export const listAlerts = (params) => apiFetch(`/api/v1/alerts${qs({ limit: 100, ...params })}`)

export const getTelemetry = () => apiFetch('/api/v1/telemetry')

export const simulateSurge = (body) =>
  apiFetch('/api/v1/telemetry/simulate-surge', {
    method: 'POST',
    body: JSON.stringify(body),
  })

export const broadcastAlert = (data) =>
  apiFetch('/api/v1/alerts/broadcast', {
    method: 'POST',
    body: JSON.stringify(data),
  })

export const updateSOSStatus = (id, status, extra = {}) =>
  apiFetch(`/api/v1/sos/${id}/status`, {
    method: 'PATCH',
    body: JSON.stringify({ status, ...extra }),
  })

export const assignUnit = (id, assignedUnit) =>
  apiFetch(`/api/v1/sos/${id}/assign`, {
    method: 'PATCH',
    body: JSON.stringify({ assigned_unit: assignedUnit }),
  })

export const getRecommendations = (id) => apiFetch(`/api/v1/sos/${id}/recommendations`)

export const updateOccupancy = (id, delta) =>
  apiFetch(`/api/v1/shelters/${id}/occupancy`, {
    method: 'PATCH',
    body: JSON.stringify({ delta }),
  })

export const listAudit = (params = {}) => {
  const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== '' && v != null)).toString()
  return apiFetch(`/api/v1/audit${qs ? `?${qs}` : ''}`)
}

export const currentAccessToken = () => getAccessToken()

// --- Auth ---

export const login = async (email, password) => {
  getAuthChannel()
  const data = await apiFetch('/api/v1/auth/login', {
    method: 'POST',
    body: JSON.stringify({ email, password }),
    skipAuth: true,
  })
  storeTokens(data)
  return data
}

export const register = async (payload) => {
  getAuthChannel()
  const data = await apiFetch('/api/v1/auth/register', {
    method: 'POST',
    body: JSON.stringify(payload),
    skipAuth: true,
  })
  storeTokens(data)
  return data
}

export const fetchMe = () => apiFetch('/api/v1/auth/me')

export const logout = async () => {
  const accessToken = getAccessToken()
  const refreshToken = getRefreshToken()
  clearTokens()
  broadcastAuthEvent('logout')
  notifyAuthCleared()
  if (!accessToken && !refreshToken) return
  try {
    const headers = { 'Content-Type': 'application/json' }
    if (accessToken) headers.Authorization = `Bearer ${accessToken}`
    await fetch(`${BASE}/api/v1/auth/logout`, {
      method: 'POST',
      headers,
      body: JSON.stringify(refreshToken ? { refresh_token: refreshToken } : {}),
    })
  } catch {
    // Local credentials are already cleared; ignore network/expired errors.
  }
}
