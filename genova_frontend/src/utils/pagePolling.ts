import { readStoredUserInfo } from '@/utils/guestSession'

/** One timer scoped to an authenticated view. Requests already in flight cannot rearm a disposed timer. */
export function createPagePoller(refresh: () => void | Promise<void>, enabled: () => boolean, interval: number,
  refreshOnVisible = enabled, identity: () => unknown = () => readStoredUserInfo()?.id) {
  const owner = identity()
  let timer: ReturnType<typeof setTimeout> | undefined
  let failures = 0, disposed = false
  const active = () => !disposed && Boolean(owner) && identity() === owner
  const visible = () => active() && document.visibilityState !== 'hidden'
  function clear() { clearTimeout(timer); timer = undefined }
  function schedule(failed = false) {
    clear()
    failures = failed ? failures + 1 : 0
    if (visible() && enabled()) timer = setTimeout(() => {
      timer = undefined
      if (visible() && enabled()) void refresh()
    }, Math.min(120000, interval * 2 ** Math.min(failures, 10)))
  }
  function onVisibility() {
    clear()
    if (visible() && refreshOnVisible()) void refresh()
  }
  function onIdentity() { if (!active()) dispose() }
  function dispose() {
    disposed = true; clear()
    document.removeEventListener('visibilitychange', onVisibility)
    window.removeEventListener('genova:auth-cleared', dispose)
    window.removeEventListener('genova:auth-updated', onIdentity)
    window.removeEventListener('storage', onIdentity)
  }
  document.addEventListener('visibilitychange', onVisibility)
  window.addEventListener('genova:auth-cleared', dispose)
  window.addEventListener('genova:auth-updated', onIdentity)
  window.addEventListener('storage', onIdentity)
  return { schedule, clear, dispose, active, visible }
}
