// Offline-first SOS queue backed by IndexedDB.
// Queued reports survive tab/browser closes. Every queued report carries a
// UUID Idempotency-Key that is sent as a header on sync, so retries after a
// flaky reconnect can never create duplicate SOS rows on the server.
// The old localStorage key is kept as a constant for reference/migration.
import { idb } from './idb.js'

export const QUEUE_KEY = 'resqgrid_sos_queue'
export const MAX_RETRY_ATTEMPTS = 5
const PERMANENT_STATUSES = new Set([400, 404, 409, 422])
const STORE = 'sos_queue'
const SHELTER_STORE = 'shelters_cache'

function uuid() {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) return crypto.randomUUID()
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0
    const v = c === 'x' ? r : (r & 0x3) | 0x8
    return v.toString(16)
  })
}

export function newIdempotencyKey() {
  return uuid()
}

// One-time migration of any legacy localStorage queue into IndexedDB.
let migrated = false
async function migrateLegacy() {
  if (migrated) return
  migrated = true
  try {
    const raw = localStorage.getItem(QUEUE_KEY)
    if (!raw) return
    const items = JSON.parse(raw)
    for (const item of items) {
      await idb.put(STORE, {
        ...item,
        local_id: item.local_id || uuid(),
        idempotency_key: item.idempotency_key || uuid(),
        sync_status: 'queued',
        queued_at: item.queued_at || new Date().toISOString(),
      })
    }
    localStorage.removeItem(QUEUE_KEY)
  } catch {}
}

export async function getQueue() {
  await migrateLegacy()
  const items = await idb.getAll(STORE)
  return items.sort((a, b) => String(a.queued_at).localeCompare(String(b.queued_at)))
}

export async function enqueue(item) {
  await migrateLegacy()
  const record = {
    ...item,
    local_id: uuid(),
    idempotency_key: item.idempotency_key || newIdempotencyKey(),
    sync_status: 'queued',
    attempts: item.attempts || 0,
    last_error: null,
    next_retry_at: null,
    queued_at: new Date().toISOString(),
  }
  await idb.put(STORE, record)
  registerBackgroundSync()
  return record
}

export async function clearQueue() {
  await idb.clear(STORE)
}

export async function dequeueAll() {
  const q = await getQueue()
  await clearQueue()
  return q
}

async function setStatus(record, status) {
  await idb.put(STORE, { ...record, sync_status: status })
}

export async function syncQueue(createFn, onUpdate, { ignoreBackoff = false } = {}) {
  const q = await getQueue()
  if (!q.length) return { synced: 0, remaining: 0 }
  let synced = 0
  const now = Date.now()
  for (const item of q) {
    if (item.sync_status === 'failed') continue
    if (!ignoreBackoff && item.next_retry_at && now < item.next_retry_at) continue
    await setStatus(item, 'syncing')
    if (onUpdate) onUpdate()
    try {
      const {
        local_id,
        sync_status,
        queued_at,
        idempotency_key,
        attempts: _attempts,
        last_error: _lastError,
        next_retry_at: _nextRetry,
        ...payload
      } = item
      await createFn(payload, { idempotencyKey: idempotency_key })
      await idb.delete(STORE, item.local_id)
      synced++
    } catch (err) {
      const status = err && typeof err.status === 'number' ? err.status : null
      const attempts = (item.attempts || 0) + 1
      const lastError = (err && err.message) || 'Sync failed'
      const isPermanent = status !== null && PERMANENT_STATUSES.has(status)
      if (isPermanent || attempts >= MAX_RETRY_ATTEMPTS) {
        await idb.put(STORE, {
          ...item,
          sync_status: 'failed',
          attempts,
          last_error: lastError,
          next_retry_at: null,
        })
      } else {
        const backoffMs = Math.min(1000 * 2 ** (attempts - 1), 30000)
        await idb.put(STORE, {
          ...item,
          sync_status: 'queued',
          attempts,
          last_error: lastError,
          next_retry_at: Date.now() + backoffMs,
        })
      }
    }
    if (onUpdate) onUpdate()
  }
  const remaining = (await getQueue()).length
  return { synced, remaining }
}

export async function retryFailedItem(localId, createFn, onUpdate) {
  const q = await getQueue()
  const target = q.find((item) => item.local_id === localId)
  if (!target) return { synced: 0, remaining: q.length }
  await idb.put(STORE, {
    ...target,
    sync_status: 'queued',
    attempts: 0,
    last_error: null,
    next_retry_at: null,
  })
  if (onUpdate) onUpdate()
  return syncQueue(createFn, onUpdate, { ignoreBackoff: true })
}

export async function retryAllFailed(createFn, onUpdate) {
  const q = await getQueue()
  for (const item of q) {
    if (item.sync_status === 'failed') {
      await idb.put(STORE, {
        ...item,
        sync_status: 'queued',
        attempts: 0,
        last_error: null,
        next_retry_at: null,
      })
    }
  }
  if (onUpdate) onUpdate()
  return syncQueue(createFn, onUpdate, { ignoreBackoff: true })
}

export function registerBackgroundSync() {
  if (typeof navigator !== 'undefined' && 'serviceWorker' in navigator && typeof window !== 'undefined' && 'SyncManager' in window) {
    navigator.serviceWorker.ready
      .then((reg) => reg.sync.register('resqgrid-sos-sync'))
      .catch(() => {})
  }
}

export function setupAutoSync(createFn, onUpdate) {
  const handler = () => syncQueue(createFn, onUpdate)
  window.addEventListener('online', handler)
  const id = setInterval(() => {
    if (navigator.onLine) syncQueue(createFn, onUpdate)
  }, 15000)
  return () => {
    window.removeEventListener('online', handler)
    clearInterval(id)
  }
}

// --- Offline shelter cache (for offline map viewing) ---

export async function cacheShelters(shelters) {
  await idb.clear(SHELTER_STORE)
  for (const s of shelters || []) {
    await idb.put(SHELTER_STORE, s)
  }
}

export async function getCachedShelters() {
  return idb.getAll(SHELTER_STORE)
}
