import { withAppBase } from './appBase'

// HTTP deployments may not expose crypto.randomUUID (secure contexts only).
export function randomMonitorId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 15) | 64
  bytes[8] = (bytes[8] & 63) | 128
  const hex = Array.from(bytes, value => value.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

let enabled: Promise<boolean> | undefined
function telemetryEnabled() {
  if (!enabled) enabled = fetch(withAppBase('/api/v1/telemetry/enabled'), {credentials: 'omit', cache: 'no-store'})
    .then(async response => response.ok && Boolean((await response.json()).enabled))
    .catch(() => false)
  return enabled
}

export async function recordPageView(page: string) {
  if (document.visibilityState === 'hidden' || !await telemetryEnabled()) return
  try {
    const day = new Date().toISOString().slice(0, 10)
    const stored = localStorage.getItem('genova:visitor-day')
    let visitor = stored?.startsWith(`${day}:`) ? stored.slice(11) : ''
    if (!visitor) {
      visitor = randomMonitorId()
      localStorage.setItem('genova:visitor-day', `${day}:${visitor}`)
    }
    // Only route templates and a rotating opaque ID. No query strings, user IDs or tokens.
    void fetch(withAppBase('/api/v1/telemetry/page-view'), {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({page, visitor}), keepalive: true, credentials: 'omit',
    }).catch(() => {})
  } catch { /* Optional telemetry must never interrupt navigation. */ }
}
