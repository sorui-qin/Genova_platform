<template>
  <index_header />

  <main class="home text-slate-900" :class="{ 'home-live': live }">
    <!-- Hero: text and the three entry buttons on the left, a still molecule on the right -->
    <section id="overview" class="px-6 pb-20 pt-28">
      <div class="relative mx-auto max-w-6xl">
        <p class="mb-4 text-sm font-medium uppercase tracking-widest text-blue-600">
          {{ $t('platform.homeEyebrow') }}
        </p>
        <h1 class="home-title max-w-3xl text-4xl font-bold leading-[1.15] tracking-tight text-slate-900 sm:text-5xl">
          {{ $t('platform.homeTitle') }}
        </h1>
        <p class="mt-5 max-w-[34rem] text-lg leading-relaxed text-slate-500">
          {{ $t('platform.homeDescription') }}
        </p>
        <div class="mt-10 flex flex-wrap items-center gap-5">
          <!-- Dashboard: on hover the circle runs to the right end and leaves a blue trail; the label turns white -->
          <button type="button" class="go" @click="router.push('/dashboard')">
            <span class="go-trail" />
            <span class="go-ball">
              <svg viewBox="0 0 34 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1 8h31M25 1.5 32 8l-7 6.5" /></svg>
            </span>
            <span class="go-text"><span class="go-roll" :data-label="$t('platform.dashboard')">{{ $t('platform.dashboard') }}</span></span>
          </button>
          <!-- Assistant and module list share one bar; the blue thumb rests on the first and follows the pointer -->
          <div ref="segEl" class="seg" @pointerleave="hot = 0">
            <button type="button" :class="{ hot: hot === 0 }" @pointerenter="hot = 0" @focus="hot = 0" @click="router.push('/agent')">{{ $t('platform.homeAssistant') }}</button>
            <button type="button" :class="{ hot: hot === 1 }" @pointerenter="hot = 1" @focus="hot = 1" @click="scrollTo('modules')">{{ $t('platform.exploreModules') }}</button>
            <span class="seg-thumb" :style="thumb" />
          </div>
        </div>
        <HeroMolecule />
      </div>
    </section>

    <!-- Modules: label, bar, number and title; on hover the bar swells into a blue block. Each opens its tool page -->
    <section id="modules" class="px-6 py-20">
      <div class="mx-auto max-w-6xl">
        <p class="mb-2 text-sm font-medium uppercase tracking-widest text-blue-600">{{ $t('platform.modules') }}</p>
        <h2 class="text-2xl font-bold tracking-tight sm:text-3xl">{{ $t('platform.chooseWorkflow') }}</h2>

        <div ref="stepsEl" class="mt-10 grid items-start gap-x-12 md:grid-cols-2">
          <button
            v-for="(card, index) in moduleCards"
            :key="card.route"
            type="button"
            class="flow-step"
            @click="router.push(card.route)"
          >
            <span class="flow-label text-xs">{{ card.chips.join(' · ') }}</span>
            <span class="flow-bar" />
            <span class="flow-num font-bold">{{ String(index + 1).padStart(2, '0') }}</span>
            <span class="flow-title font-bold text-slate-900">{{ card.title }}</span>
            <span class="flow-desc text-sm leading-relaxed text-slate-500">{{ card.description }}</span>
            <span class="flow-fill" />
          </button>
        </div>
      </div>
    </section>

    <!-- Workflow: the three stages of the platform on one thin axis (no numbers: the axis gives the order) -->
    <section id="workflows" class="border-t border-slate-200 px-6 py-20">
      <div class="mx-auto max-w-6xl">
        <p class="mb-2 text-sm font-medium uppercase tracking-widest text-blue-600">{{ $t('platform.howItWorks') }}</p>
        <h2 class="text-2xl font-bold tracking-tight sm:text-3xl">{{ $t('platform.twoWorkflows') }}</h2>

        <div ref="flowEl" class="wf" :class="{ 'wf-anim': flowArmed, 'wf-run': flowSeen }">
          <div v-for="stage in workflowStages" :key="stage.title" class="wf-stage">
            <h3 class="font-semibold text-slate-900">{{ stage.title }}</h3>
            <p v-for="line in stage.lines" :key="line.text" class="text-slate-500"><b v-if="line.name">{{ line.name }}</b>{{ line.text }}</p>
          </div>
          <span class="wf-axis" aria-hidden="true" />
        </div>
      </div>
    </section>
  </main>

  <index_footer />
</template>

<script setup lang="ts">
import { translate } from '@/i18n'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { useRouter } from 'vue-router'
import {
  FlaskConical,
  Funnel,
  Atom,
} from 'lucide-vue-next'
import AlphaHelixIcon from '@/components/Layout/AlphaHelixIcon.vue'
import index_header from '@/pages/home/components/Header.vue'
import index_footer from '@/pages/home/components/Footer.vue'
import HeroMolecule from '@/pages/home/components/HeroMolecule.vue'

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

// Protein preparation, then generation or optimization (two parallel modules), then evaluation, from which selected candidates
// can go back to optimization. Stage and model names are the module entries' own.
const workflowStages = computed((): { title: string; lines: { name?: string; text: string }[] }[] => {
  const [prepare, generate, optimize, evaluate] = moduleCards.value
  const models = (card: { chips: string[] }) => card.chips.filter(chip => !chip.includes('/')).join(' · ')
  return [
    { title: prepare.title, lines: [{ text: prepare.description }, { text: translate('platform.homeStageContext') }] },
    {
      title: translate('platform.homeStageDesign'),
      lines: [{ name: generate.title, text: models(generate) }, { name: optimize.title, text: models(optimize) }],
    },
    { title: evaluate.title, lines: [{ text: translate('platform.postprocessStep') }, { text: translate('platform.homeStageLoop') }] },
  ]
})

const segEl = ref<HTMLElement>()
const stepsEl = ref<HTMLElement>()
const flowEl = ref<HTMLElement>()
const hot = ref(0)                              // which item of the bar the thumb sits on
const thumb = ref({ left: '6px', width: '0px' })
const live = ref(false)                         // false for the first frame, so nothing animates into place on load
const flowArmed = ref(false)                    // set on mount: without script the stages simply show
const flowSeen = ref(false)
let observers: { disconnect(): void }[] = []

function placeThumb() {
  const button = segEl.value?.querySelectorAll('button')[hot.value]
  if (button) thumb.value = { left: `${button.offsetLeft}px`, width: `${button.offsetWidth}px` }
}
// The blue fill of a module entry rests clipped to its bar; the bar's place depends on the text above it, so it is measured.
function placeFills() {
  for (const step of stepsEl.value?.querySelectorAll<HTMLElement>('.flow-step') ?? []) {
    const bar = step.querySelector<HTMLElement>('.flow-bar')
    if (!bar) continue
    step.style.setProperty('--fill-top', `${bar.offsetTop}px`)
    step.style.setProperty('--fill-left', `${bar.offsetLeft}px`)
    step.style.setProperty('--fill-right', `${step.clientWidth - bar.offsetLeft - bar.offsetWidth}px`)
    step.style.setProperty('--fill-bottom', `${step.clientHeight - bar.offsetTop - bar.offsetHeight}px`)
  }
}
watch(hot, placeThumb)

onMounted(() => {
  flowArmed.value = true
  placeThumb()
  placeFills()
  const sizes = new ResizeObserver(() => { placeThumb(); placeFills() })      // text changes with the language and the fonts
  if (segEl.value) sizes.observe(segEl.value)
  stepsEl.value?.querySelectorAll('.flow-step').forEach(step => sizes.observe(step))
  const seen = new IntersectionObserver(entries => {
    if (entries.some(entry => entry.isIntersecting)) { flowSeen.value = true; seen.disconnect() }
  }, { threshold: 0.4 })
  if (flowEl.value) seen.observe(flowEl.value)
  observers = [sizes, seen]
  nextTick(() => requestAnimationFrame(() => { live.value = true }))
})
onBeforeUnmount(() => observers.forEach(observer => observer.disconnect()))

function scrollTo(id: string) {
  const el = document.getElementById(id)
  if (!el) return
  const top = el.getBoundingClientRect().top + window.scrollY - 80
  window.scrollTo({ top, behavior: 'smooth' })
}
</script>

<style scoped>
/* Colours come only from the theme variables and white. No entrance animations; hover changes take at most .45s and go back in .35s. */
.home {
  --action: var(--action-primary-rgb);
  --ink: var(--text-primary-rgb);
  --spring: cubic-bezier(.34, 1.4, .64, 1);
  --soft: cubic-bezier(.34, 1.2, .64, 1);
  --ease: cubic-bezier(.65, 0, .35, 1);
  background: rgb(var(--page-bg-rgb));
}
section { scroll-margin-top: 80px; }
/* the white hero fades into the page grey of the module band; the edge is a hairline with a faint shade under it */
#overview { background: linear-gradient(rgb(var(--surface-rgb)) 40%, rgb(var(--page-bg-rgb))); }
#modules { position: relative; border-top: 1px solid rgb(var(--ink) / .12); background: linear-gradient(rgb(var(--ink) / .025), rgb(var(--ink) / 0) 120px); }
#workflows { background: rgb(var(--surface-rgb) / .6); }
.home-title { text-wrap: balance; }
@media (min-width: 1181px) { .home-title { max-width: 624px; } }   /* stays left of the molecule */

/* ---- Dashboard button */
.go { position: relative; isolation: isolate; display: inline-flex; align-items: center; overflow: hidden; height: 60px; padding: 0 36px 0 78px;
  border-radius: 999px; background: rgb(var(--surface-rgb)); color: rgb(var(--ink)); box-shadow: inset 0 0 0 1.5px rgb(var(--ink) / .7); font-size: 21px; }
.go-trail { position: absolute; left: 0; top: 0; bottom: 0; z-index: -1; width: 60px; border-radius: 999px; background: rgb(var(--action));
  transition: width .35s var(--soft); }
.go-ball { position: absolute; left: 0; top: 0; z-index: 2; display: grid; place-items: center; width: 60px; height: 60px; border-radius: 50%;
  background: rgb(var(--action)); color: #fff; transition: left .35s var(--soft), background-color .25s ease, color .25s ease, box-shadow .25s ease; }
.go-ball svg { width: 38px; height: 16px; transition: transform .15s ease; }
.go-text { position: relative; z-index: 1; display: block; overflow: hidden; height: 1.4em; line-height: 1.4em; transition: transform .35s var(--soft); }
.go-roll { display: block; white-space: nowrap; transition: transform .35s var(--soft); }
.go-roll::after { content: attr(data-label); display: block; color: #fff; }   /* the white copy that rolls in on hover */
.go:is(:hover, :focus-visible) .go-trail { width: 100%; transition: width .45s var(--ease); }
.go:is(:hover, :focus-visible) .go-ball { left: calc(100% - 60px); background: #fff; color: rgb(var(--action)); box-shadow: inset 0 0 0 2.5px rgb(var(--action));
  transition: left .45s var(--ease), background-color .2s ease .3s, color .2s ease .3s, box-shadow .2s ease .3s; }
.go:is(:hover, :focus-visible) .go-text { transform: translateX(-50px); transition: transform .45s var(--ease); }
.go:is(:hover, :focus-visible) .go-roll { transform: translateY(-1.4em); transition: transform .4s var(--ease) .05s; }
.go:active .go-ball svg { transform: translateX(6px); }

/* ---- assistant | modules bar */
.seg { position: relative; isolation: isolate; display: inline-flex; align-items: center; max-width: 100%; height: 60px; padding: 6px; border-radius: 999px;
  background: rgb(var(--surface-rgb)); box-shadow: 0 10px 30px rgb(var(--ink) / .08), 0 0 0 1px rgb(var(--ink) / .06); }
.seg > button { position: relative; z-index: 1; height: 48px; padding: 0 26px; border-radius: 999px; color: rgb(var(--action)); font-size: 16px;
  white-space: nowrap; transition: color .35s ease; }
.seg > button.hot { color: #fff; }
.seg-thumb { position: absolute; top: 6px; bottom: 6px; z-index: 0; border-radius: 999px; background: rgb(var(--action)); box-shadow: 0 6px 18px rgb(var(--action) / .35); }
.home-live .seg-thumb { transition: left .35s var(--spring), width .35s var(--spring), transform .25s var(--spring); }
.seg > button:active ~ .seg-thumb { transform: scale(.94); }
@media (max-width: 480px) { .seg > button { padding: 0 14px; font-size: 14px; } }

/* ---- module entries */
.flow-step { position: relative; isolation: isolate; display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 8px 16px;
  grid-template-areas: "label label" "bar bar" "num title" "desc desc"; padding: 34px 28px 32px; border-top: 1px solid rgb(var(--ink) / .1);
  text-align: left; transition: transform .35s var(--soft), box-shadow .3s ease; }
@media (min-width: 768px) { .flow-step:nth-child(even) { margin-top: 64px; } }
.flow-step > span { position: relative; z-index: 1; transition: color .25s ease; }
.flow-label { grid-area: label; margin-bottom: 10px; letter-spacing: .08em; color: rgb(var(--ink) / .55); }
.flow-bar { grid-area: bar; width: 64%; height: 5px; margin-bottom: 20px; }   /* keeps the place: what shows is the top edge of the fill */
.flow-num { grid-area: num; align-self: end; font-size: 46px; line-height: .9; color: rgb(var(--action) / .42); }
.flow-title { grid-area: title; align-self: end; font-size: 24px; line-height: 1.1; }
.flow-desc { grid-area: desc; max-width: 30rem; margin-top: 16px; }
.flow-step > .flow-fill { position: absolute; inset: 0; z-index: 0; pointer-events: none; background: rgb(var(--action));
  clip-path: inset(var(--fill-top, 0) var(--fill-right, 100%) var(--fill-bottom, 100%) var(--fill-left, 0)); }
.home-live .flow-fill { transition: clip-path .35s var(--soft); }
.flow-step:is(:hover, :focus-visible) { transform: translateY(-8px); box-shadow: 0 22px 44px rgb(var(--action) / .28); transition: transform .35s var(--ease), box-shadow .3s ease; }
.flow-step:active { transform: translateY(-3px) scale(.985); transition-duration: .12s; }
.flow-step:is(:hover, :focus-visible) > .flow-fill { clip-path: inset(0); transition: clip-path .4s var(--ease); }
.flow-step:is(:hover, :focus-visible) > :is(.flow-num, .flow-title) { color: #fff; transition: color .3s ease .12s; }
.flow-step:is(:hover, :focus-visible) > .flow-desc { color: rgb(255 255 255 / .86); transition: color .3s ease .12s; }
.flow-step:is(:hover, :focus-visible) > .flow-label { color: rgb(255 255 255 / .7); transition: color .3s ease .12s; }

/* ---- workflow: stacked on narrow screens; from 900px three stages alternating above and below one axis */
.wf { display: grid; gap: 24px; margin-top: 36px; }
.wf-stage h3 { font-size: 17px; line-height: 1.35; }
.wf-stage p { margin-top: 2px; font-size: 13px; line-height: 1.55; text-wrap: pretty; }
.wf-stage b { margin-right: 10px; font-weight: 600; color: rgb(var(--ink) / .85); }
.wf-axis { display: none; }
@media (min-width: 900px) {
  .wf { grid-template-columns: repeat(3, minmax(0, 1fr)); grid-template-rows: auto 1px auto; gap: 0; }
  .wf-stage { position: relative; grid-row: 1; padding: 0 26px 22px 14px; }
  .wf-stage:nth-child(2) { grid-row: 3; grid-column: 2; padding: 22px 26px 0 14px; }
  .wf-stage:nth-child(3) { grid-column: 3; }
  .wf-stage::after { content: ''; position: absolute; left: 0; top: 0; bottom: 0; width: 1px; background: rgb(var(--ink) / .14); }
  .wf-stage::before { content: ''; position: absolute; left: -4px; bottom: -5px; z-index: 1; width: 9px; height: 9px; border-radius: 50%;
    background: rgb(var(--surface-rgb)); box-shadow: inset 0 0 0 1.5px rgb(var(--action) / .55); }
  .wf-stage:nth-child(2)::before { top: -5px; bottom: auto; }
  .wf-axis { display: block; grid-column: 1 / -1; grid-row: 2; height: 1px; background: rgb(var(--ink) / .18); transform-origin: left; }
}
/* the axis draws in half a second the first time it is seen */
@media (min-width: 900px) and (prefers-reduced-motion: no-preference) {
  .wf-anim .wf-axis { transform: scaleX(0); transition: transform .5s var(--ease); }
  .wf-anim .wf-stage { opacity: 0; transform: translateY(8px); transition: opacity .3s ease, transform .3s ease; }
  .wf-anim .wf-stage:nth-child(2) { transform: translateY(-8px); transition-delay: .1s; }
  .wf-anim .wf-stage:nth-child(3) { transition-delay: .2s; }
  .wf-anim.wf-run .wf-axis { transform: none; }
  .wf-anim.wf-run .wf-stage { opacity: 1; transform: none; }
}
@media (prefers-reduced-motion: reduce) {
  .go, .go *, .seg *, .flow-step, .flow-step * { transition: none !important; }
  .flow-step:is(:hover, :focus-visible), .flow-step:active { transform: none; }
}
</style>

<route lang="yaml">
meta:
  layout: blank
</route>
