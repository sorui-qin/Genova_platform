<template>
  <index_header />

  <main class="bg-white text-slate-900">
    <section id="overview" class="px-6 pb-20 pt-28">
      <div class="mx-auto max-w-6xl">
        <h1 class="max-w-3xl text-4xl font-bold leading-[1.15] tracking-tight text-slate-900 sm:text-5xl">
          {{ $t('platform.homeTitle') }}
        </h1>
        <p class="mt-5 max-w-2xl text-lg leading-relaxed text-slate-500">
          {{ $t('platform.homeDescription') }}
        </p>
        <div class="mt-8 flex flex-wrap gap-3">
          <Button
            class="h-10 rounded-none bg-blue-600 px-5 text-sm font-medium text-white hover:bg-blue-700"
            @click="router.push('/dashboard')"
          >
            {{ $t('platform.openDashboard') }}
            <ArrowRight class="ml-2 h-4 w-4" />
          </Button>
          <Button
            variant="outline"
            class="h-10 rounded-none border-slate-300 px-5 text-sm font-medium text-slate-700 hover:bg-slate-50"
            @click="router.push('/help')"
          >
            {{ $t('platform.usageGuide') }}
          </Button>
        </div>
      </div>
    </section>

    <!-- One list in order of use, numbered 01-04 as before. -->
    <section id="modules" class="border-t border-slate-200 bg-slate-50 px-6 py-20">
      <div class="mx-auto max-w-6xl">
        <h2 class="text-2xl font-bold tracking-tight sm:text-3xl">{{ $t('platform.howItWorks') }}</h2>

        <!-- No boxes: a large pale number, then the agreed title, description and keywords. A step lifts a little under the pointer and opens its tool page on click. -->
        <div class="mt-10 grid gap-x-12 md:grid-cols-2">
          <button
            v-for="(card, index) in moduleCards"
            :key="card.title"
            class="flow-step group grid grid-cols-[96px_1fr] gap-2 border-t border-slate-200 px-4 py-8 text-left"
            @click="router.push(card.route)"
          >
            <div class="text-[56px] font-bold leading-none text-slate-300 transition-colors duration-200 group-hover:text-blue-600">{{ String(index + 1).padStart(2, '0') }}</div>
            <div>
              <div class="text-xl font-bold text-slate-900">{{ card.title }}</div>
              <div class="mt-2 text-sm leading-relaxed text-slate-500">{{ card.description }}</div>
              <div class="mt-3 text-xs text-slate-500">{{ card.chips.join(' · ') }}</div>
            </div>
          </button>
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
