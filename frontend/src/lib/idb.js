// Minimal promise-based IndexedDB wrapper (no external dependency).
const DB_NAME = 'resqgrid-db'
const DB_VERSION = 1

function openDb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION)
    req.onupgradeneeded = () => {
      const db = req.result
      if (!db.objectStoreNames.contains('sos_queue')) {
        db.createObjectStore('sos_queue', { keyPath: 'local_id' })
      }
      if (!db.objectStoreNames.contains('shelters_cache')) {
        db.createObjectStore('shelters_cache', { keyPath: 'id' })
      }
      if (!db.objectStoreNames.contains('meta')) {
        db.createObjectStore('meta', { keyPath: 'key' })
      }
    }
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}

async function tx(storeName, mode, fn) {
  const db = await openDb()
  return new Promise((resolve, reject) => {
    const transaction = db.transaction(storeName, mode)
    const store = transaction.objectStore(storeName)
    let result
    Promise.resolve(fn(store))
      .then((r) => {
        result = r
      })
      .catch(reject)
    transaction.oncomplete = () => resolve(result)
    transaction.onerror = () => reject(transaction.error)
  })
}

function requestToPromise(req) {
  return new Promise((resolve, reject) => {
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}

export const idb = {
  async getAll(store) {
    const db = await openDb()
    return new Promise((resolve, reject) => {
      const req = db.transaction(store, 'readonly').objectStore(store).getAll()
      req.onsuccess = () => resolve(req.result || [])
      req.onerror = () => reject(req.error)
    })
  },
  async put(store, value) {
    return tx(store, 'readwrite', (s) => requestToPromise(s.put(value)))
  },
  async delete(store, key) {
    return tx(store, 'readwrite', (s) => requestToPromise(s.delete(key)))
  },
  async clear(store) {
    return tx(store, 'readwrite', (s) => requestToPromise(s.clear()))
  },
}
