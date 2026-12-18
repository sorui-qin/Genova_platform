import type { MetricFilterDraft } from '../components/molecule/useTarPassMetrics.ts'

export type TarPassRow = {
  id: string
  status: string
  qed: number | null
  sa: number | null
  mw: number | null
  original: number | null
  docked: number | null
  cnn: number | null
  rmsd: number | null
  passes: boolean
  failedStages: string[]
  cluster: number | null
  dockedSdf: string | null
  originalContacts: string[]
  dockedContacts: string[]
}
export type Score = 'original' | 'docked' | 'cnn' | 'qed' | 'sa' | 'mw' | 'rmsd'
export const stages = ['structure', 'qed', 'sa', 'mw', 'poses', 'clashes', 'alerts', 'editable'] as const

export function exampleRules(): MetricFilterDraft[] {
  return [{ metric: 'qed', op: 'gt', value: 0.4 }, { metric: 'sa_score', op: 'lt', value: 5 }]
}

export function isExample(rules: MetricFilterDraft[]) {
  return rules.length === 2 && exampleRules().every(expected => rules.some(rule =>
    rule.metric === expected.metric && rule.op === expected.op && rule.value === expected.value))
}

export function passesRules(row: TarPassRow, rules: MetricFilterDraft[]) {
  if (row.failedStages.includes('structure')) return false
  return rules.every(rule => {
    const v = rule.metric === 'qed' ? row.qed : row.sa
    if (v == null) return false
    switch (rule.op) {
      case 'gt': return v > rule.value
      case 'gte': return v >= rule.value
      case 'lt': return v < rule.value
      case 'lte': return v <= rule.value
      case 'between': return v >= rule.value && v <= rule.upper!
      case 'eq': return v === rule.value
    }
  })
}

export function sortScores(rows: TarPassRow[], key: Score, descending = false) {
  return rows.slice().sort((a, b) => {
    const x = a[key], y = b[key]
    if (x === y) return a.id.localeCompare(b.id)
    if (x == null) return 1
    if (y == null) return -1
    return descending ? y - x : x - y
  })
}

// The original and docked PLIP annotations use input residue numbering.
// A π contact also counted as hydrophobic must appear only once.
export function contactGroups(entries: string[]) {
  const contacts = new Map<string, string[]>()
  for (const entry of new Set(entries)) {
    const [kind, residue] = entry.split(':')
    if (kind === 'hydrophobic' && entries.includes('pi:' + residue)) continue
    const group = contacts.get(kind) || []
    group.push(residue)
    contacts.set(kind, group)
  }
  return contacts
}

export function tarpassSteps(L: (zh: string, en: string) => string) {
  return [
    {
      id: 'tarpass-properties',
      title: L('查看分子性质', 'Inspect molecular properties'),
      instruction: L('点击「QED + SA」，查看类药性和合成可及性评分。', 'Select QED + SA to inspect drug-likeness and synthetic accessibility.'),
    },
    {
      id: 'tarpass-filter',
      title: L('应用性质筛选', 'Apply property filters'),
      instruction: L('本例先核查结构，再保留 QED > 0.4 且 SA < 5 的分子。应用这两项条件。', 'After the structural check, apply QED > 0.4 and SA < 5.'),
    },
    {
      id: 'tarpass-screen',
      title: L('核查姿态与结构', 'Check poses and structures'),
      instruction: L('再核查分子量、两种姿态、碰撞、结构警示和可编辑性。点击应用其余条件。', 'Apply the remaining checks for mass, pose validity, clashes, structural alerts and editability.'),
    },
    {
      id: 'tarpass-sort',
      title: L('按对接评分排序', 'Rank docking scores'),
      instruction: L('点击对接评分，从低到高排列。分数越低，模型预测越有利。', 'Select the docked score to sort from low to high. Lower scores are more favorable in this model.'),
    },
    {
      id: 'tarpass-shortlist',
      title: L('比较不同骨架', 'Compare different scaffolds'),
      instruction: L('180 个分子分为 125 簇。结合可编辑性、综合排名和结构差异，从簇代表中选出 5 个案例。', '180 molecules formed 125 clusters. Five representatives were chosen for editability, combined rank and structural diversity.'),
    },
    {
      id: 'tarpass-pick', target: 'tarpass-table',
      title: L('查看候选 B', 'Open candidate B'),
      instruction: L('点击 B 的分子编号，查看 SurfGen 原始姿态。也可以先浏览其他候选。', 'Explore the candidates, then select B to view its original SurfGen pose.'),
    },
    {
      id: 'tarpass-docked', target: 'tarpass-view',
      title: L('切换到重新对接的姿态', 'Switch to the redocked pose'),
      instruction: L('点击「对接姿态」，查看 B 在同一口袋中的位置变化。', 'Select Redocked and compare the position of B in the same pocket.'),
    },
    {
      id: 'tarpass-contact', target: 'tarpass-scores',
      title: L('对照预测接触', 'Compare predicted contacts'),
      instruction: L('打开接触对照，检查两种姿态下是否都标出了 Asn310。', 'Open the contact comparison. Look for Asn310 in both poses.'),
    },
    {
      id: 'tarpass-confirm', target: 'tarpass-contacts',
      title: L('选定后续编辑的起点', 'Choose the pose for editing'),
      instruction: L('两种姿态都预测到与 Asn310 的接触。选择 B 的对接姿态，进入 DELETE。', 'Both poses predict a contact with Asn310. Select the docked pose of B to start editing in DELETE.'),
    },
  ].map(step => ({ ...step, target: step.target ?? step.id, confirm: undefined }))
}
