import type { FileIdentity, PreparedReceptor, ProteinContext } from '@/types/proteinContext'

type Summary = Omit<PreparedReceptor, 'component_manifest'>

function boundFile(file: FileIdentity | undefined, dataset: string): file is FileIdentity {
  return !!file && !!dataset && file.dataset_id === dataset && !!file.file_id && /^[a-f0-9]{64}$/.test(file.sha256)
}

export function savedSourceFiles(context: ProteinContext, summary: Summary, selection: Record<string, any>) {
  const { anchor, box, center_policy } = context.site
  const reference = context.generation_reference
  if (!selection.session_id || selection.site_request || context.id !== selection.id
    || anchor.kind !== 'source_components' || anchor.component_ids?.length !== 1
    || !reference || !('kind' in reference) || reference.kind !== 'source_component' || !reference.source_component_id?.trim()
    || reference.source_component_id !== anchor.component_ids[0]
    || !anchor.coordinate_frame_id || reference.coordinate_frame_id !== anchor.coordinate_frame_id
    || center_policy !== 'manual' || !vector(box?.center) || !vector(box.size) || box.size.some(n => n <= 0)
    || JSON.stringify(selection.site) !== JSON.stringify(context.site)
    || JSON.stringify(selection.generation_reference) !== JSON.stringify(reference)) return

  const { source, artifacts } = summary
  const { effective_receptor: receptor, anchor_coordinates: anchors } = context.artifacts
  if (!source?.model_id || !boundFile(anchor.source, source.dataset_id)
    || anchor.source.model_id !== source.model_id || anchor.source.file_id !== source.file_id || anchor.source.sha256 !== source.sha256
    || !boundFile(artifacts?.prepared_complex, summary.id) || !boundFile(receptor, summary.id) || !artifacts.context_receptor
    || receptor.file_id !== artifacts.context_receptor.file_id || receptor.sha256 !== artifacts.context_receptor.sha256
    || context.capabilities.effective_receptor_sha256 !== receptor.sha256 || !boundFile(anchors, context.id)) return

  // DELETE retains the source ligand's bonds. Geometry-only model inputs do not.
  const model = context.compatibility?.models?.delete
  const ligand = model?.artifacts?.reference_ligand
  if (model && ['full', 'limited'].includes(model.status) && boundFile(ligand, context.id))
    return { anchors, ligand, anchor }
}

export async function verifiedSourceText(file: FileIdentity, text: string) {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text))
  return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('') === file.sha256
}

function vector(point: unknown): point is number[] {
  return Array.isArray(point) && point.length === 3 && point.every(Number.isFinite)
}

export function savedAnchorCoordinates(data: unknown, frame: string): number[][] | undefined {
  const file = data as { version?: number; coordinate_frame_id?: string; coordinates?: unknown }
  const points = file?.coordinates
  if (file?.version === 1 && file.coordinate_frame_id === frame && Array.isArray(points) && points.length && points.every(vector))
    return points
}

// SDF output and Mol* can round a source coordinate by a fraction of an angstrom.
export function matchesSourceLigand(anchors: number[][], points?: number[][]) {
  return points?.length === anchors.length && anchors.every((p, i) =>
    vector(points[i]) && p.every((value, j) => Math.abs(value - points[i][j]) <= 0.001))
}
