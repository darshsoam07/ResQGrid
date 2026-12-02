const BASE = import.meta.env.VITE_API_BASE || ''

const ACCESS_KEY = 'resqgrid_access_token'
const REFRESH_KEY = 'resqgrid_refresh_token'
const USER_KEY = 'resqgrid_user'

export function getAccessToken() {
  try {
    return localStorage.getItem(ACCESS_KEY)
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

async function tryRefresh() {
  let refreshToken = null
  try {
    refreshToken = localStorage.getItem(REFRESH_KEY)
  } catch {}
  if (!refreshToken) return false
  try {
    const res = await fetch(`${BASE}/api/v1/auth/refresh`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: refreshToken }),
    })
    if (!res.ok) return false
    storeTokens(await res.json())
    return true
  } catch {
    return false
  }
}

export async function apiFetch(path, opts = {}) {
  let res = await rawFetch(path, opts)
  if (res.status === 401 && !opts.skipAuth && !path.startsWith('/api/v1/auth/')) {
    // Transparent refresh: one retry with the new access token.
    if (await tryRefresh()) {
      res = await rawFetch(path, opts)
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

// --- Auth ---

export const login = async (email, password) => {
  const data = await apiFetch('/api/v1/auth/login', {
    method: 'POST',
    body: JSON.stringify({ email, password }),
    skipAuth: true,
  })
  storeTokens(data)
  return data
}

export const register = async (payload) => {
  const data = await apiFetch('/api/v1/auth/register', {
    method: 'POST',
    body: JSON.stringify(payload),
    skipAuth: true,
  })
  storeTokens(data)
  return data
}

export const fetchMe = () => apiFetch('/api/v1/auth/me')

export const logout = () => clearTokens()
