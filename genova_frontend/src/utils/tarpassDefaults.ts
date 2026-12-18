export const defaultPrefilters = () => [
  { metric: 'qed', op: 'gt' as const, value: 0.4 },
  { metric: 'sa_score', op: 'lt' as const, value: 5 },
  { metric: 'highly_fused', op: 'eq' as const, value: 0 },
]

export function comparisonColors(preview: any, reference = false): Record<number, [number, number, number]> {
  const colors: Record<number, [number, number, number]> = {}
  for (const index of preview?.retained_atom_indices || []) colors[index] = [0.3, 0.8, 0.5]
  for (const index of preview?.changed_atom_indices || []) colors[index] = reference ? [1, 0.55, 0.45] : [0.4, 0.65, 1]
  return colors
}
