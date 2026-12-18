<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { ArrowLeft, BookOpen, ChevronRight, ExternalLink, Search, X, LayoutDashboard, Bot, Database, ListChecks, Atom, FlaskConical, Funnel, SlidersHorizontal, BarChart3, Library } from 'lucide-vue-next'
import AppFrame from '@/components/Layout/appFrame.vue'
import AlphaHelixIcon from '@/components/Layout/AlphaHelixIcon.vue'
import PageHeader from '@/components/workbench/PageHeader.vue'
import FeedbackState from '@/components/workbench/FeedbackState.vue'
import { Button } from '@/components/ui/button'
import HelpEntryCard from '@/components/help/HelpEntryCard.vue'
import { getHelpCatalog, type HelpCatalog, type HelpEntry, type HelpLanguage } from '@/api/help'
import { metricSections } from './data/metricSections'
import { presentHelpCatalog } from './data/guidePresentation'
import { copyText } from '@/utils/clipboard'
import { setLanguage } from '@/i18n'

const route = useRoute()
const router = useRouter()
const { locale, t } = useI18n({ useScope: 'global' })
const catalog = ref<HelpCatalog | null>(null)
const loading = ref(true)
const failed = ref(false)
const copied = ref('')
const pageTop = ref<HTMLElement | null>(null)
const pageHeading = ref<HTMLElement | null>(null)
const language = computed<HelpLanguage>(() => locale.value === 'zh-CN' ? 'zh-CN' : 'en-US')
const zh = computed(() => language.value === 'zh-CN')
const copy = computed(() => zh.value ? {
  search: '搜索指南或关键词', navigation: '指南目录',
  all: '概览', guides: '操作指南', models: '模型与参数', parameters: '模型参数', metrics: '评价指标', properties: '分子性质', poses: '姿态指标', references: '参考资料', referenceSection: '参考资料',
  basics: '通用操作', modules: '模块操作说明', steps: '查看操作指南',
  flowTitle: '平台使用路径', flowUse: '功能使用', flowManagement: '数据与任务管理', browse: '按主题浏览',
  guideCount: '篇指南', modelCount: '个模型', referenceCount: '项资料',
  results: '个匹配条目', empty: '没有找到匹配内容', emptyHint: '请更换关键词或清除搜索。', clear: '清除搜索',
  back: '返回目录', related: '继续阅读', load: '正在加载帮助内容…', error: '帮助内容加载失败。', retry: '重试',
  count: '项指标说明', noArticle: '没有找到该条目',
  poseNote: 'Original 评估输入的三维姿态，Docked 评估重新对接姿态；二维输入只有 Docked 结果。',
} : {
  search: 'Search guides or keywords', navigation: 'Guide contents',
  all: 'Overview', guides: 'User guides', models: 'Models & parameters', parameters: 'Model parameters', metrics: 'Evaluation metrics', properties: 'Molecular properties', poses: 'Pose metrics', references: 'References', referenceSection: 'Reference',
  basics: 'Getting started', modules: 'Module guides', steps: 'View user guide',
  flowTitle: 'Platform navigation', flowUse: 'Use platform tools', flowManagement: 'Data & task management', browse: 'Browse by topic',
  guideCount: 'guides', modelCount: 'models', referenceCount: 'references',
  results: 'matching entries', empty: 'No matching entries', emptyHint: 'Try a different keyword or clear the search.', clear: 'Clear search',
  back: 'Back to contents', related: 'Continue reading', load: 'Loading help…', error: 'Help could not be loaded.', retry: 'Try again',
  count: 'documented metrics', noArticle: 'This entry could not be found',
  poseNote: 'Original evaluates the supplied 3D pose; Docked evaluates the redocked pose. 2D inputs have Docked results only.',
})
const groups = ['guides', 'models', 'metrics'] as const
const groupLabel = (group: string) => copy.value[group as keyof typeof copy.value] || group
const entries = computed(() => catalog.value?.entries || [])
const requested = computed(() => entries.value.find(entry => entry.id === route.query.article || entry.keys.includes(String(route.query.article || ''))))
const selected = computed(() => requested.value?.group === 'parameters'
  ? entries.value.find(model => model.group === 'models' && model.model === requested.value?.model)
  : requested.value)
const modelParameters = computed(() => selected.value?.group === 'models'
  ? entries.value.filter(entry => entry.group === 'parameters' && entry.model === selected.value?.model)
  : [])
const group = computed(() => {
  const value = selected.value?.group || String(route.query.group || 'all')
  return ['properties', 'poses'].includes(value) ? 'metrics' : ['inputs', 'screening'].includes(value) ? 'guides' : value
})
const query = computed({
  get: () => String(route.query.q || ''),
  set: (value: string) => router.replace({ path: '/help', query: { q: value || undefined } }),
})
const matches = computed(() => {
  const words = query.value.trim().toLowerCase().split(/\s+/).filter(Boolean)
  return entries.value.filter(entry => {
    if (entry.group === 'parameters') return false
    if (!words.length) return group.value === 'all' || entry.group === group.value
    const content = entry.group === 'models'
      ? [entry, ...entries.value.filter(parameter => parameter.group === 'parameters' && parameter.model === entry.model)]
      : [entry]
    const text = content.flatMap(item => [item.id, item.model, ...item.keys, ...item.aliases, ...Object.values(item.translations).flatMap(value => [value.title, value.summary, value.details, value.guidance, value.range, ...(value.sections || []).flatMap(section => [section.title, ...section.items])])]).join(' ').toLowerCase()
    return words.every(word => text.includes(word))
  }).sort((a, b) => {
    const exact = query.value.trim().toLowerCase()
    const rank = (entry: HelpEntry) => [...entry.keys, entry.id, ...entry.aliases, ...Object.values(entry.translations).map(t => t.title)].some(value => value.toLowerCase() === exact) ? 0 : 1
    return rank(a) - rank(b)
  })
})
const sections = computed(() => metricSections.map(section => ({
  ...section,
  title: zh.value ? section.zh : section.en,
  entries: section.ids.map(id => entries.value.find(entry => entry.id === id)!).filter(Boolean),
})).filter(section => section.entries.length))
const activeSection = computed(() => metricSections.find(section => section.ids.includes(requested.value?.id || ''))?.id || route.query.section)
const modelEntries = computed(() => entries.value.filter(entry => entry.group === 'models'))
const guideSections = computed(() => [
  { id: 'basics', title: copy.value.basics, ids: ['workflow-overview', 'inputs', 'filtering', 'pose-stages', 'interactions', 'clustering', 'exports'] },
  { id: 'modules', title: copy.value.modules, ids: ['protein-preparation', 'molecule-generation', 'lead-optimization', 'tarpass', 'assistant-workflow', 'datasets-workflow', 'tasks-results'] },
].map(section => ({ ...section, entries: section.ids.map(id => entries.value.find(entry => entry.id === id)!).filter(Boolean) })))
const operationGuide = computed(() => selected.value?.group === 'models'
  ? entries.value.find(entry => selected.value?.related?.includes(entry.id) && entry.group === 'guides')
  : undefined)
const related = computed(() => {
  if (!selected.value || selected.value.group === 'models') return []
  return (selected.value.related || ['tarpass', 'filtering', 'clustering']).map(id => entries.value.find(entry => entry.id === id)!).filter(entry => entry && entry.id !== selected.value?.id)
})
const showHome = computed(() => !route.query.article && !query.value.trim() && group.value === 'all')
const showMetrics = computed(() => group.value === 'metrics' && !query.value.trim())
const showGuides = computed(() => group.value === 'guides' && !query.value.trim() && !selected.value)
const metricSection = computed(() => showMetrics.value ? sections.value.find(section => section.id === activeSection.value) : undefined)
const showContents = computed(() => !query.value.trim() && Boolean(metricSection.value || selected.value))
const textFor = (entry: HelpEntry) => entry.translations[language.value]
const linkTo = (id: string) => ({ path: '/help', query: { article: id } })
const sectionLink = (id: string) => ({ path: '/help', query: { group: 'metrics', section: id } })
const groupLink = (value: string) => ({ path: '/help', query: { group: value === 'all' ? undefined : value } })
const guideLink = (id: string) => entries.value.some(entry => entry.id === id) ? linkTo(id) : groupLink('guides')
const flowToolGuides = computed(() => [
  { id: 'protein-preparation', label: t('platform.proteinPreparation'), icon: AlphaHelixIcon },
  { id: 'molecule-generation', label: t('platform.deNovoGeneration'), icon: Atom },
  { id: 'lead-optimization', label: t('platform.leadOptimization'), icon: FlaskConical },
  { id: 'tarpass', label: t('platform.postprocessingNav'), icon: Funnel },
])
const overviewCards = computed(() => [
  { group: 'guides', icon: BookOpen, detail: `${entries.value.filter(entry => entry.group === 'guides').length} ${copy.value.guideCount}` },
  { group: 'models', icon: SlidersHorizontal, detail: `${modelEntries.value.length} ${copy.value.modelCount}` },
  { group: 'metrics', icon: BarChart3, detail: `${sections.value.reduce((total, section) => total + section.entries.length, 0)} ${copy.value.count}` },
  { group: 'references', icon: Library, detail: `${Object.keys(catalog.value?.references || {}).length} ${copy.value.referenceCount}` },
])

function selectGroup(value: string) {
  router.push(groupLink(value))
}
async function load() {
  failed.value = false
  loading.value = true
  try { catalog.value = presentHelpCatalog((await getHelpCatalog()).data) }
  catch { failed.value = true }
  finally { loading.value = false }
}
async function copyLink(id: string) {
  try {
    await copyText(new URL(router.resolve({ path: '/help', query: { article: id, lang: language.value } }).href, window.location.origin).href)
    copied.value = id
  } catch { copied.value = '' }
}
async function scrollToContent() {
  if (loading.value || failed.value) return
  await nextTick()
  const scroller = pageTop.value?.closest('main')
  if (!scroller) return
  if (query.value.trim()) { scroller.scrollTop = 0; return }
  const id = requested.value?.id || (metricSection.value ? `section-${metricSection.value.id}` : '')
  const target = id ? document.getElementById(id) : null
  ;(target || pageHeading.value)?.focus({ preventScroll: true })
  // Scroll only the workbench content; scrollIntoView can also move the enclosing app frame.
  const toolbarHeight = pageTop.value?.querySelector('.help-toolbar')?.getBoundingClientRect().height || 0
  scroller.scrollTop = target
    ? Math.max(0, scroller.scrollTop + target.getBoundingClientRect().top - scroller.getBoundingClientRect().top - toolbarHeight - 16)
    : 0
}
watch([() => route.fullPath, loading], () => {
  copied.value = ''
  scrollToContent()
}, { flush: 'post' })
watch(() => route.query.lang, value => {
  if (value === 'zh-CN' || value === 'en-US') setLanguage(value)
}, { immediate: true })
onMounted(load)
</script>

<template>
  <AppFrame>
    <PageHeader :title="t('platform.usageGuide')"><RouterLink class="text-sm font-medium text-primary hover:underline" to="/examples?tutorial=1">{{ t('platform.workedExamples') }} →</RouterLink></PageHeader>
    <div ref="pageTop" class="help-page min-h-full" :lang="language">
      <header class="help-toolbar">
        <div class="help-toolbar-inner">
          <nav class="help-tabs" :aria-label="copy.navigation">
            <button v-for="item in ['all', ...groups, 'references']" :key="item" type="button" class="help-tab" :aria-current="group === item && !query.trim() ? 'page' : undefined" @click="selectGroup(item)">{{ groupLabel(item) }}</button>
          </nav>
          <div class="help-search-wrap relative">
            <Search class="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
            <input v-model="query" type="search" :placeholder="copy.search" :aria-label="copy.search" class="help-search h-9 w-full rounded-md border border-[color:var(--border-emphasis)] bg-card pl-9 pr-10 text-sm placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" />
            <button v-if="query" type="button" :aria-label="copy.clear" class="absolute right-1 top-1/2 -translate-y-1/2 rounded-sm p-1.5 text-muted-foreground hover:bg-secondary" @click="query = ''"><X class="size-4" /></button>
          </div>
        </div>
      </header>

      <div class="help-layout" :class="{ 'has-contents': showContents }">
        <aside v-if="showContents" class="help-sidebar">
          <p class="help-directory-title">{{ copy.navigation }}</p>
          <nav class="help-nav" :aria-label="copy.navigation">
            <template v-if="group === 'guides'">
              <section v-for="section in guideSections" :key="section.id" class="help-nav-section">
                <p class="help-nav-caption">{{ section.title }}</p>
                <RouterLink v-for="entry in section.entries" :key="entry.id" :to="linkTo(entry.id)" class="help-nav-item" :aria-current="selected?.id === entry.id ? 'page' : undefined">{{ textFor(entry).title }}</RouterLink>
              </section>
            </template>
            <template v-else-if="group === 'models'">
              <RouterLink v-for="entry in modelEntries" :key="entry.id" :to="linkTo(entry.id)" class="help-nav-item" :aria-current="selected?.id === entry.id ? 'page' : undefined">{{ textFor(entry).title }}</RouterLink>
            </template>
            <template v-else-if="showMetrics">
              <RouterLink v-for="section in sections" :key="section.id" :to="sectionLink(section.id)" class="help-nav-item" :aria-current="activeSection === section.id ? 'location' : undefined">{{ section.title }}</RouterLink>
            </template>
          </nav>
        </aside>

        <div class="help-content min-w-0">
          <FeedbackState v-if="loading" kind="loading" :title="copy.load" />
          <FeedbackState v-else-if="failed" kind="error" :title="copy.error"><Button variant="outline" @click="load">{{ copy.retry }}</Button></FeedbackState>

          <template v-else-if="showHome">
            <h1 ref="pageHeading" tabindex="-1" class="sr-only">{{ copy.all }}</h1>
            <section class="help-overview-panel" :aria-label="copy.flowTitle">
              <h2 class="help-title">{{ copy.flowTitle }}</h2>
              <div class="guide-flow">
                <RouterLink :to="guideLink('workflow-overview')" class="guide-flow-node guide-flow-root">
                  <span class="guide-node-icon"><LayoutDashboard class="size-5" aria-hidden="true" /></span>
                  <span>{{ t('platform.dashboard') }}</span>
                </RouterLink>
                <svg class="guide-flow-connector" viewBox="0 0 64 332" preserveAspectRatio="none" aria-hidden="true">
                  <path d="M5 166 H24 M24 102 V274 M24 102 H53 M24 274 H53" />
                  <path class="guide-arrow-tip" d="M53 98 L59 102 L53 106 Z M53 270 L59 274 L53 278 Z" />
                </svg>
                <div class="guide-flow-destinations">
                  <section class="guide-flow-group" :aria-label="copy.flowUse">
                    <h3>{{ copy.flowUse }}</h3>
                    <div class="guide-flow-use">
                      <h4 class="guide-flow-tool-label">{{ t('platform.designTools') }}</h4>
                      <div class="guide-flow-tools">
                        <RouterLink v-for="tool in flowToolGuides" :key="tool.id" :to="guideLink(tool.id)" class="guide-flow-node">
                          <span class="guide-node-icon"><component :is="tool.icon" class="size-5" aria-hidden="true" /></span>
                          <span>{{ tool.label }}</span>
                        </RouterLink>
                      </div>
                      <RouterLink :to="guideLink('assistant-workflow')" class="guide-flow-node guide-flow-assistant">
                        <span class="guide-node-icon"><Bot class="size-5" aria-hidden="true" /></span>
                        <span>{{ t('agent.title') }}</span>
                      </RouterLink>
                    </div>
                  </section>
                  <section class="guide-flow-group" :aria-label="copy.flowManagement">
                    <h3>{{ copy.flowManagement }}</h3>
                    <div class="guide-flow-management">
                      <RouterLink :to="guideLink('datasets-workflow')" class="guide-flow-node">
                        <span class="guide-node-icon"><Database class="size-5" aria-hidden="true" /></span>
                        <span>{{ t('platform.dataCenter') }}</span>
                      </RouterLink>
                      <RouterLink :to="guideLink('tasks-results')" class="guide-flow-node">
                        <span class="guide-node-icon"><ListChecks class="size-5" aria-hidden="true" /></span>
                        <span>{{ t('platform.allTasksResults') }}</span>
                      </RouterLink>
                    </div>
                  </section>
                </div>
              </div>
            </section>
            <section class="help-section">
              <h2 class="help-section-title">{{ copy.browse }}</h2>
              <div class="help-card-grid">
                <RouterLink v-for="card in overviewCards" :key="card.group" :to="groupLink(card.group)" class="help-category-card">
                  <span class="help-category-icon"><component :is="card.icon" class="size-6" aria-hidden="true" /></span>
                  <div class="min-w-0 flex-1"><h3>{{ groupLabel(card.group) }}</h3><p class="mt-1 text-xs text-muted-foreground">{{ card.detail }}</p></div>
                  <ChevronRight class="size-5 shrink-0 text-muted-foreground" aria-hidden="true" />
                </RouterLink>
              </div>
            </section>
          </template>

          <section v-else-if="showGuides" class="help-category-page">
            <h1 ref="pageHeading" tabindex="-1" class="sr-only">{{ copy.guides }}</h1>
            <section v-for="section in guideSections" :key="section.id" class="help-category-section">
              <h2 class="help-section-title">{{ section.title }}</h2>
              <div class="help-card-grid">
                <RouterLink v-for="entry in section.entries" :key="entry.id" :to="linkTo(entry.id)" class="help-index-card">
                  <div class="min-w-0 flex-1">
                    <h3>{{ textFor(entry).title }}</h3>
                    <p v-if="textFor(entry).summary" class="help-card-summary">{{ textFor(entry).summary }}</p>
                  </div>
                  <ChevronRight class="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                </RouterLink>
              </div>
            </section>
          </section>

          <section v-else-if="showMetrics && !metricSection && !selected">
            <h1 ref="pageHeading" tabindex="-1" class="help-title">{{ copy.metrics }}</h1>
            <div class="help-card-grid help-metric-grid mt-4">
              <RouterLink v-for="section in sections" :key="section.id" :to="sectionLink(section.id)" class="help-index-card">
                <span class="help-category-icon"><BarChart3 class="size-5" aria-hidden="true" /></span>
                <div class="min-w-0 flex-1"><h3>{{ section.title }}</h3><p class="mt-1.5 text-xs text-muted-foreground">{{ section.entries.length }} {{ copy.count }}</p></div>
                <ChevronRight class="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
              </RouterLink>
            </div>
            <FeedbackState v-if="!sections.length" :title="copy.empty" />
          </section>

          <section v-else-if="showMetrics && metricSection" class="help-reading-panel">
            <button type="button" class="help-back" @click="selectGroup('metrics')"><ArrowLeft class="size-4" aria-hidden="true" />{{ copy.back }}</button>
            <h1 :id="`section-${metricSection.id}`" ref="pageHeading" tabindex="-1" class="help-title mt-4">{{ metricSection.title }}</h1>
            <p v-if="metricSection.entries.some(entry => entry.group === 'poses')" class="mt-2 text-sm leading-6 text-muted-foreground">{{ copy.poseNote }}</p>
            <HelpEntryCard v-for="entry in metricSection.entries" :key="entry.id" :entry="entry" :language="language" :references="catalog!.references" :copied="copied" @copy="copyLink" />
          </section>

          <section v-else-if="selected && !query.trim()" class="help-reading-panel">
            <div class="flex flex-wrap items-center gap-5">
              <button type="button" class="help-back" @click="selectGroup(group)"><ArrowLeft class="size-4" aria-hidden="true" />{{ copy.back }}</button>
              <RouterLink v-if="operationGuide" :to="linkTo(operationGuide.id)" class="inline-flex items-center gap-2 text-sm font-medium text-primary hover:underline"><BookOpen class="size-4" aria-hidden="true" />{{ copy.steps }}</RouterLink>
            </div>
            <HelpEntryCard :entry="selected" heading="h2" :language="language" :references="catalog!.references" :copied="copied" @copy="copyLink" />
            <section v-if="modelParameters.length" class="help-section"><h2 class="help-section-title">{{ copy.parameters }}</h2><HelpEntryCard v-for="entry in modelParameters" :key="entry.id" :entry="entry" :language="language" :references="catalog!.references" :copied="copied" @copy="copyLink" /></section>
            <section v-if="related.length" class="help-section"><h2 class="help-section-title">{{ copy.related }}</h2>
              <div class="help-related-list"><RouterLink v-for="entry in related" :key="entry.id" :to="linkTo(entry.id)" class="help-related-link">{{ textFor(entry).title }}<ChevronRight class="size-4 shrink-0" aria-hidden="true" /></RouterLink></div>
            </section>
          </section>

          <section v-else-if="group === 'references' && !query.trim()">
            <h1 ref="pageHeading" tabindex="-1" class="help-title">{{ copy.references }}</h1>
            <ol class="mt-4 grid gap-3">
              <li v-for="(reference, id, index) in catalog?.references" :key="id">
                <a :href="reference.url" target="_blank" rel="noopener noreferrer" class="help-index-card">
                  <div class="min-w-0 flex-1"><h3>[{{ index + 1 }}] {{ reference.title }}</h3><p class="mt-2 text-sm leading-6 text-muted-foreground">{{ reference.citation }}</p></div>
                  <ExternalLink class="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                </a>
              </li>
            </ol>
          </section>

          <section v-else>
            <h1 ref="pageHeading" tabindex="-1" class="help-title">{{ query.trim() ? `${matches.length} ${copy.results}` : route.query.article ? copy.noArticle : groupLabel(group) }}</h1>
            <FeedbackState v-if="!matches.length" :title="copy.empty" :description="copy.emptyHint"><Button variant="outline" @click="selectGroup('all')">{{ copy.clear }}</Button></FeedbackState>
            <div v-else class="help-card-grid mt-4">
              <RouterLink v-for="entry in matches" :key="entry.id" :to="linkTo(entry.id)" class="help-index-card">
                <div class="min-w-0 flex-1">
                  <p v-if="query.trim()" class="mb-1 text-xs text-muted-foreground">{{ groupLabel(entry.group) }}</p>
                  <h2>{{ textFor(entry).title }}</h2>
                  <p v-if="textFor(entry).summary" class="help-card-summary">{{ textFor(entry).summary }}</p>
                </div>
                <ChevronRight class="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
              </RouterLink>
            </div>
          </section>
        </div>
      </div>
    </div>
  </AppFrame>
</template>

<style scoped>
.help-page { background: var(--page-bg); }
.help-toolbar { position: sticky; top: 0; z-index: 20; border-bottom: 0.5px solid var(--border-default); background: var(--surface); }
.help-toolbar-inner { display: flex; width: 100%; max-width: 1320px; min-height: 56px; align-items: center; justify-content: space-between; gap: 16px; margin-inline: auto; padding: 8px 24px; }
.help-tabs { display: flex; min-width: 0; flex-wrap: wrap; align-items: center; gap: 4px; }
.help-tab { min-height: 36px; padding: 0 12px; border-radius: 6px; color: var(--text-secondary); font-size: 14px; white-space: nowrap; }
.help-tab:hover { background: var(--surface-secondary); color: var(--action-primary); }
.help-tab[aria-current="page"] { background: var(--selection-bg); color: var(--action-primary); font-weight: 600; }
.help-search-wrap { width: 340px; min-width: 240px; flex: 0 1 340px; }
.help-search::-webkit-search-cancel-button { display: none; }
.help-layout { display: grid; grid-template-columns: minmax(0, 1fr); gap: 20px; width: 100%; max-width: 1320px; align-items: start; margin-inline: auto; padding: 24px 24px 40px; }
.help-layout.has-contents { grid-template-columns: 220px minmax(0, 1fr); }
.help-page[lang="en-US"] .help-layout.has-contents { grid-template-columns: 248px minmax(0, 1fr); }
.help-content { width: 100%; min-width: 0; }
.help-title { font-size: 20px; line-height: 28px; font-weight: 600; color: var(--text-primary); }
.help-section { margin-top: 24px; }
.help-section-title { margin-bottom: 12px; font-size: 16px; line-height: 24px; font-weight: 600; color: var(--text-primary); }
.help-overview-panel, .help-reading-panel, .help-sidebar { border: 0.5px solid var(--border-default); border-radius: 8px; background: var(--surface); }
.help-overview-panel { padding: 24px; }
.guide-flow { display: grid; grid-template-columns: 172px 64px minmax(0, 1fr); max-width: 1160px; align-items: center; margin-inline: auto; padding: 20px 0 4px; }
.guide-flow-node { display: flex; min-width: 0; height: 56px; align-items: center; gap: 10px; padding: 10px 12px; border: 0.5px solid var(--border-emphasis); border-radius: 6px; background: var(--surface); color: var(--action-primary); font-size: 14px; line-height: 20px; font-weight: 600; transition: border-color 250ms ease-out, background-color 250ms ease-out; }
.guide-flow-node:hover { border-color: var(--action-primary); background: var(--selection-bg); }
.guide-flow-node > span:last-child { min-width: 0; overflow-wrap: anywhere; }
.guide-node-icon { display: inline-flex; width: 34px; height: 34px; flex-shrink: 0; align-items: center; justify-content: center; border-radius: 6px; background: var(--action-secondary-bg); color: var(--action-secondary-text); }
.guide-flow-root { height: 76px; justify-content: center; border-radius: 8px; background: var(--action-secondary-bg); font-size: 16px; }
.guide-flow-root .guide-node-icon { background: var(--surface); color: var(--action-primary); }
.guide-flow-destinations { display: grid; min-width: 0; grid-template-rows: 204px 116px; gap: 12px; }
.guide-flow-group { display: flex; min-width: 0; flex-direction: column; justify-content: center; gap: 8px; padding: 12px 14px; border: 0.5px solid var(--border-default); border-radius: 8px; background: var(--surface-secondary); }
.guide-flow-group h3 { font-size: 16px; font-weight: 600; line-height: 24px; color: var(--text-primary); }
.guide-flow-use { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 1fr); grid-template-rows: 18px 120px; gap: 6px 12px; }
.guide-flow-tool-label { grid-column: 1; grid-row: 1; font-size: 12px; font-weight: 500; line-height: 18px; color: var(--text-secondary); }
.guide-flow-tools { display: grid; grid-column: 1; grid-row: 2; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.guide-flow-assistant { grid-column: 2; grid-row: 2; align-self: center; }
.guide-flow-management { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.guide-flow-connector { display: block; width: 100%; height: 332px; color: var(--action-secondary); }
.guide-flow-connector path { fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; }
.guide-flow-connector .guide-arrow-tip { fill: currentColor; stroke: none; }
.help-card-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.help-metric-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.help-metric-grid .help-index-card { align-items: center; }
.help-category-card, .help-index-card { display: flex; min-width: 0; align-items: flex-start; gap: 14px; padding: 18px; border: 0.5px solid var(--border-default); border-radius: 8px; background: var(--surface); color: var(--text-primary); transition: border-color 250ms ease-out, background-color 250ms ease-out; }
.help-category-card { min-height: 88px; align-items: center; }
.help-category-card:hover, .help-index-card:hover { border-color: var(--action-secondary); background: var(--surface-secondary); }
.help-category-card h3, .help-index-card :is(h2, h3) { font-size: 16px; line-height: 24px; font-weight: 600; }
.help-category-card:hover h3, .help-index-card:hover :is(h2, h3) { color: var(--action-primary); }
.help-category-icon { display: inline-flex; width: 40px; height: 40px; flex-shrink: 0; align-items: center; justify-content: center; border-radius: 6px; background: var(--action-secondary-bg); color: var(--action-secondary-text); }
.help-index-card { min-height: 92px; }
.help-card-summary { display: -webkit-box; overflow: hidden; -webkit-line-clamp: 3; -webkit-box-orient: vertical; margin-top: 6px; font-size: 14px; line-height: 1.6; color: var(--text-secondary); }
.help-category-section + .help-category-section { margin-top: 24px; }
.help-sidebar { position: sticky; top: 72px; min-width: 0; max-height: calc(100dvh - 152px); overflow: auto; padding: 12px 8px; }
.help-directory-title { padding: 0 8px 8px; font-size: 14px; font-weight: 600; color: var(--text-primary); }
.help-nav { display: flex; flex-direction: column; gap: 3px; }
.help-nav-section + .help-nav-section { margin-top: 10px; }
.help-nav-caption { padding: 8px 8px 5px; color: var(--text-secondary); font-size: 12px; font-weight: 600; }
.help-nav-item { display: block; padding: 8px; border-radius: 4px; font-size: 14px; line-height: 20px; color: var(--text-secondary); }
.help-nav-item:hover { background: var(--surface-secondary); color: var(--action-primary); }
.help-nav-item[aria-current] { background: var(--selection-bg); color: var(--action-primary); font-weight: 600; }
.help-reading-panel { max-width: 960px; margin-inline: auto; padding: 24px 28px 32px; }
.help-back { display: inline-flex; align-items: center; gap: 6px; color: var(--text-secondary); font-size: 12px; }
.help-back:hover { color: var(--action-primary); }
.help-related-list { display: flex; flex-direction: column; border-top: 0.5px solid var(--border-default); }
.help-related-link { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 4px; border-bottom: 0.5px solid var(--border-default); color: var(--action-primary); font-size: 14px; }
.help-related-link:hover { background: var(--surface-secondary); }
.help-page [tabindex="-1"]:focus { outline: none; }
.help-page :is(button, a):focus-visible { outline: 2px solid var(--action-primary); outline-offset: 2px; }
@media (max-width: 1280px) {
  .help-toolbar-inner { gap: 12px; }
  .help-tab { padding-inline: 9px; }
  .help-search-wrap { min-width: 220px; }
  .guide-flow { grid-template-columns: 148px 56px minmax(0, 1fr); }
  .guide-flow-node { gap: 8px; padding: 8px; }
}
</style>

<route lang="yaml">
meta:
  layout: blank
</route>
