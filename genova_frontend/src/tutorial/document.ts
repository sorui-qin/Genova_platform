import { withAppBase } from '@/utils/appBase'

const tutorialPath = withAppBase('tutorial')
export const tutorialDocument = window.location.pathname.replace(/\/$/, '').toLowerCase() === tutorialPath.toLowerCase()
export const checkpointKey = 'genova:tutorial:2vt4:v2'
let persistent: Storage | undefined

// Shared components can keep using their ordinary keys, confined to this one document.
function ephemeralStorage(): Storage {
  const entries = new Map<string, string>()
  return {
    get length() { return entries.size },
    clear: () => entries.clear(),
    getItem: key => entries.get(key) ?? null,
    setItem: (key, value) => { entries.set(key, String(value)) },
    key: index => Array.from(entries.keys())[index] ?? null,
    removeItem: key => { entries.delete(key) },
  }
}

if (tutorialDocument) {
  const policy = document.createElement('meta')
  policy.httpEquiv = 'Content-Security-Policy'
  const assets = ['assets/', 'vendor/rdkit/', 'static/file/standalone/']
  if (import.meta.env.DEV) assets.push('src/tutorial/data/v2/')
  const paths = assets.map(path => location.origin + withAppBase(path)).join(' ')
  policy.content = "connect-src blob: data: " + paths + "; form-action 'none'; frame-src " + location.origin + withAppBase('static/file/standalone/')
  document.head.appendChild(policy)

  try { persistent = window.localStorage } catch { /* private browsing */ }
  for (const key of ['localStorage', 'sessionStorage']) {
    Object.defineProperty(window, key, { value: ephemeralStorage() })
  }
  window.addEventListener('storage', e => e.stopImmediatePropagation(), true)
  localStorage.setItem('cs_user_info', JSON.stringify({ id: 'tutorial', username: '2VT4', is_guest: true }))
  const lang = new URLSearchParams(location.search).get('lang')
  localStorage.setItem('language', lang === 'zh-CN' || (!lang && navigator.language.startsWith('zh')) ? 'zh-CN' : 'en-US')
}

export function checkpoint(value?: string) {
  try {
    if (value !== undefined) persistent?.setItem(checkpointKey, value)
    return persistent?.getItem(checkpointKey)
  } catch { return null }
}
