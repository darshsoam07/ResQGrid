import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import test from 'node:test'

// Minimal in-memory IndexedDB shim for Node test environment
const storeMap = new Map()
const shelterMap = new Map()

globalThis.window = {
  addEventListener() {},
  removeEventListener() {},
}
Object.defineProperty(globalThis, 'navigator', {
  value: { onLine: true },
  configurable: true,
})
globalThis.localStorage = {
  getItem() {
    return null
  },
  removeItem() {},
}

// Intercept idb module by providing global indexedDB before importing offlineQueue?
// Instead, test offlineQueue against a mock indexedDB implementation.
function createFakeIndexedDB() {
  const stores = {
    sos_queue: storeMap,
    shelters_cache: shelterMap,
  }
  return {
    open() {
      const req = {}
      queueMicrotask(() => {
        const db = {
          objectStoreNames: { contains: (name) => name in stores },
          createObjectStore() {},
          transaction(storeName) {
            const map = stores[storeName]
            const tx = { oncomplete: null, onerror: null }
            const store = {
              getAll() {
                const r = { result: Array.from(map.values()) }
                queueMicrotask(() => {
                  if (r.onsuccess) r.onsuccess({ target: r })
                  if (tx.oncomplete) tx.oncomplete()
                })
                return r
              },
              put(val) {
                map.set(val.local_id || val.id, val)
                const r = { result: val }
                queueMicrotask(() => {
                  if (r.onsuccess) r.onsuccess({ target: r })
                  if (tx.oncomplete) tx.oncomplete()
                })
                return r
              },
              delete(key) {
                map.delete(key)
                const r = {}
                queueMicrotask(() => {
                  if (r.onsuccess) r.onsuccess({ target: r })
                  if (tx.oncomplete) tx.oncomplete()
                })
                return r
              },
              clear() {
                map.clear()
                const r = {}
                queueMicrotask(() => {
                  if (r.onsuccess) r.onsuccess({ target: r })
                  if (tx.oncomplete) tx.oncomplete()
                })
                return r
              },
            }
            return {
              objectStore: () => store,
              set oncomplete(fn) {
                tx.oncomplete = fn
              },
              set onerror(fn) {
                tx.onerror = fn
              },
            }
          },
        }
        req.result = db
        if (req.onupgradeneeded) req.onupgradeneeded({ target: req })
        if (req.onsuccess) req.onsuccess({ target: req })
      })
      return req
    },
  }
}

globalThis.indexedDB = createFakeIndexedDB()

const offlineQueue = await import('../src/lib/offlineQueue.js')

test('enqueue preserves pre-generated idempotency_key across sync retries', async () => {
  storeMap.clear()
  const key = offlineQueue.newIdempotencyKey()
  const rec = await offlineQueue.enqueue({
    latitude: 20.5,
    longitude: 78.9,
    category: 'Flood',
    headcount: 2,
    idempotency_key: key,
  })
  assert.equal(rec.idempotency_key, key)
  assert.equal(rec.sync_status, 'queued')

  const seenKeys = []
  let calls = 0
  const createFn = async (_payload, opts) => {
    seenKeys.push(opts.idempotencyKey)
    calls += 1
    if (calls === 1) {
      const err = new Error('Server unavailable')
      err.status = 503
      throw err
    }
    return { id: 'sos-1' }
  }

  const first = await offlineQueue.syncQueue(createFn, null, { ignoreBackoff: true })
  assert.equal(first.synced, 0)
  assert.equal(first.remaining, 1)

  const qMid = await offlineQueue.getQueue()
  assert.equal(qMid[0].sync_status, 'queued')
  assert.equal(qMid[0].attempts, 1)
  assert.ok(qMid[0].next_retry_at > Date.now())

  const second = await offlineQueue.syncQueue(createFn, null, { ignoreBackoff: true })
  assert.equal(second.synced, 1)
  assert.equal(second.remaining, 0)
  assert.deepEqual(seenKeys, [key, key])
})

test('permanent 422 error transitions item to failed and manual retry resets it', async () => {
  storeMap.clear()
  await offlineQueue.enqueue({
    latitude: 20.5,
    longitude: 78.9,
    category: 'Medical',
    headcount: 1,
  })

  const res = await offlineQueue.syncQueue(async () => {
    const err = new Error('Validation failed')
    err.status = 422
    throw err
  })
  assert.equal(res.synced, 0)
  assert.equal(res.remaining, 1)

  const q = await offlineQueue.getQueue()
  assert.equal(q[0].sync_status, 'failed')
  assert.equal(q[0].last_error, 'Validation failed')

  // Subsequent automatic syncQueue skips failed item
  let called = 0
  await offlineQueue.syncQueue(async () => {
    called += 1
  })
  assert.equal(called, 0)

  // Manual retry succeeds and removes item
  const retryRes = await offlineQueue.retryFailedItem(q[0].local_id, async () => ({ id: 'ok' }))
  assert.equal(retryRes.synced, 1)
  assert.equal(retryRes.remaining, 0)
})

test('transient failures exhaust MAX_RETRY_ATTEMPTS and dead-letter to failed', async () => {
  storeMap.clear()
  await offlineQueue.enqueue({
    latitude: 20.5,
    longitude: 78.9,
    category: 'Fire',
    headcount: 3,
  })

  for (let i = 0; i < offlineQueue.MAX_RETRY_ATTEMPTS; i++) {
    await offlineQueue.syncQueue(
      async () => {
        const err = new Error('Gateway timeout')
        err.status = 504
        throw err
      },
      null,
      { ignoreBackoff: true },
    )
  }

  const q = await offlineQueue.getQueue()
  assert.equal(q[0].sync_status, 'failed')
  assert.equal(q[0].attempts, offlineQueue.MAX_RETRY_ATTEMPTS)
})

test('service worker uses SKIP_WAITING message and vite build injects cache version', () => {
  const swSource = fs.readFileSync(path.resolve(process.cwd(), 'public/sw.js'), 'utf8')
  assert.match(swSource, /CACHE\s*=\s*'resqgrid-__RESQGRID_SW_VERSION__'/)
  assert.match(swSource, /SKIP_WAITING/)
  assert.doesNotMatch(swSource, /\.then\(\(\)\s*=>\s*self\.skipWaiting\(\)\)/)

  const distSwPath = path.resolve(process.cwd(), 'dist/sw.js')
  if (fs.existsSync(distSwPath)) {
    const distSw = fs.readFileSync(distSwPath, 'utf8')
    assert.doesNotMatch(distSw, /__RESQGRID_SW_VERSION__/)
  }
})
