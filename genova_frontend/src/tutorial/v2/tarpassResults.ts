import type { MetricFilter } from '../../components/molecule/useTarPassMetrics'

export type EvaluationRow = {
  result_id: string
  molecule_id: string
  source_index: number
  smiles: string
  status: string
  has_original_pose: boolean
  errors: Record<string, unknown>
  prefilter_reasons: unknown[]
  metrics: Record<string, any>
}
export type Evaluation = { rows: EvaluationRow[]; original: string[]; docked: string[] }
type Query = {
  filters?: MetricFilter[]
  sort_by?: string
  descending?: boolean
  include_failed?: boolean
  include_prefiltered?: boolean
}

export const exampleFilters: MetricFilter[] = [
  { metric: 'qed', op: 'gt', value: 0.8 },
]

function metric(row: EvaluationRow, name: string): number | boolean | null {
  const [group, key] = name.split('.')
  const value = key ? row.metrics[group]?.[key] : row.metrics[group]
  return typeof value === 'boolean' || Number.isFinite(value) ? value : null
}

function passes(row: EvaluationRow, filter: MetricFilter) {
  const raw = metric(row, filter.metric)
  if (raw == null) return false
  const value = Number(raw)
  switch (filter.op) {
    case 'gt': return value > filter.value
    case 'gte': return value >= filter.value
    case 'lt': return value < filter.value
    case 'lte': return value <= filter.value
    case 'eq': return value === filter.value
  }
}

export function screenArchive(source: EvaluationRow[], rules: MetricFilter[]) {
  const counts: Record<string, number> = { failed: 0, invalid: 0, partial: 0, succeeded: 0, prefiltered: 0 }
  const rows = source.map(row => {
    const reasons = rules.filter(rule => !passes(row, rule))
    if (!reasons.length) {
      counts[row.status]++
      return row
    }
    counts.prefiltered++
    const { original, docked, ...metrics } = row.metrics
    return { ...row, status: 'prefiltered', has_original_pose: false, metrics, errors: {}, prefilter_reasons: reasons }
  })
  const prefilter_counts = {
    evaluated: rows.length, passed: rows.length - counts.prefiltered, filtered: counts.prefiltered,
    submitted_to_docking: counts.succeeded + counts.partial,
  }
  return { rows, counts, prefilter_counts }
}

// Match postprocessing.selected_statement before pagination. Nulls sort last in both directions.
export function selectRows(rows: EvaluationRow[], query: Query) {
  const key = query.sort_by || 'molecule_id'
  const direction = query.descending ? -1 : 1
  return rows.filter(row =>
    (query.include_failed || !['failed', 'invalid'].includes(row.status))
    && (query.include_prefiltered || row.status !== 'prefiltered')
    && (!query.filters || query.filters.every(rule => passes(row, rule))),
  ).sort((a, b) => {
    const tie = a.molecule_id.localeCompare(b.molecule_id)
    if (key === 'molecule_id') return direction * tie
    const x = metric(a, key), y = metric(b, key)
    if (x === y) return tie
    if (x == null) return 1
    if (y == null) return -1
    return (Number(x) - Number(y)) * direction
  })
}

// Docking skips failed inputs, so its record indices diverge from row.source_index.
export function poseIndex(records: string[], moleculeId: string) {
  return records.findIndex(sdf => sdf.startsWith(moleculeId + '\n'))
}

export function selectedSdf(rows: EvaluationRow[], records: string[]) {
  const poses = new Map(records.map(sdf => [sdf.slice(0, sdf.indexOf('\n')), sdf]))
  return rows.flatMap(row => row.status === 'prefiltered' ? [] : poses.get(row.molecule_id) || [])
}

export function exportCsv(rows: EvaluationRow[], metrics: string[]) {
  const fields = ['molecule_id', 'source_index', 'smiles', 'status', 'has_original_pose', ...metrics, 'prefilter_reasons', 'errors']
  const cell = (value: unknown) => {
    if (typeof value === 'boolean') return value ? 'True' : 'False'
    const text = String(value ?? '')
    return /[",\r\n]/.test(text) ? '"' + text.replaceAll('"', '""') + '"' : text
  }
  const lines = rows.map(row => [
    row.molecule_id, row.source_index, row.smiles, row.status, row.has_original_pose,
    ...metrics.map(key => metric(row, key)), JSON.stringify(row.prefilter_reasons),
    JSON.stringify({ input: row.errors, original: row.metrics.original?.errors ?? null, docked: row.metrics.docked?.errors ?? null }),
  ].map(cell).join(','))
  return [fields.join(','), ...lines, ''].join('\r\n')
}

export function screeningSummary(rows: EvaluationRow[], moleculeId: string) {
  const successful = selectRows(rows, {})
  const selected = selectRows(successful, { filters: exampleFilters, sort_by: 'sa_score' })
  const candidate = selected.find(row => row.molecule_id === moleculeId)
  if (!candidate) throw new Error('Tutorial candidate is missing from the screened batch')
  const passed = rows.filter(row => row.status !== 'prefiltered').length
  return {
    total: rows.length, passed, succeeded: successful.length, failed: passed - successful.length,
    selectedCount: selected.length, saRank: selected.indexOf(candidate) + 1,
    qed: candidate.metrics.qed.toFixed(3), sa: candidate.metrics.sa_score.toFixed(3),
  }
}
