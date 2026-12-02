export const QUEUE_KEY = 'resqgrid_sos_queue'
export function getQueue() { try { return JSON.parse(localStorage.getItem(QUEUE_KEY) || '[]') } catch { return [] } }
export function enqueue(item) { const q = getQueue(); q.push({...item, queued_at: new Date().toISOString()}); localStorage.setItem(QUEUE_KEY, JSON.stringify(q)); return q.length }
export function clearQueue() { localStorage.removeItem(QUEUE_KEY) }
export function dequeueAll() { const q = getQueue(); clearQueue(); return q }
export async function syncQueue(createFn) {
  const q = getQueue(); if (!q.length) return {synced:0}
  let synced=0; const remaining=[]
  for (const item of q) { try { await createFn(item); synced++ } catch { remaining.push(item) } }
  localStorage.setItem(QUEUE_KEY, JSON.stringify(remaining))
  return {synced, remaining: remaining.length}
}
export function setupAutoSync(createFn) {
  const handler = () => syncQueue(createFn)
  window.addEventListener('online', handler)
  const id = setInterval(()=>{ if (navigator.onLine) syncQueue(createFn) }, 15000)
  return () => { window.removeEventListener('online', handler); clearInterval(id) }
}
