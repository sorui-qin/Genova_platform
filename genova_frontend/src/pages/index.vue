<template>
  <index_header />

  <main class="bg-white text-slate-900">
    <!-- Hero -->
    <section id="overview" class="px-6 pb-8 pt-[84px]">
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
          <Button
            class="h-10 rounded-none bg-blue-600 px-5 text-sm font-medium text-white hover:bg-blue-700"
            @click="router.push('/dashboard')"
          >
            {{ $t('platform.dashboard') }}
            <ArrowRight class="ml-2 h-4 w-4" />
          </Button>
          <Button variant="outline" class="h-10 rounded-none px-5" @click="router.push('/agent')">{{ $t('platform.homeAssistant') }}</Button>
          <Button
            variant="outline"
            class="h-10 rounded-none border-slate-300 px-5 text-sm font-medium text-slate-700 hover:bg-slate-50"
            @click="scrollTo('modules')"
          >
            {{ $t('platform.exploreModules') }}
          </Button>
        </div>
      </div>
    </section>

    <!-- Modules -->
    <section id="modules" class="border-t border-slate-200 bg-slate-50 px-6 py-8">
      <div class="mx-auto max-w-6xl">
        <p class="mb-2 text-sm font-medium uppercase tracking-widest text-blue-600">{{ $t('platform.modules') }}</p>
        <h2 class="text-2xl font-bold tracking-tight sm:text-3xl">{{ $t('platform.chooseWorkflow') }}</h2>

        <!-- The four tools as the three steps of the flow; step two is a choice between two tools. No boxes: a large pale
             number per step, then title, description and keywords. A tool lifts a little under the pointer and opens its page on click. -->
        <div class="mt-[18px] grid md:grid-cols-[1fr_56px_2fr_56px_1fr]">
          <template v-for="(step, index) in moduleSteps" :key="index">
            <div v-if="index" class="hidden pt-5 text-center text-[26px] leading-[56px] text-slate-300 md:block">→</div>
            <div class="group border-t border-slate-200 pt-5">
              <div class="text-[56px] font-bold leading-none text-slate-300 transition-colors duration-200 group-hover:text-blue-600 md:text-center">{{ String(index + 1).padStart(2, '0') }}</div>
              <div class="mt-3 grid" :class="{ 'md:grid-cols-[1fr_auto_1fr] md:gap-x-5': step.length > 1 }">
                <template v-for="(card, i) in step" :key="card.title">
                  <div v-if="i" class="my-1 flex items-center gap-2.5 text-xs text-slate-500 md:mb-3.5 md:mt-2 md:flex-col">
                    <i class="h-px flex-1 bg-slate-200 md:h-auto md:w-px" />{{ $t('common.或') }}<i class="h-px flex-1 bg-slate-200 md:h-auto md:w-px" />
                  </div>
                  <button class="flow-step -ml-3 self-start px-3 pb-3.5 pt-2 text-left" @click="router.push(card.route)">
                    <div class="text-xl font-bold text-slate-900">{{ card.title }}</div>
                    <div class="mt-2 text-sm leading-relaxed text-slate-500">{{ card.description }}</div>
                    <div class="mt-3 text-xs text-slate-500">{{ card.chips.join(' · ') }}</div>
                  </button>
                </template>
              </div>
            </div>
          </template>
        </div>
      </div>
    </section>

    <!-- Workflow: one line as a reminder; each step's description shows on hover -->
    <section id="workflows" class="border-t border-slate-200 bg-slate-50 px-6 py-4">
      <div class="mx-auto flex max-w-6xl flex-wrap items-baseline gap-x-5 gap-y-1.5">
        <p class="text-sm font-medium uppercase tracking-widest text-blue-600">{{ $t('platform.howItWorks') }}</p>
        <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm text-slate-500">
          <template v-for="(step, index) in workflowSteps" :key="step.code">
            <span v-if="index" class="text-slate-300">→</span>
            <span :title="step.description">{{ step.code }} <span class="font-medium text-slate-700">{{ step.title }}</span></span>
          </template>
        </div>
      </div>
    </section>

    <!-- CTA -->
    <section class="border-t border-slate-200 bg-slate-50 px-6 py-[26px]">
      <div class="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4">
        <h2 class="text-2xl font-bold tracking-tight sm:text-3xl">{{ $t('platform.startWorkflow') }}</h2>
        <Button
          class="h-10 rounded-none bg-blue-600 px-5 text-sm font-medium text-white hover:bg-blue-700"
          @click="router.push('/dashboard')"
        >
          {{ $t('platform.dashboard') }}
          <ArrowRight class="ml-2 h-4 w-4" />
        </Button>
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
.flow-step { transition: transform .2s ease, box-shadow .2s ease, background-color .2s ease; }
.flow-step:hover { transform: translateY(-4px); background-color: #fff; box-shadow: 0 12px 28px rgba(15, 23, 42, .08); }
@media (prefers-reduced-motion: reduce) { .flow-step { transition: none; } .flow-step:hover { transform: none; } }
</style>

<route lang="yaml">
meta:
  layout: blank
</route>
