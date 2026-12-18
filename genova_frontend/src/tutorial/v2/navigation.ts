import { computed, nextTick, ref, watch } from 'vue'
import type { Router, RouteLocationNormalized } from 'vue-router'
import { checkpoint } from '../document'
import { defaultPrefilters } from '@/utils/tarpassDefaults'
import { guide, validPrefilters, ids } from './runtime'
import { chapters, destination } from './chapters'

const { welcome, prefilters, step, chapter, revision, paused, restoring, message } = guide
const lessons = chapters.flatMap(item => item.steps)
const indexOf = (id: string) => lessons.findIndex(item => item.id === id)
export const index = computed(() => indexOf(step.value))
export const lesson = computed(() => lessons[index.value])
// Keep action checkpoints for exact resume, but count one task per user goal.
const taskStart = new Set([
  'protein-open', 'protein-start', 'protein-prepared', 'protein-reference', 'protein-box', 'protein-save', 'protein-surfgen',
  'sg-submit', 'sg-dashboard', 'sg-results',
  'tp-pre', 'tp-filters', 'tp-sort', 'tp-pick', 'tp-docked', 'tp-prepare',
  'delete-site', 'delete-fragment', 'delete-count', 'delete-results',
  'summary',
])
const tasks = lessons.filter(item => taskStart.has(item.id))
export const total = tasks.length
export const taskNumber = computed(() => welcome.value ? 0 : tasks.filter(item => indexOf(item.id) <= index.value).length)
export const completed = ref<string[]>([])
const version = '2vt4-b01-r2'
let router: Router

function select(id: string) {
  const group = chapters.find(c => c.steps.some(s => s.id === id))
  if (!group) return
  guide.runningId.value = id === 'sg-dashboard' ? ids.sg : ''
  guide.notificationsOpen.value = false
  guide.recovery.value = undefined
  message.value = undefined
  guide.generationField.value = undefined
  step.value = id
  chapter.value = group.id
}
function save() {
  checkpoint(JSON.stringify({ version, running: !!guide.runningId.value, welcome: welcome.value, prefilters: prefilters.value, step: step.value, paused: paused.value, completed: completed.value }))
}
function advance(id: string) {
  if (welcome.value || paused.value || id !== step.value) return
  const next = lessons[index.value + 1]
  if (!next) return
  const current = chapter.value
  select(next.id)
  if ((chapter.value !== current || next.id === 'summary') && !completed.value.includes(current)) completed.value = [...completed.value, current]
}
guide.advance = advance
guide.returnTo = id => {
  if (chapters.find(c => c.id === chapter.value)?.steps.some(s => s.id === id)) select(id)
}

export async function restore(id = step.value) {
  if (indexOf(id) < 0) return
  restoring.value = true
  paused.value = false
  select(id)
  sessionStorage.clear()
  await router.replace(destination(id))
  revision.value++
  await nextTick()
  restoring.value = false
}
export async function jump(group = chapters[0], reset = false) {
  const target = group.steps[0]
  welcome.value = reset
  if (reset) completed.value = []
  if (group.id !== 'delete') prefilters.value = defaultPrefilters()
  await restore(target.id)
  if (group.carry) guide.hint(...group.carry)
}
export function previous() {
  const last = tasks[taskNumber.value - 2]
  if (last) void restore(last.id)
}
function matches(to: RouteLocationNormalized, id: string) {
  const expected = router.resolve(destination(id))
  if (expected.path !== to.path) return false
  return Object.entries(expected.query).every(([key, value]) => to.query[key] === value || (key === 'ligand_dataset_id' && !to.query[key]))
}
function blocked() {
  guide.hint('请按当前提示操作，或从目录切换章节。', 'Follow the current instruction or choose another chapter.')
  return false
}
export async function start(instance: Router) {
  router = instance
  select(lessons[0].id)
  try {
    const saved = JSON.parse(checkpoint() || 'null')
    const resumeStep = saved?.step === 'delete-dashboard' ? 'delete-results' : saved?.step
    if (saved?.version === version && indexOf(resumeStep) >= 0) {
      select(resumeStep)
      if (saved.running === false) guide.runningId.value = ''
      welcome.value = saved.step === lessons[0].id && saved.welcome === true
      if (validPrefilters(saved.prefilters)) prefilters.value = saved.prefilters
      paused.value = saved.paused === true
      completed.value = chapters.filter(c => Array.isArray(saved.completed) && saved.completed.includes(c.id)).map(c => c.id)
    }
  } catch { /* Discard old or malformed progress. */ }
  watch([guide.runningId, welcome, prefilters, step, paused, completed], save)
  // Memory history keeps all example identifiers out of the address bar and the normal router.
  router.beforeEach(to => {
    if (matches(to, step.value)) return true
    if (guide.runningId.value) return false
    const next = lessons[index.value + 1]
    if (!paused.value && next && matches(to, next.id)) return true
    return blocked()
  })
  router.afterEach((to, _from, failure) => {
    if (failure || matches(to, step.value)) return
    const next = lessons[index.value + 1]
    if (next && matches(to, next.id)) advance(step.value)
  })
  const preventEscape = (event: MouseEvent) => {
    const link = event.target instanceof Element && event.target.closest('a[href]')
    if (!link || /^(blob:|data:|#)/.test(link.getAttribute('href') || '')) return
    if (event.ctrlKey || event.shiftKey || event.metaKey || event.button !== 0 || link.hasAttribute('target') || link.hasAttribute('download')) {
      event.preventDefault()
      event.stopImmediatePropagation()
      blocked()
    }
  }
  document.addEventListener('click', preventEscape, true)
  document.addEventListener('auxclick', preventEscape, true)
  document.addEventListener('click', event => {
    if (!event.defaultPrevented && event.target instanceof Element && event.target.closest('a[href]:not([href^="blob:"]):not([href^="data:"])')) {
      event.preventDefault()
      blocked()
    }
  })
  await router.replace(destination(step.value))
  save()
}
