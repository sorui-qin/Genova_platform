import { downloadBackendDataset, getBackendDataset } from '@/api/genovaBackend'
import { getPreparedReceptor } from '@/api/proteinContext'
import { datacenterIdentity, queryClient } from '@/plugins/tanstack-vue-query'
import type { FileIdentity } from '@/types/proteinContext'
import { translate } from '@/i18n'

// Start the same lazy imports as ProteinViewer while the agent restores the session.
// loadStructure owns the error UI and can retry a failed preload.
export function warmStructureViewer() {
  void Promise.all([
    import('@/components/molecule/drugflow_molstar.vue'),
    import('molstar/lib/mol-model/structure'),
    import('molstar/lib/mol-util/input/input-observer'),
  ]).catch(() => {})
}

export function agentStructureFile(session: string, revision: number, file: FileIdentity) {
  const key = ['datacenter', ...datacenterIdentity.value, 'agent-structure', session, revision,
    file.dataset_id, file.file_id, file.sha256]
  return queryClient.fetchQuery({
    queryKey: key,
    staleTime: 60_000,
    gcTime: 60_000,
    retry: false,
    queryFn: async () => {
      const { data } = await downloadBackendDataset(file.dataset_id, file.file_id)
      if (!data.size) throw new Error(translate('platform.selectProteinFile'))
      return data.text()
    },
  })
}

export function agentReferenceName(file: FileIdentity) {
  return queryClient.fetchQuery({
    queryKey: ['datacenter', ...datacenterIdentity.value, 'agent-reference', file.dataset_id, file.file_id, file.sha256],
    staleTime: 60_000,
    gcTime: 60_000,
    retry: false,
    queryFn: async () => {
      const { data } = await getBackendDataset(file.dataset_id)
      const row = data.files.find(item => item.id === file.file_id && item.sha256 === file.sha256)
      if (!row) throw new Error(translate('platform.structureNotReady'))
      return row.original_filename
    },
  })
}

// Only immutable, already completed preparations may be reused. Processing/failed records are polled normally.
export function agentReceptorDetails(session: string, revision: number, id: string, sha: string, timeout: number) {
  return queryClient.fetchQuery({
    queryKey: ['datacenter', ...datacenterIdentity.value, 'agent-receptor', session, revision, id, sha],
    staleTime: 60_000,
    gcTime: 60_000,
    retry: false,
    queryFn: async () => {
      const { data } = await getPreparedReceptor(id, timeout)
      if (data.status !== 'ready' || data.artifacts?.prepared_complex.sha256 !== sha)
        throw new Error(translate('platform.structureNotReady'))
      return data
    },
  })
}
