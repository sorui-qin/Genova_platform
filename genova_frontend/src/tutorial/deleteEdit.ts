export type DeleteEdit = typeof import('./data/deleteEdit.json')

export function diagram(svg: string) {
  return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg)
}

export function editSteps(L: (zh: string, en: string) => string, edit?: DeleteEdit) {
  const group = edit?.group
  const count = edit?.requested
  return [
    {
      id: 'delete-mode',
      title: L('从 B 的对接姿态开始', 'Start with the docked pose of B'),
      instruction: L('要保留主体、替换一个末端基团，请在编辑策略里选择「R 基团生成」。', 'To replace a terminal group while keeping the rest of B, choose R-Group Generation.'),
    },
    {
      id: 'delete-site',
      title: L('找到要替换的基团', 'Find the group to replace'),
      instruction: L('选择只移除 ' + group + ' 的方案。看红色区域，保留环上的羟基和另一端的含氮环。', 'Choose the cut with only ' + group + ' in red. Keep the hydroxyl and both rings.'),
    },
    {
      id: 'delete-fragment',
      title: L('查看保留的部分', 'Inspect the retained fragment'),
      instruction: L('切换到「保留片段」，检查口袋中留下的原子。它们沿用 B 的对接坐标。', 'Switch to Retained fragment. The remaining atoms keep their coordinates from the docked pose of B.'),
    },
    {
      id: 'delete-count',
      title: L('设置生成上限', 'Set a generation limit'),
      instruction: L('把上限设为 ' + count + '。可替换的空间有限，实际返回数可能更少。', 'Set the limit to ' + count + '. The search may return fewer valid structures.'),
    },
    {
      id: 'delete-review',
      title: L('确认这次局部编辑', 'Review the local edit'),
      instruction: L('核对保留的重原子数和生成上限，打开已经计算好的结果。', 'Check the retained heavy atoms and the requested limit, then open the recorded results.'),
    },
  ].map(step => ({ ...step, target: step.id, confirm: undefined }))
}
