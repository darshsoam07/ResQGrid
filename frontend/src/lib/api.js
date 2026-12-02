const BASE = import.meta.env.VITE_API_BASE || ''

export async function apiFetch(path, opts = {}) {
  const res = await fetch(`${BASE}${path}`, {
    headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
    ...opts,
  })
  if (!res.ok) throw new Error(`API ${res.status}`)
  if (res.status === 204) return null
  return res.json()
}

export const createSOS = (data) =>
  apiFetch('/api/v1/sos', { method: 'POST', body: JSON.stringify(data) })

export const listSOS = () => apiFetch('/api/v1/sos')

export const listShelters = () => apiFetch('/api/v1/shelters')

export const listAlerts = () => apiFetch('/api/v1/alerts')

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

export const updateSOSStatus = (id, status) =>
  apiFetch(`/api/v1/sos/${id}/status`, {
    method: 'PATCH',
    body: JSON.stringify({ status }),
  })
