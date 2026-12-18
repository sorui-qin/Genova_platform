import { ref, shallowRef } from 'vue'
import { defaultPrefilters } from '@/utils/tarpassDefaults'
import type { MetricFilter } from '@/components/molecule/useTarPassMetrics'

export type Pair = [string, string]
export type Lesson = {
  id: string
  title: Pair
  text: Pair
  target?: string
  detail?: Pair
  confirm?: Pair
  side?: 'above' | 'left' | 'bottom'
}
export type LocalRequest = { path: string; method: string; params: Record<string, any>; body: any; responseType?: string }
export const ids = {
  prep: 'demo-prep', prepared: 'demo-receptor', context: 'demo-site', sg: 'demo-surfgen',
  tp: 'demo-tarpass', b: 'demo-b-site', ligand: 'demo-b-ligand', del: 'demo-delete',
  protein: 'demo-protein', reference: 'demo-reference',
} as const

const message = shallowRef<Pair>()
const step = ref('')
const paused = ref(false)
const chapter = ref('')
const restoring = ref(false)
const revision = ref(0)
function hint(zh: string, en: string) { message.value = [zh, en] }
function reject(zh: string, en: string) {
  hint(zh, en)
  return new Error(document.documentElement.lang.startsWith('zh') ? zh : en)
}
export const guide = {
  welcome: ref(true),
  prefilters: shallowRef<MetricFilter[]>(defaultPrefilters()),
  runningId: ref(''),
  notificationsOpen: ref(false),
  recovery: shallowRef<{ label: Pair; run: () => void }>(),
  generationField: ref<string>(),
  step, chapter, revision, restoring, paused, hint, reject, message,
  advance: (_id: string) => {},
  returnTo: (_id: string) => {},
  submit: (_id: string, _body: any): any => { throw new Error('No example job loaded') },
}

// The archive contains an unfiltered run. Replay only subsets of the live defaults.
export function validPrefilters(rules: unknown): rules is MetricFilter[] {
  const defaults = defaultPrefilters()
  return Array.isArray(rules) && rules.length <= defaults.length
    && rules.every((rule, i) => defaults.some(d => rule?.metric === d.metric && rule.op === d.op && rule.value === d.value)
      && rules.findIndex(r => r.metric === rule.metric) === i)
}
