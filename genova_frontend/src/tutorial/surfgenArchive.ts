export interface SurfGenRow {
  id: string
  smiles: string
  batch: string
  localId: string
  originalSdf: string
  letter: string | null
}

export interface SurfGenArchive {
  receptorPdb: string
  referenceSdf: string
  rows: SurfGenRow[]
}

export const selectedId = 'm00000025'

export async function loadSurfGenArchive(): Promise<SurfGenArchive> {
  const { default: archive } = await import('./data/surfgen.json')
  return archive
}
