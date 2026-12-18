export type DeleteResults = typeof import('./data/deleteResults.json')
export type Variant = DeleteResults['variants'][number]

// Compare each independent search with the one recorded parent score, never a paired replicate.
export function summarize(variant: Variant, baseline: number) {
  const scores = variant.poses.map(row => row.docked)
  return {
    mean: scores.reduce((sum, score) => sum + score, 0) / scores.length,
    lower: scores.filter(score => score < baseline).length,
  }
}

export function comparisonSteps(L: (zh: string, en: string) => string, data?: DeleteResults) {
  const first = data?.variants[0]
  return [
    {
      id: 'compare-pick',
      title: L('比较替换前后的结构', 'Compare the structures'),
      instruction: L('点击' + first?.zh + '，在口袋中查看 DELETE 生成的姿态。绿色标出新基团。', 'Select ' + first?.en + ' to view the DELETE pose. Green marks the new group.'),
    },
    {
      id: 'compare-docked',
      title: L('切换到评价姿态', 'Inspect the evaluated pose'),
      instruction: L('选择「重对接」，查看 TarPass 用于打分的姿态。对接后，保留片段的位置也可能改变。', 'Select Redocked to see the pose scored by TarPass. The retained fragment may move during docking.'),
    },
    {
      id: 'compare-runs',
      title: L('检查首轮结果能否重复', 'Check the other runs'),
      instruction: L('对接评分越低，模型预测越有利。打开各轮评分，核对换用不同随机种子后的结果。', 'Lower docking scores are more favorable in the model. Open the scores across seeds to check the first run.'),
    },
    {
      id: 'compare-judge',
      title: L('每一轮都更低吗？', 'Lower in every run?'),
      instruction: L('与 B 的单次评分比较，是否有一种替换物在每一轮的对接评分都更低？', 'Does any replacement score below the single B reference in every run?'),
    },
  ].map(step => ({ ...step, target: step.id, confirm: undefined }))
}
