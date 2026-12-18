import { computed, inject, readonly, ref, type InjectionKey } from 'vue'

const progressKey = 'genova:tutorial:surfgen:v1'

export function createTutorialSession(steps: readonly string[], leave: () => void) {
  const index = ref(0)
  const paused = ref(false)
  const revision = ref(0)
  const current = computed<string | undefined>(() => steps[index.value])
  const finished = computed(() => index.value === steps.length)

  // Only the checkpoint survives reload. Never persist form values or a pending submission.
  try {
    const saved = sessionStorage.getItem(progressKey)
    if (saved) index.value = Math.max(0, steps.indexOf(saved))
  } catch { /* Storage is optional for the tutorial. */ }

  function go(next: number) {
    index.value = next
    try {
      if (next > 0 && current.value) sessionStorage.setItem(progressKey, current.value)
      else sessionStorage.removeItem(progressKey)
    } catch { /* Continue in memory. */ }
  }
  function advance(target: string) {
    if (!paused.value && target === current.value) go(index.value + 1)
  }
  function previous() { go(Math.max(0, index.value - 1)) }
  function reset() { paused.value = false; go(0); revision.value++ }
  function exit() {
    go(0)
    leave()
  }
  return { paused, index: readonly(index), current, finished, revision: readonly(revision), advance, previous, reset, exit }
}

export const tutorialKey: InjectionKey<ReturnType<typeof createTutorialSession>> = Symbol('tutorial')

export function useTutorial() {
  return inject(tutorialKey, null)
}
