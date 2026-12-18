<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Button } from '@/components/ui/button'
import MoleculeCountPresets from '@/components/molecule/MoleculeCountPresets.vue'
import { generationCountLimit } from '@/utils/generationForm'
import { diagram, type DeleteEdit } from './deleteEdit'
import PocketViewer from './PocketViewer.vue'
import { useTutorial } from './session'

const props = defineProps<{ edit: DeleteEdit; parentSdf: string; receptorPdb: string }>()
const tutorial = useTutorial()!
const { current, paused } = tutorial
const { locale } = useI18n()
const L = (zh: string, en: string) => locale.value.startsWith('zh') ? zh : en
const mode = ref('')
const site = ref('')
const fragment = ref(false)
const count = ref(1000)
const sites = props.edit.sites.map(row => ({ ...row, src: diagram(row.svg) }))
const chosen = computed(() => sites.find(row => row.id === site.value))
const correct = computed(() => site.value === props.edit.siteId)
const core = diagram(props.edit.coreSvg)
const limit = generationCountLimit('delete')

// Rebuild each checkpoint from the archive. A different cut has no recorded 3D fragment.
watch([current, paused], () => {
  if (paused.value) return
  mode.value = current.value === 'delete-mode' ? '' : props.edit.mode
  site.value = !mode.value || current.value === 'delete-site' ? '' : props.edit.siteId
  fragment.value = correct.value && current.value !== 'delete-fragment'
  count.value = current.value === 'delete-review' ? props.edit.requested : 1000
}, { immediate: true })
function selectSite(id: string) {
  site.value = id
  fragment.value = false
  if (correct.value) tutorial.advance('delete-site')
}
function choose(n: number) {
  count.value = n
  if (n === props.edit.requested) tutorial.advance('delete-count')
}
</script>

<template>
  <div class="h-full overflow-auto overscroll-contain" data-delete-practice>
    <div class="mx-auto max-w-7xl space-y-4 p-3 text-sm sm:p-5">
      <div class="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <h2 class="text-lg font-semibold">DELETE {{ $t('platform.leadOptimization') }}</h2>
        <span class="text-muted-foreground">B {{ edit.parentId }} {{ L('TarPass 对接姿态', 'TarPass docked pose') }}</span>
      </div>
      <div class="grid items-start gap-4 lg:grid-cols-2 lg:grid-rows-[auto_1fr]">
        <section class="min-w-0 space-y-4 rounded-lg border bg-card p-3 sm:p-4">
          <div data-tour="delete-mode" class="flex flex-wrap items-center gap-2">
            <label for="delete-edit-mode" class="font-semibold">{{ $t('platform.editStrategy') }}</label>
            <select id="delete-edit-mode" v-model="mode" class="h-10 min-w-0 flex-1 rounded-md border border-input bg-background px-3"
              :disabled="!!mode" @change="tutorial.advance('delete-mode')">
              <option disabled value="">{{ L('选择策略', 'Select a strategy') }}</option>
              <option value="r_group">{{ $t('platform.rGroupGeneration') }}</option>
              <option disabled>{{ $t('platform.sideChainGeneration') }}</option>
              <option disabled>{{ $t('platform.linkerGeneration') }}</option>
              <option disabled>{{ $t('platform.scaffoldHopping') }}</option>
              <option disabled>{{ $t('platform.growFromSelectedSite') }}</option>
              <option disabled>{{ $t('platform.customDeletion') }}</option>
            </select>
          </div>
          <div v-if="mode" data-tour="delete-site" class="space-y-2">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h3 class="font-semibold max-[370px]:sr-only">{{ $t('platform.generatedEditCandidates') }}</h3>
              <div class="flex gap-3 text-xs">
                <span class="flex items-center gap-1"><span class="size-2.5 rounded-full bg-emerald-400" />{{ $t('platform.retained') }}</span>
                <span class="flex items-center gap-1"><span class="size-2.5 rounded-full bg-rose-400" />{{ $t('platform.deletedRegenerated') }}</span>
              </div>
            </div>
            <div class="grid grid-cols-3 gap-2">
              <button v-for="(item, i) in sites" :key="item.id" type="button" :data-cut="i + 1"
                class="rounded-md border p-1.5 text-left text-xs transition-colors enabled:hover:border-primary"
                :class="site === item.id ? 'border-primary bg-blue-50' : 'bg-white'"
                :aria-pressed="site === item.id" :disabled="!paused && current !== 'delete-site'" @click="selectSite(item.id)">
                <span class="font-medium"><span class="max-[380px]:sr-only">{{ $t('platform.candidate') }} </span>{{ i + 1 }}</span>
                <img :src="item.src" width="500" height="250" :alt="L('去掉重原子数', 'Heavy atoms removed') + ' ' + item.removed.length" />
              </button>
            </div>
            <p v-if="chosen && !correct" data-cut-feedback role="status" class="text-xs text-amber-800">
              {{ L('该方案保留 ' + chosen.retained.length + ' 个重原子。请找红色只覆盖环外一条碳键的方案。',
                'This keeps ' + chosen.retained.length + ' heavy atoms. Look for a single terminal carbon bond in red.') }}
            </p>
          </div>
          <p v-else class="rounded-md bg-secondary p-3 text-muted-foreground">
            {{ L('本例只开放有归档结果的编辑策略。', 'Only the strategy used in the recorded run is available.') }}
          </p>
        </section>
        <section class="min-w-0 space-y-3 rounded-lg border bg-card p-3 sm:p-4 lg:col-start-2 lg:row-span-2 lg:row-start-1">
          <div data-tour="delete-fragment" class="flex flex-wrap items-center justify-between gap-2">
            <h3 class="font-semibold">{{ $t('platform.proteinContext3d') }}</h3>
            <div class="flex gap-1.5">
              <Button size="sm" :variant="fragment ? 'outline' : 'default'" :aria-pressed="!fragment" @click="fragment = false">
                {{ L('原分子 B', 'Parent B') }}
              </Button>
              <Button size="sm" data-core :disabled="!correct" :aria-pressed="fragment" :variant="fragment ? 'default' : 'outline'"
                @click="fragment = true; tutorial.advance('delete-fragment')">
                {{ L('保留片段', 'Retained fragment') }}
              </Button>
            </div>
          </div>
          <div class="h-[clamp(14rem,36vh,24rem)]">
            <PocketViewer :receptor-pdb="receptorPdb" :sdf="fragment ? edit.coreSdf : parentSdf"
              :label="fragment ? 'DELETE ' + L('保留片段', 'Retained fragment') : 'B ' + edit.parentId" />
          </div>
          <figure v-if="chosen && correct" class="flex items-center gap-3 border-t pt-3">
            <img :src="core" class="w-1/2 max-w-64" :alt="chosen.smiles" width="500" height="250" />
            <figcaption class="min-w-0 space-y-1 text-xs">
              <p class="font-semibold">{{ L('保留片段', 'Retained fragment') }} {{ chosen.retained.length }} {{ L('个重原子', 'heavy atoms') }}</p>
              <p>{{ L('金色标出重新生长的连接点。', 'Gold marks the attachment atom for regrowth.') }}</p>
              <code class="break-all text-muted-foreground">{{ chosen.smiles }}</code>
            </figcaption>
          </figure>
        </section>
        <div v-if="correct && (fragment || current !== 'delete-fragment')" class="min-w-0 space-y-3 rounded-lg border bg-card p-3 sm:p-4">
          <fieldset data-tour="delete-count" class="space-y-2" :disabled="!paused && current !== 'delete-count'">
            <legend class="font-semibold">{{ L('生成数量上限', 'Molecule limit') }}</legend>
            <MoleculeCountPresets :count="count" :limit="limit" @choose="choose" />
          </fieldset>
          <div v-if="chosen && count === edit.requested" data-tour="delete-review" class="space-y-2">
            <p class="text-xs">{{ L('保留重原子', 'Retained heavy atoms') }} {{ chosen.retained.length }}/{{ chosen.retained.length + chosen.removed.length }}
              {{ L('上限', 'Limit') }} {{ count }} Beam {{ edit.beamSize }} {{ L('最大步数', 'Max steps') }} {{ edit.maxSteps }}</p>
            <Button size="sm" :disabled="paused || current !== 'delete-review'" @click="tutorial.advance('delete-review')">
              {{ L('查看预计算结果', 'Open recorded results') }}
            </Button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
