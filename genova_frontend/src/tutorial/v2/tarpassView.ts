import { reactive, watch } from 'vue'
import { defaultPrefilters } from '@/utils/tarpassDefaults'
import type { MetricFilter, MetricFilterDraft } from '../../components/molecule/useTarPassMetrics'
import { guide, validPrefilters, ids } from './runtime'
import { filterTarget, candidateId, poseVersion, resultIds, steps, summary } from './tarpass'
import { exampleFilters, type EvaluationRow } from './tarpassResults'

type Selection = { pose: 'original' | 'docked'; source_index: number; version: string }
type Panel = {
  prefilters: MetricFilterDraft[]
  useReference: boolean
  interactions: unknown[]
  interactionDraft: unknown
  filters: MetricFilterDraft[]
  appliedFilters: MetricFilter[]
  applyFilters: () => void
  includePrefiltered: boolean
  includeFailed: boolean
  columns: string[]
  sortBy: string
  descending: boolean
  busy: boolean
  ready: boolean
  total: number
  rows: EvaluationRow[]
  viewerId: string
  showViewer: boolean
  ligandOnly: boolean
  viewMode: 'original' | 'docked' | 'compare'
  viewed?: Selection
  chosen?: Selection
  detailOpen: boolean
  auxiliaryTab: string
  detailRow: EvaluationRow | null
  showPose: (row: EvaluationRow, moleculeOnly: boolean) => void
  optimize: (row: EvaluationRow, selection: Selection) => void
}

const matches = (rule: MetricFilterDraft | undefined, expected: MetricFilter) =>
  rule?.metric === expected.metric && rule.op === expected.op && rule.value === expected.value

// The live panel owns every edit. Reconstruct the state before a requested action only on remount.
export function useEvaluationGuide(panel: Panel, mode: 'submit' | 'results') {
  const order = steps.map(s => s.id)
  const start = guide.step.value
  const at = (step: string) => order.indexOf(start) >= order.indexOf(step)
  const tour = reactive({ filtersOpen: at('tp-qed') })
  if (start === 'tp-pre') panel.prefilters = guide.prefilters.value.map(rule => ({ ...rule }))
  if (at('tp-sort')) {
    panel.filters = exampleFilters.map(rule => ({ ...rule }))
    panel.appliedFilters = exampleFilters.map(rule => ({ ...rule }))
    if (at('tp-pick')) panel.sortBy = 'sa_score'
  }

  function pointTo(id: string) {
    const current = order.indexOf(guide.step.value)
    const expected = order.indexOf(id)
    if (expected === current) {
      guide.message.value = undefined
      guide.recovery.value = undefined
    }
    if (expected === current || current < 0 || expected < 0) return
    if (expected < current) guide.returnTo(id)
    else guide.advance(guide.step.value)
  }

  function checkForm() {
    if (panel.useReference || panel.interactions.length || panel.interactionDraft || !validPrefilters(panel.prefilters)) {
      guide.hint('本例可删除任意默认规则。其他预筛条件和相互作用未归档。', 'You may remove any default rule. Custom prefilters and interactions are not archived.')
      guide.recovery.value = {
        label: ['恢复默认预筛', 'Restore default rules'],
        run: () => {
          panel.useReference = false
          panel.interactions = []
          panel.interactionDraft = null
          panel.prefilters = defaultPrefilters()
        },
      }
    } else {
      guide.prefilters.value = panel.prefilters.map(rule => ({ ...rule }))
      pointTo('tp-pre')
    }
  }

  function restoreExample(zh: string, en: string) {
    guide.hint(zh, en)
    guide.recovery.value = {
      label: ['恢复示例条件', 'Restore example filters'],
      run: () => {
        panel.includeFailed = false
        panel.includePrefiltered = false
        if (!panel.columns.includes('sa_score')) panel.columns.unshift('sa_score')
        panel.filters = exampleFilters.map(rule => ({ ...rule }))
        panel.applyFilters()
      },
    }
  }

  function checkFilters() {
    const s = summary.value
    if (!s) return
    if (panel.includeFailed || panel.includePrefiltered)
      return restoreExample('请仅显示评价成功的分子。', 'Show only successfully evaluated molecules.')
    const [qed] = exampleFilters
    const applied = panel.appliedFilters.length === 1 && matches(panel.appliedFilters[0], qed) && panel.total === s.selectedCount
    if (!applied && !tour.filtersOpen) return pointTo('tp-filters')
    const [rule] = panel.filters
    if (!applied || !matches(rule, qed) || panel.filters.length !== 1) {
      filterTarget.value = !rule ? 'tp-add' : rule.metric !== qed.metric || rule.op !== qed.op || panel.filters.length !== 1
        ? 'tp-qed-rule' : !matches(rule, qed) ? 'tp-qed-value' : 'tp-apply'
      pointTo('tp-qed')
      if (panel.appliedFilters.length && !applied)
        restoreExample('已按你的条件筛选。返回示例时，只保留 QED > 0.8。', 'Your filters are applied. Return to QED > 0.8 for the example.')
      else if (rule && (rule.metric !== qed.metric || rule.op !== qed.op || panel.filters.length !== 1))
        restoreExample('本例只需一条条件 QED > 0.8。', 'Use one filter for this example, QED > 0.8.')
      return
    }
    if (!panel.columns.includes('sa_score'))
      return restoreExample('请在「显示指标」中恢复合成可及性评分。', 'Restore the SA column under visible metrics.')
    if (panel.sortBy !== 'sa_score' || panel.descending || panel.rows[s.saRank - 1]?.molecule_id !== candidateId)
      return pointTo('tp-sort')
    if (panel.showViewer) {
      if (panel.viewerId !== candidateId || panel.ligandOnly)
        return guide.hint('可以先浏览其他结构。关闭后请点击 m00000025 的「三维视图」。', 'Explore other structures, then close this dialog and open the 3D view for m00000025.')
      if (panel.viewMode !== 'docked' || panel.viewed?.pose !== 'docked') return pointTo('tp-docked')
      return pointTo('tp-optimize')
    }
    if (panel.detailOpen && panel.auxiliaryTab === 'optimization') {
      if (panel.chosen?.pose === 'docked' && panel.detailRow?.molecule_id === candidateId)
        return pointTo('tp-prepare')
      return guide.hint('取消后，从 m00000025 的三维视图选择「对接姿态」，再点击「用此构象优化」。', 'Cancel, open the 3D view for m00000025, select the docked pose and use it for optimization.')
    }
    pointTo('tp-pick')
  }

  let restoringView = true
  watch([guide.step, guide.paused, guide.restoring, panel, tour], () => {
    if (guide.paused.value || guide.restoring.value || panel.busy) return
    if (!order.includes(guide.step.value)) return
    if (mode === 'submit') {
      if (!resultIds.has(guide.step.value)) checkForm()
      return
    }
    if (!panel.ready || !resultIds.has(guide.step.value)) return
    if (restoringView) {
      restoringView = false
      const row = panel.rows.find(r => r.molecule_id === candidateId)
      if (row && start === 'tp-prepare') {
        panel.optimize(row, { pose: 'docked', source_index: row.source_index, version: poseVersion(ids.tp, 'docked') })
      } else if (row && ['tp-docked', 'tp-optimize'].includes(start)) {
        panel.showPose(row, false)
        if (start === 'tp-optimize') panel.viewMode = 'docked'
      }
    }
    checkFilters()
  }, { immediate: true, flush: 'post' })
  return tour
}
