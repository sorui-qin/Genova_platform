export const SURFGEN_ROUND_TARGET = 1000

export function generationCountLimit(engine: string, objectives: readonly { metric: string }[] = []) {
  if (engine === 'epso') return objectives.some(objective => objective.metric === 'gnina_affinity') ? 500 : 1000
  return engine === 'delete' ? 10000 : 50000
}

export function effectiveGenerationSampling(
  engine: string, count: number, sampling: Record<string, number | string>,
) {
  const values = { ...sampling }
  if (engine === 'surfgen' && count > SURFGEN_ROUND_TARGET) delete values.seed
  if (engine === 'ecloudgen' && values.num_clouds === '') delete values.num_clouds
  return values
}

// A saved automatic cloud count is null even though the executed payload has a concrete count.
export function savedSampling(defaults: Record<string, number | string>, params: Record<string, any>, inputs?: Record<string, any>) {
  const restored: Record<string, number | string> = {}
  for (const key of Object.keys(defaults)) {
    if (key === 'num_clouds' && params[key] === null) {
      restored[key] = ''
      continue
    }
    const value = params[key] ?? inputs?.[key]
    if (!Number.isFinite(value) || (key.endsWith('_threshold') && value !== defaults[key])
      || (inputs?.[key] != null && inputs[key] !== value)) return
    restored[key] = value
  }
  return restored
}
