<template>
  <index_header />

  <main class="home-ground text-slate-900">
    <!-- Hero -->
    <section id="overview" class="px-6 pb-10 pt-[84px]">
      <div class="mx-auto max-w-6xl">
        <p class="mb-4 text-sm font-medium uppercase tracking-widest text-blue-600">
          {{ $t('platform.homeEyebrow') }}
        </p>
        <h1 class="max-w-3xl text-4xl font-bold leading-[1.15] tracking-tight text-slate-900 sm:text-5xl">
          {{ $t('platform.homeTitle') }}
        </h1>
        <p class="mt-3 text-lg leading-relaxed text-slate-500">
          {{ $t('platform.homeDescription') }}
        </p>
        <div class="mt-5 flex flex-wrap gap-3">
          <Button class="key key-primary px-5 text-sm font-medium text-white" @click="router.push('/dashboard')">
            {{ $t('platform.dashboard') }}
            <ArrowRight class="ml-2 h-4 w-4" />
          </Button>
          <Button variant="outline" class="key px-5" @click="router.push('/agent')">{{ $t('platform.homeAssistant') }}</Button>
          <Button variant="outline" class="key px-5 text-sm font-medium text-slate-700" @click="scrollTo('modules')">
            {{ $t('platform.exploreModules') }}
          </Button>
        </div>
      </div>
    </section>

    <!-- Modules -->
    <section id="modules" class="px-6 py-8">
      <div class="mx-auto max-w-6xl">
        <p class="mb-2 text-sm font-medium uppercase tracking-widest text-blue-600">{{ $t('platform.modules') }}</p>
        <h2 class="text-2xl font-bold tracking-tight sm:text-3xl">{{ $t('platform.chooseWorkflow') }}</h2>

        <!-- The four tools as the three steps of the flow, one raised slab per step. Steps one and three: the whole slab is the
             button and lifts under the pointer. Step two is a choice between two tools: the same slab cut by one horizontal
             line (number on top) and one vertical line (the two tools); each piece lifts on its own. -->
        <div class="mt-[18px] grid gap-y-3 md:grid-cols-[1fr_56px_2fr_56px_1fr]">
          <template v-for="(step, index) in moduleSteps" :key="index">
            <div v-if="index" class="hidden self-center text-center text-[26px] text-slate-300 md:block">→</div>
            <component
              :is="step.length > 1 ? 'div' : 'button'"
              class="slab flex flex-col text-left md:text-center"
              :class="step.length > 1 ? 'slab-split' : 'flow-step px-[22px] pb-[18px] pt-[22px]'"
              @click="step.length === 1 && router.push(step[0].route)"
            >
              <div class="num text-[56px] font-bold leading-none" :class="{ 'piece cut-h rounded-t-[11px] px-[22px] pb-3 pt-[22px]': step.length > 1 }">{{ String(index + 1).padStart(2, '0') }}</div>
              <div class="grid flex-1" :class="step.length > 1 ? 'md:grid-cols-[1fr_auto_1fr]' : 'mt-3'">
                <template v-for="(card, i) in step" :key="card.title">
                  <div v-if="i" class="flex items-center gap-1.5 text-xs text-slate-500 md:flex-col">
                    <i class="cut-v h-0.5 flex-1 md:h-auto md:w-0.5" />{{ $t('common.或') }}<i class="cut-v h-0.5 flex-1 md:h-auto md:w-0.5" />
                  </div>
                  <component
                    :is="step.length > 1 ? 'button' : 'div'"
                    :class="{ 'piece flow-step flex flex-col rounded-[10px] px-[22px] py-4 text-left md:px-[18px] md:text-center': step.length > 1 }"
                    @click="step.length > 1 && router.push(card.route)"
                  >
                    <div class="text-xl font-bold text-slate-900">{{ card.title }}</div>
                    <div class="mt-2 text-sm leading-relaxed text-slate-500">{{ card.description }}</div>
                    <div class="mt-3 text-xs text-slate-500">{{ card.chips.join(' · ') }}</div>
                  </component>
                </template>
              </div>
            </component>
          </template>
        </div>
      </div>
    </section>

    <!-- Workflow: one line as a reminder; each step's description shows on hover -->
    <section id="workflows" class="px-6 pb-16 pt-3.5">
      <div class="mx-auto max-w-6xl">
       <div class="bubble inline-flex flex-wrap items-baseline gap-x-5 gap-y-1.5 rounded-[22px] px-[22px] py-[9px]">
        <p class="text-sm font-medium uppercase tracking-widest text-blue-600">{{ $t('platform.howItWorks') }}</p>
        <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm text-slate-500">
          <template v-for="(step, index) in workflowSteps" :key="step.code">
            <span v-if="index" class="text-slate-300">→</span>
            <span :title="step.description">{{ step.code }} <span class="font-medium text-slate-700">{{ step.title }}</span></span>
          </template>
        </div>
       </div>
      </div>
    </section>
  </main>

  <index_footer />
</template>

<script setup lang="ts">
import { translate } from '@/i18n'
import { computed } from 'vue'

import { useRouter } from 'vue-router'
import {
  ArrowRight,
  FlaskConical,
  Funnel,
  Atom,
} from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import AlphaHelixIcon from '@/components/Layout/AlphaHelixIcon.vue'
import index_header from '@/pages/home/components/Header.vue'
import index_footer from '@/pages/home/components/Footer.vue'

const router = useRouter()

const moduleCards = computed(() => [
  {
    title: translate('platform.proteinPreparation'),
    description: translate('platform.homePrepareCard'),
    route: '/protein-preparation',
    icon: AlphaHelixIcon,
    chips: [translate('platform.proteinGuided'), translate('platform.sharedContext')],
  },
  {
    title: translate('platform.deNovoGeneration'),
    description: translate('platform.surfgenCard'),
    route: '/molgen',
    icon: Atom,
    chips: ['SurfGen', 'ECloudGen', 'SDF / CSV'],
  },
  {
    title: translate('platform.leadOptimization'),
    description: translate('platform.homeOptimizeCard'),
    route: '/molopt',
    icon: FlaskConical,
    chips: ['DELETE', 'EPSO'],
  },
  {
    title: translate('platform.postprocessing'),
    description: translate('platform.postprocessingDescription'),
    route: '/postprocessing',
    icon: Funnel,
    chips: ['TarPass', 'CSV / SDF'],
  },
])

// flow order: prepare, then generate OR optimize, then evaluate
const moduleSteps = computed(() => [moduleCards.value.slice(0, 1), moduleCards.value.slice(1, 3), moduleCards.value.slice(3)])

const workflowSteps = computed(() => [
  {
    code: '01',
    title: translate('platform.prepareContext'),
    description: translate('platform.homePrepareCard'),
  },
  {
    code: '02',
    title: translate('platform.chooseModel'),
    description: translate('platform.homeModelStep'),
  },
  {
    code: '03',
    title: translate('platform.reviewResults'),
    description: translate('platform.resultsStep'),
  },
  { code: '04', title: translate('platform.postprocessing'), description: translate('platform.postprocessStep') },
])

function scrollTo(id: string) {
  const el = document.getElementById(id)
  if (!el) return
  const top = el.getBoundingClientRect().top + window.scrollY - 80
  window.scrollTo({ top, behavior: 'smooth' })
}
</script>

<style scoped>
section {
  scroll-margin-top: 80px;
}
/* one continuous pale-blue ground behind hero, modules and usage line */
.home-ground { background: linear-gradient(180deg, rgb(var(--action-primary-rgb) / 0) 0px, rgb(var(--action-primary-rgb) / .08) 440px, rgb(var(--action-primary-rgb) / .03) 900px, rgb(var(--action-primary-rgb) / .03) 100%), rgb(var(--surface-rgb)); }

/* raised finish shared by the hero buttons, the step slabs and the usage bubble */
.key, .key:hover, .bubble {
  border: 1px solid rgb(var(--action-primary-rgb) / .22); border-bottom: 3px solid rgb(var(--action-primary-rgb) / .36);
  background: linear-gradient(180deg, rgb(var(--action-primary-rgb) / 0), rgb(var(--action-primary-rgb) / .14)), rgb(var(--surface-rgb));
  box-shadow: inset 0 1px 0 #fff, 0 2px 4px rgb(var(--action-primary-rgb) / .08), 0 8px 16px rgb(var(--action-primary-rgb) / .12);
}
.key { height: 42px; border-radius: 8px; transition: transform .2s ease; }
.key:hover { transform: translateY(-2px); }
.key-primary, .key-primary:hover {
  border-color: rgb(var(--action-hover-rgb)); border-bottom-color: rgb(var(--text-primary-rgb) / .6);
  background: linear-gradient(180deg, rgb(var(--action-primary-rgb)), rgb(var(--action-hover-rgb)));
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, .3), 0 2px 4px rgb(var(--action-primary-rgb) / .2), 0 10px 20px rgb(var(--action-primary-rgb) / .28);
}
.bubble { border-bottom-width: 2px; }

.slab {
  border-radius: 12px; border: 1px solid rgb(var(--action-primary-rgb) / .2); border-bottom: 4px solid rgb(var(--action-primary-rgb) / .4);
  background: linear-gradient(180deg, rgb(var(--action-primary-rgb) / 0) 0%, rgb(var(--action-primary-rgb) / .07) 45%, rgb(var(--action-primary-rgb) / .22) 100%), rgb(var(--surface-rgb));
  box-shadow: inset 0 1px 0 #fff, 0 2px 4px rgb(var(--action-primary-rgb) / .08), 0 10px 22px rgb(var(--action-primary-rgb) / .12);
  transition: transform .2s ease, box-shadow .2s ease;
}
button.slab:hover { transform: translateY(-4px); box-shadow: inset 0 1px 0 #fff, 0 4px 8px rgb(var(--action-primary-rgb) / .1), 0 20px 36px rgb(var(--action-primary-rgb) / .2); }
button.slab:active { transform: translateY(1px); border-bottom-width: 2px; }
.num { color: rgb(var(--action-primary-rgb) / .32); transition: color .2s ease; }
.slab:hover .num { color: rgb(var(--action-primary-rgb)); }
/* step two: the cuts, and each piece lifting on its own (pieces are see-through, the slab's gradient shows) */
.cut-h { border-bottom: 2px solid rgb(var(--action-primary-rgb) / .34); }
.cut-v { background: rgb(var(--action-primary-rgb) / .34); box-shadow: 0 1px 0 #fff; }
@media (min-width: 768px) { .cut-v { box-shadow: 1px 0 0 #fff; } }
.piece { position: relative; transition: transform .2s ease, box-shadow .2s ease; }
.piece:hover { z-index: 1; transform: translateY(-5px); box-shadow: 0 0 0 1px rgb(var(--action-primary-rgb) / .22), 0 4px 8px rgb(var(--action-primary-rgb) / .12), 0 20px 36px rgb(var(--action-primary-rgb) / .24); }
button.piece:active { transform: translateY(1px); }
@media (prefers-reduced-motion: reduce) { .key, .slab, .piece { transition: none; } .key:hover, .slab:hover, .piece:hover { transform: none; } }
</style>

<route lang="yaml">
meta:
  layout: blank
</route>
