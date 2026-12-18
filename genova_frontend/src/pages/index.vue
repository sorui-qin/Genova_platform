<template>
  <div class="home-page">
    <HomeHeader />

    <main>
      <section id="overview" class="home-hero">
        <div class="home-container home-hero-grid">
          <div class="home-hero-copy">
            <h1>{{ $t('platform.homeTitle') }}</h1>
            <p>{{ $t('platform.homeDescription') }}</p>
            <div class="home-entry-actions">
              <RouterLink to="/dashboard" class="home-button home-button-primary">
                {{ $t('platform.openDashboard') }}
                <ArrowRight aria-hidden="true" />
              </RouterLink>
              <RouterLink to="/examples" class="home-button home-button-secondary">
                <Library aria-hidden="true" />
                {{ $t('platform.tryExample') }}
              </RouterLink>
              <RouterLink to="/help" class="home-button home-button-secondary">
                <BookOpen aria-hidden="true" />
                {{ $t('platform.usageGuide') }}
              </RouterLink>
            </div>
          </div>
          <div v-if="showMolecule" class="home-visual">
            <HeroMolecule />
          </div>
        </div>
      </section>

      <section id="modules" class="home-section home-workflow-section">
        <div class="home-container">
          <h2 id="workflows">{{ $t('platform.howItWorks') }}</h2>
          <div class="home-workflow" role="group" :aria-label="$t('platform.homeWorkflowSummary')">
            <RouterLink to="/agent" class="home-assistant-node home-assistant-primary">
              <div class="home-assistant-icon"><Bot aria-hidden="true" /></div>
              <div class="home-assistant-copy">
                <h3>{{ $t('platform.homeWorkflowAssistant') }}</h3>
                <p>{{ $t('platform.homeWorkflowAssistantDescription') }}</p>
              </div>
              <ArrowRight class="home-assistant-arrow" aria-hidden="true" />
            </RouterLink>
            <div class="home-support-connector" aria-hidden="true" />
            <div class="home-flow-group">
              <div class="home-flow-group-label">{{ $t('platform.homeComputationalWorkflow') }}</div>
              <div ref="flowGraph" class="home-flow-graph">
                <svg v-if="flowLayout" class="home-flow-lines" :viewBox="`0 0 ${flowLayout.width} ${flowLayout.height}`" aria-hidden="true">
                  <path :d="flowLayout.main" />
                  <path class="home-flow-return" :d="flowLayout.feedback" />
                  <path class="home-flow-tips" :d="flowLayout.tips" />
                  <path class="home-flow-return-tip" :d="flowLayout.returnTip" />
                </svg>
                <RouterLink
                  v-for="card in moduleCards"
                  :key="card.id"
                  :to="card.route"
                  :class="['home-flow-card', `home-flow-${card.id}`]"
                  :data-flow-node="card.id"
                >
                  <div class="home-flow-card-heading">
                    <div class="home-flow-card-icon"><component :is="card.icon" aria-hidden="true" /></div>
                    <h3>{{ card.title }}</h3>
                  </div>
                  <p>{{ card.description }}</p>
                  <div class="home-flow-card-footer">
                    <div v-if="card.models.length" class="home-models">
                      <span v-for="model in card.models" :key="model">{{ model }}</span>
                    </div>
                    <ArrowRight class="home-flow-card-arrow" aria-hidden="true" />
                  </div>
                </RouterLink>
                <span v-if="flowLayout" class="home-flow-feedback-label" :style="{ left: `${flowLayout.labelX}px`, top: `${flowLayout.labelY}px` }">{{ $t('platform.homeContinueOptimization') }}</span>
              </div>
            </div>
            <div class="home-support-connector" aria-hidden="true" />
            <div class="home-assistant-node home-assistant-context">
              <div class="home-assistant-icon"><MessageSquare aria-hidden="true" /></div>
              <div class="home-assistant-copy">
                <h3>{{ $t('platform.homeModuleAssistant') }}</h3>
                <p>{{ $t('platform.homeModuleAssistantDescription') }}</p>
              </div>
            </div>
          </div>
        </div>
      </section>
    </main>

    <HomeFooter />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref, shallowRef } from 'vue'
import { RouterLink } from 'vue-router'
import { useMediaQuery } from '@vueuse/core'
import { ArrowRight, BookOpen, Bot, FlaskConical, Funnel, Library, MessageSquare, Sparkles } from 'lucide-vue-next'
import AlphaHelixIcon from '@/components/Layout/AlphaHelixIcon.vue'
import { translate } from '@/i18n'
import HomeHeader from '@/pages/home/components/Header.vue'
import HomeFooter from '@/pages/home/components/Footer.vue'
import HeroMolecule from '@/pages/home/components/HeroMolecule.vue'

const showMolecule = useMediaQuery('(min-width: 960px)')

const moduleCards = computed(() => [
  {
    title: translate('platform.proteinPreparation'),
    description: translate('platform.homePrepareCard'),
    id: 'prepare',
    route: '/protein-preparation',
    icon: AlphaHelixIcon,
    models: [],
  },
  {
    title: translate('platform.deNovoGeneration'),
    description: translate('platform.surfgenCard'),
    id: 'generate',
    route: '/molgen',
    icon: Sparkles,
    models: ['SurfGen', 'ECloudGen'],
  },
  {
    title: translate('platform.leadOptimization'),
    description: translate('platform.homeOptimizeCard'),
    id: 'optimize',
    route: '/molopt',
    icon: FlaskConical,
    models: ['DELETE', 'EPSO'],
  },
  {
    title: translate('platform.postprocessing'),
    description: translate('platform.postprocessingDescription'),
    id: 'evaluate',
    route: '/postprocessing',
    icon: Funnel,
    models: ['TarPass'],
  },
])

// Keep the arrows attached to the actual card edges as the viewport or language changes.
const flowGraph = ref<HTMLElement>()
const flowLayout = shallowRef<{
  width: number
  height: number
  main: string
  feedback: string
  tips: string
  returnTip: string
  labelX: number
  labelY: number
} | null>(null)
let flowObserver: ResizeObserver | undefined

type FlowPoint = [number, number]

function roundedRoute(points: FlowPoint[], radius = 8) {
  let path = `M${points[0][0]} ${points[0][1]}`
  for (let i = 1; i < points.length - 1; i++) {
    const [px, py] = points[i - 1]
    const [x, y] = points[i]
    const [nx, ny] = points[i + 1]
    const incoming = Math.hypot(x - px, y - py)
    const outgoing = Math.hypot(nx - x, ny - y)
    const r = Math.min(radius, incoming / 2, outgoing / 2)
    if (!r) continue
    const before = [x - r * (x - px) / incoming, y - r * (y - py) / incoming]
    const after = [x + r * (nx - x) / outgoing, y + r * (ny - y) / outgoing]
    path += ` L${before[0]} ${before[1]} Q${x} ${y} ${after[0]} ${after[1]}`
  }
  const [x, y] = points[points.length - 1]
  return `${path} L${x} ${y}`
}

function updateFlowLayout() {
  const graph = flowGraph.value
  if (!graph) return
  const bounds = graph.getBoundingClientRect()
  if (!bounds.width || !bounds.height) return
  const cardBounds = (id: string) => {
    const box = graph.querySelector<HTMLElement>(`[data-flow-node="${id}"]`)!.getBoundingClientRect()
    const left = box.left - bounds.left, top = box.top - bounds.top
    return { left, top, right: left + box.width, bottom: top + box.height, x: left + box.width / 2, y: top + box.height / 2 }
  }
  const prepare = cardBounds('prepare'), generate = cardBounds('generate')
  const optimize = cardBounds('optimize'), evaluate = cardBounds('evaluate')
  const width = bounds.width, height = bounds.height, labelY = height - 16
  const rightTip = (x: number, y: number) => `M${x - 7} ${y - 3.5} L${x} ${y} L${x - 7} ${y + 3.5} Z`
  const downTip = (x: number, y: number) => `M${x - 3.5} ${y - 7} L${x} ${y} L${x + 3.5} ${y - 7} Z`
  const upTip = (x: number, y: number) => `M${x - 3.5} ${y + 7} L${x} ${y} L${x + 3.5} ${y + 7} Z`

  if (window.matchMedia('(min-width: 900px)').matches) {
    const genIn = generate.left - 1, optIn = optimize.left - 1, evalIn = evaluate.left - 1
    const optReturn = optimize.bottom + 2
    const fork = (prepare.right + generate.left) / 2
    const merge = (generate.right + evaluate.left) / 2
    // A shared stem and rounded branch corners keep both sides of the flow visually symmetric.
    flowLayout.value = {
      width, height, labelY, labelX: (optimize.x + evaluate.x) / 2,
      main: [
        `M${prepare.right} ${prepare.y} H${fork}`,
        roundedRoute([
          [genIn, generate.y], [fork, generate.y],
          [fork, optimize.y], [optIn, optimize.y],
        ], 10),
        roundedRoute([
          [generate.right, generate.y], [merge, generate.y],
          [merge, optimize.y], [optimize.right, optimize.y],
        ], 10),
        `M${merge} ${evaluate.y} H${evalIn}`,
      ].join(' '),
      feedback: roundedRoute([
        [evaluate.x, evaluate.bottom], [evaluate.x, labelY],
        [optimize.x, labelY], [optimize.x, optReturn],
      ]),
      tips: [rightTip(genIn, generate.y), rightTip(optIn, optimize.y), rightTip(evalIn, evaluate.y)].join(' '),
      returnTip: upTip(optimize.x, optReturn),
    }
  } else {
    const fork = prepare.left - 12, merge = evaluate.right + 12
    const forkY = (prepare.bottom + generate.top) / 2
    const mergeY = (optimize.bottom + evaluate.top) / 2
    const genIn = generate.left - 4, optIn = optimize.left - 4, evalIn = evaluate.top - 4
    const returnX = 3, returnY = optimize.bottom - 14
    flowLayout.value = {
      width, height, labelY, labelX: (returnX + evaluate.x) / 2,
      main: [
        roundedRoute([[prepare.x, prepare.bottom], [prepare.x, forkY], [fork, forkY], [fork, optimize.y], [optIn, optimize.y]]),
        `M${fork} ${generate.y} H${genIn}`,
        roundedRoute([[generate.right, generate.y], [merge, generate.y], [merge, mergeY], [evaluate.x, mergeY], [evaluate.x, evalIn]]),
        `M${optimize.right} ${optimize.y} H${merge}`,
      ].join(' '),
      feedback: roundedRoute([[evaluate.x, evaluate.bottom], [evaluate.x, labelY], [returnX, labelY], [returnX, returnY], [optIn, returnY]]),
      tips: [rightTip(genIn, generate.y), rightTip(optIn, optimize.y), downTip(evaluate.x, evalIn)].join(' '),
      returnTip: rightTip(optIn, returnY),
    }
  }
}

onMounted(() => {
  updateFlowLayout()
  const graph = flowGraph.value
  if (graph) {
    const observer = new ResizeObserver(updateFlowLayout)
    observer.observe(graph)
    graph.querySelectorAll('[data-flow-node]').forEach(node => observer.observe(node))
    flowObserver = observer
  }
})
onBeforeUnmount(() => flowObserver?.disconnect())
</script>

<style src="./home/home.css"></style>

<route lang="yaml">
meta:
  layout: blank
</route>
