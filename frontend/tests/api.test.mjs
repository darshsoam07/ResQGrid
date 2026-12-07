import assert from 'node:assert/strict'
import test from 'node:test'

function installBrowserEnv({ withWebLocks = true } = {}) {
  const storage = new Map()
  const channels = new Map()
  const windowListeners = new Map()
  const locks = new Map()

  const localStorage = {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: (k) => storage.delete(k),
  }

  class MockBroadcastChannel {
    constructor(name) {
      this.name = name
      this.onmessage = null
      if (!channels.has(name)) channels.set(name, new Set())
      channels.get(name).add(this)
    }
    postMessage(data) {
      for (const peer of channels.get(this.name) || []) {
        if (peer !== this && typeof peer.onmessage === 'function') {
          peer.onmessage({ data })
        }
      }
    }
    close() {
      const set = channels.get(this.name)
      if (set) set.delete(this)
    }
  }

  const windowObj = {
    addEventListener(type, fn) {
      if (!windowListeners.has(type)) windowListeners.set(type, new Set())
      windowListeners.get(type).add(fn)
    },
    removeEventListener(type, fn) {
      windowListeners.get(type)?.delete(fn)
    },
    dispatchEvent(evt) {
      for (const fn of windowListeners.get(evt.type) || []) fn(evt)
    },
  }

  const navigatorObj = withWebLocks
    ? {
        locks: {
          async request(name, fn) {
            const prev = locks.get(name) || Promise.resolve()
            let release
            const next = new Promise((r) => {
              release = r
            })
            locks.set(name, prev.then(() => next))
            await prev
            try {
              return await fn()
            } finally {
              release()
            }
          },
        },
      }
    : {}

  globalThis.localStorage = localStorage
  globalThis.BroadcastChannel = MockBroadcastChannel
  globalThis.window = windowObj
  globalThis.CustomEvent = class CustomEvent {
    constructor(type) {
      this.type = type
    }
  }
  Object.defineProperty(globalThis, 'navigator', {
    value: navigatorObj,
    configurable: true,
  })

  return { storage, channels, BroadcastChannel: MockBroadcastChannel }
}

function jsonResponse(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    async json() {
      return body
    },
  }
}

test('concurrent 401s trigger a single refresh call and retry each request once', async () => {
  installBrowserEnv({ withWebLocks: true })
  const api = await import(`../src/lib/api.js?t=${Date.now()}-${Math.random()}`)
  api.storeTokens({
    access_token: 'access-old',
    refresh_token: 'refresh-1',
    user: { id: 'u1', email: 'resp@resqgrid.local', role: 'RESPONDER' },
  })

  let refreshCount = 0
  const dataCalls = []

  globalThis.fetch = async (url, opts = {}) => {
    if (url === '/api/v1/auth/refresh') {
      refreshCount += 1
      await new Promise((r) => setTimeout(r, 15))
      return jsonResponse(200, {
        access_token: 'access-new',
        refresh_token: 'refresh-2',
        token_type: 'bearer',
        expires_in: 1800,
      })
    }
    dataCalls.push({ url, auth: opts.headers?.Authorization })
    if (opts.headers?.Authorization === 'Bearer access-old') {
      return jsonResponse(401, { error: { code: 'token_expired', message: 'Token expired' } })
    }
    return jsonResponse(200, { ok: true, url })
  }

  const results = await Promise.all([api.listSOS(), api.getTelemetry(), api.fetchMe()])
  assert.equal(refreshCount, 1)
  assert.equal(results.length, 3)
  assert.equal(dataCalls.filter((c) => c.auth === 'Bearer access-old').length, 3)
  assert.equal(dataCalls.filter((c) => c.auth === 'Bearer access-new').length, 3)
  assert.equal(api.getAccessToken(), 'access-new')
  assert.equal(api.getRefreshToken(), 'refresh-2')
  api.closeAuthChannel()
})

test('retry after refresh retries at most once (no refresh loop)', async () => {
  installBrowserEnv({ withWebLocks: true })
  const api = await import(`../src/lib/api.js?t=${Date.now()}-${Math.random()}`)
  api.storeTokens({ access_token: 'access-old', refresh_token: 'refresh-1' })

  let refreshCount = 0
  let endpointCalls = 0
  globalThis.fetch = async (url) => {
    if (url === '/api/v1/auth/refresh') {
      refreshCount += 1
      return jsonResponse(200, { access_token: 'access-new', refresh_token: 'refresh-2' })
    }
    endpointCalls += 1
    return jsonResponse(401, { error: { code: 'unauthorized', message: 'Still rejected' } })
  }

  await assert.rejects(() => api.listSOS(), (err) => err.status === 401)
  assert.equal(refreshCount, 1)
  assert.equal(endpointCalls, 2) // initial attempt + 1 retry
  api.closeAuthChannel()
})

test('failed refresh clears both stored tokens and broadcasts session_revoked without raw tokens', async () => {
  const { BroadcastChannel } = installBrowserEnv({ withWebLocks: true })
  const api = await import(`../src/lib/api.js?t=${Date.now()}-${Math.random()}`)
  api.storeTokens({
    access_token: 'access-secret-value',
    refresh_token: 'refresh-secret-value',
    user: { id: 'u1' },
  })

  const observer = new BroadcastChannel('resqgrid_auth')
  const messages = []
  observer.onmessage = (e) => messages.push(e.data)

  globalThis.fetch = async (url) => {
    if (url === '/api/v1/auth/refresh') {
      return jsonResponse(401, { error: { code: 'token_reused', message: 'Revoked' } })
    }
    return jsonResponse(401, { error: { code: 'token_expired', message: 'Expired' } })
  }

  await assert.rejects(() => api.listSOS(), (err) => err.status === 401)
  assert.equal(api.getAccessToken(), null)
  assert.equal(api.getRefreshToken(), null)
  assert.equal(api.getStoredUser(), null)
  assert.deepEqual(messages, [{ type: 'session_revoked' }])
  assert.ok(!JSON.stringify(messages).includes('secret-value'))
  observer.close()
  api.closeAuthChannel()
})

test('two independent tab module instances coordinate via Web Locks and reuse rotated tokens', async () => {
  installBrowserEnv({ withWebLocks: true })
  const tab1 = await import(`../src/lib/api.js?tab=1-${Date.now()}`)
  const tab2 = await import(`../src/lib/api.js?tab=2-${Date.now()}`)

  tab1.storeTokens({ access_token: 'a1', refresh_token: 'r1', user: { id: 'u1' } })

  let refreshCalls = 0
  globalThis.fetch = async (url, opts = {}) => {
    if (url === '/api/v1/auth/refresh') {
      refreshCalls += 1
      await new Promise((r) => setTimeout(r, 20))
      return jsonResponse(200, { access_token: 'a2', refresh_token: 'r2' })
    }
    if (opts.headers?.Authorization === 'Bearer a1') {
      return jsonResponse(401, { error: { code: 'token_expired', message: 'Expired' } })
    }
    assert.equal(opts.headers?.Authorization, 'Bearer a2')
    return jsonResponse(200, { ok: true })
  }

  const [rTab1, rTab2] = await Promise.all([tab1.listSOS(), tab2.getTelemetry()])
  assert.equal(refreshCalls, 1)
  assert.equal(rTab1.ok, true)
  assert.equal(rTab2.ok, true)
  assert.equal(tab2.getRefreshToken(), 'r2')
  tab1.closeAuthChannel()
  tab2.closeAuthChannel()
})

test('unsupported browser without Web Locks fails closed without calling refresh', async () => {
  installBrowserEnv({ withWebLocks: false })
  const api = await import(`../src/lib/api.js?noweblocks=${Date.now()}`)
  api.storeTokens({ access_token: 'a1', refresh_token: 'r1', user: { id: 'u1' } })

  let refreshCalls = 0
  globalThis.fetch = async (url) => {
    if (url === '/api/v1/auth/refresh') refreshCalls += 1
    return jsonResponse(401, { error: { code: 'token_expired', message: 'Expired' } })
  }

  await assert.rejects(() => api.listSOS(), (err) => err.status === 401)
  assert.equal(refreshCalls, 0)
  assert.equal(api.getAccessToken(), null)
  assert.equal(api.getRefreshToken(), null)
  api.closeAuthChannel()
})

test('logout calls backend endpoint, clears credentials, and notifies other tabs safely', async () => {
  const { BroadcastChannel } = installBrowserEnv({ withWebLocks: true })
  const tab1 = await import(`../src/lib/api.js?out1=${Date.now()}`)
  const tab2 = await import(`../src/lib/api.js?out2=${Date.now()}`)
  tab1.storeTokens({ access_token: 'a1', refresh_token: 'r1', user: { id: 'u1' } })

  let clearedNotified = false
  window.addEventListener('resqgrid-auth-cleared', () => {
    clearedNotified = true
  })

  const observer = new BroadcastChannel('resqgrid_auth')
  const events = []
  observer.onmessage = (e) => events.push(e.data)

  let logoutPayload = null
  let logoutAuth = null
  globalThis.fetch = async (url, opts = {}) => {
    if (url === '/api/v1/auth/logout') {
      logoutAuth = opts.headers?.Authorization
      logoutPayload = JSON.parse(opts.body)
      return jsonResponse(200, { status: 'logged_out' })
    }
    throw new Error('Unexpected fetch ' + url)
  }

  await tab1.logout()
  assert.equal(logoutAuth, 'Bearer a1')
  assert.deepEqual(logoutPayload, { refresh_token: 'r1' })
  assert.equal(tab1.getAccessToken(), null)
  assert.equal(tab1.getRefreshToken(), null)
  assert.equal(tab2.getAccessToken(), null)
  assert.equal(clearedNotified, true)
  assert.deepEqual(events, [{ type: 'logout' }])

  observer.close()
  tab1.closeAuthChannel()
  tab2.closeAuthChannel()
})
