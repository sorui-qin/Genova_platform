<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Button } from '@/components/ui/button'
import PocketViewer from './PocketViewer.vue'
import { contactGroups, type TarPassRow } from './tarpass'
import type { SurfGenRow } from './surfgenArchive'
import { useTutorial } from './session'

const props = defineProps<{ row: TarPassRow; source: SurfGenRow; receptorPdb: string; selectedId: string }>()
const tutorial = useTutorial()!
const { current, paused } = tutorial
const { locale } = useI18n()
const L = (zh: string, en: string) => locale.value.startsWith('zh') ? zh : en
const docked = ref(false)
const comparing = ref(false)
const isB = computed(() => props.row.id === props.selectedId)
const sdf = computed(() => docked.value ? props.row.dockedSdf : props.source.originalSdf)
const noScene = ref(false)
const ready = ref(false)
const title = computed(() => [props.source.letter, props.row.id].filter(Boolean).join(' '))
const contacts = computed(() => [
  { pose: L('原始', 'Original'), groups: contactGroups(props.row.originalContacts) },
  { pose: L('重对接', 'Redocked'), groups: contactGroups(props.row.dockedContacts) },
])
const labels = computed<Record<string, string>>(() => ({
  acceptor: L('氢键受体', 'H-bond acceptor'), donor: L('氢键供体', 'H-bond donor'),
  hydrophobic: L('疏水', 'Hydrophobic'), pi: L('π 堆积', 'π stacking'), salt: L('盐桥', 'Salt bridge'),
}))

// Restore a step from its checkpoint without storing structures or a real job in the browser.
watch([current, paused, () => props.row.id], () => {
  if (paused.value) { docked.value = false; comparing.value = false; return }
  comparing.value = current.value === 'tarpass-confirm'
  docked.value = comparing.value || current.value === 'tarpass-contact'
}, { immediate: true })
watch(sdf, () => { ready.value = false; noScene.value = false })

function setPose(showDocked: boolean) {
  docked.value = showDocked
  if (showDocked && isB.value) tutorial.advance('tarpass-docked')
}
function compare() {
  comparing.value = true
  if (isB.value) tutorial.advance('tarpass-contact')
}
</script>

<template>
  <section class="space-y-3" data-pose-review>
    <div data-tour="tarpass-view" data-tour-side="left" class="space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h3 class="font-semibold">{{ title }}</h3>
        <div class="flex gap-1">
          <Button size="sm" :variant="!docked ? 'default' : 'outline'" :aria-pressed="!docked"
            data-pose-original @click="setPose(false)">{{ L('原始姿态', 'Original') }}</Button>
          <Button size="sm" :variant="docked ? 'default' : 'outline'" :aria-pressed="docked"
            :disabled="!row.dockedSdf" data-tour-compact data-tour="tarpass-docked" @click="setPose(true)">{{ L('对接姿态', 'Redocked') }}</Button>
        </div>
      </div>
      <div class="h-[clamp(15rem,37dvh,27rem)] overflow-hidden rounded-lg border"
        :data-pose="docked ? 'docked' : 'original'" :data-ready="ready" :data-molecule="row.id">
        <PocketViewer v-if="sdf" :receptor-pdb="receptorPdb" :sdf="sdf" :label="title"
          @loading="ready = false" @ready="ready = true; noScene = false" @error="noScene = true" />
      </div>
    </div>
    <p v-if="noScene" role="status" class="text-xs text-amber-700">
      {{ L('未能显示三维构象，仍可查阅下方评分与接触。', '3D view unavailable. Scores and contacts are still available.') }}
    </p>
    <div data-tour="tarpass-scores" data-tour-side="left" class="space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2 text-sm tabular-nums">
        <span>{{ L('原始评分', 'Original score') }} <b>{{ row.original?.toFixed(2) ?? '—' }}</b></span>
        <span>{{ L('对接评分', 'Docked score') }} <b>{{ row.docked?.toFixed(2) ?? '—' }}</b></span>
        <span>RMSD <b>{{ row.rmsd?.toFixed(2) ?? '—' }} Å</b></span>
      </div>
      <p class="text-xs text-muted-foreground">{{ L('RMSD 反映两种姿态的位置差异。评分和接触均为预测。', 'RMSD measures pose displacement. Scores and contacts are predictions.') }}</p>
      <Button v-if="source.letter && !comparing" variant="outline" size="sm" data-tour="tarpass-contact" @click="compare">
        {{ L('对照两种姿态的接触', 'Compare contacts') }}
      </Button>
    </div>
    <div v-if="source.letter && comparing" data-tour="tarpass-contacts" data-tour-side="left" class="space-y-2 border-t pt-3 text-xs" data-contacts>
      <p class="font-medium">{{ L('预测接触 供受体以配体为准', 'Predicted contacts ligand donor/acceptor roles') }}</p>
      <div v-for="(item, index) in contacts" :key="index" class="flex items-start gap-3">
        <span class="w-[4.3rem] shrink-0 py-0.5 font-semibold">{{ item.pose }}</span>
        <div class="space-y-1">
          <div v-for="[kind, residues] in item.groups" :key="kind" class="flex flex-wrap items-center gap-1">
            <span class="text-muted-foreground">{{ labels[kind] }}</span>
            <span v-for="residue in residues" :key="residue" class="rounded px-1 py-0.5"
              :class="isB && residue === 'Asn310' ? 'bg-blue-100 font-semibold text-blue-900' : 'bg-secondary'">
              {{ residue }}<span v-if="(source.letter === 'D' && kind === 'salt' && residue === 'Asp121') ||
                (source.letter === 'E' && index === 0 && kind === 'donor' && residue === 'Asn329')"
                class="text-amber-800"> {{ L('待核实', 'unverified') }}</span>
            </span>
          </div>
        </div>
      </div>
      <Button v-if="isB && current === 'tarpass-confirm'" size="sm" data-tour="tarpass-confirm"
        @click="setPose(true); tutorial.advance('tarpass-confirm')">
        {{ L('选定 B 的对接姿态', 'Choose the docked pose of B') }}
      </Button>
    </div>
  </section>
</template>
