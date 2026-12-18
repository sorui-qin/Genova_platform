<template>
        <form class="space-y-4 rounded-lg border border-amber-200 bg-amber-50/70 p-4 sm:p-5" @submit.prevent="$emit('submit')">
          <div v-if="!staged" class="flex items-start gap-3"><MessageSquareText class="mt-0.5 h-5 w-5 shrink-0 text-amber-700" aria-hidden="true" /><div><h3 class="font-semibold text-slate-800">{{ t('agent.session.completeInformation') }}</h3><p class="mt-1 text-sm text-amber-900">{{ t('agent.session.completeInformationHint') }}</p></div></div>
          <fieldset class="space-y-4" :disabled="busy || turnRunning || pendingRequest || locked">
            <div v-for="(requirement, index) in requirements" :key="requirement" class="space-y-2">
              <label :for="`${prefix}-${index}`" class="block break-words text-sm font-medium text-slate-700">{{ kind(requirement) === 'engine' ? t('agent.session.model') : kind(requirement) === 'count' ? t('agent.session.generationCount') : kind(requirement) === 'confirmation' ? t('agent.ui.' + (clarificationField(requirement)?.id || requirement)) : requirement }}</label>
              <template v-if="kind(requirement) === 'engine' || kind(requirement) === 'confirmation'">
                <select :id="`${prefix}-${index}`" v-model="answers[requirement]" class="w-full rounded-lg border bg-white p-2.5"><option :value="undefined">{{ t('agent.ui.choose') }}</option><template v-if="kind(requirement) === 'engine'"><option v-for="(capability, key) in generators" :key="key" :value="key" :disabled="!engineEnabled(capability)">{{ [key, engineHint(capability, locale)].filter(Boolean).join(' / ') }}</option></template><template v-else><option v-for="(choice, i) in confirmationChoices(requirement)" :key="choice" :value="i === 0">{{ t(choice) }}</option></template></select>
                <p v-if="clarificationField(requirement)?.id === 'preparation_defaults'" class="text-xs text-slate-500">{{ t('agent.ui.defaultsScope') }}</p>
              </template>
              <template v-else-if="kind(requirement) === 'delete'">
                <p v-if="confirmedDeleteEdit" class="break-all text-xs text-emerald-800">{{ t('agent.session.confirmedEdit', { mode: confirmedDeleteEdit.mode }) }} / {{ confirmedDeleteEdit.id }}</p>
                <p v-else class="text-xs text-amber-800">{{ t('agent.session.editRequired') }}</p>
                <label v-if="confirmedDeleteEdit" class="block"><input v-model="answers[requirement]" type="checkbox" :true-value="confirmedDeleteEdit.id" false-value="" /> {{ locale.startsWith('zh') ? '使用此片段' : 'Use this fragment' }}</label>
                <Button :id="`${prefix}-${index}`" type="button" variant="outline" :disabled="!contextReady" @click="$emit('openDelete')">{{ t('agent.session.deleteVisualEdit') }} <ArrowUpRight class="ml-1 h-4 w-4" aria-hidden="true" /></Button>
              </template>

              <template v-else-if="kind(requirement) === 'count'"><input :id="`${prefix}-${index}`" v-model="answers[requirement]" type="number" :min="range(requirement).min" :max="range(requirement).max" :aria-invalid="invalid(requirement)" step="1" :aria-describedby="`${prefix}-hint-${index}`" class="w-full rounded-lg border border-amber-200 bg-white p-2.5 sm:max-w-48" :placeholder="t('agent.session.countPlaceholder')" /><p :id="`${prefix}-hint-${index}`" aria-live="polite" class="text-xs" :class="invalid(requirement) ? 'text-rose-700' : 'text-slate-500'">{{ countHint(range(requirement), locale) }}</p></template>
              <textarea v-else :id="`${prefix}-${index}`" :value="String(answers[requirement] ?? '')" @input="answers[requirement] = ($event.target as HTMLTextAreaElement).value" maxlength="1000" class="min-h-20 w-full rounded-lg border border-amber-200 bg-white p-2.5" :placeholder="t('agent.session.answerPlaceholder')" />
            </div>
            <p v-if="hint" role="status" class="text-sm text-amber-900">{{ hint }}</p>
            <Button type="submit" :disabled="!cardReady(mode)">{{ mode === 'review' ? (locale.startsWith('zh') ? '复核并保存' : 'Review and save') : mode === 'save' ? (locale.startsWith('zh') ? '保存选择' : 'Save choices') : t('agent.session.submitInformation') }}</Button>
          </fieldset>
        </form>
</template>
<script setup lang="ts">
import type { ClarificationAnswer } from '@/api/genovaBackend'
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { MessageSquareText, ArrowUpRight } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { cardReady, type CardMode, answerRange, countHint, engineEnabled, engineHint, validCount, requirementKind, type ClarificationField } from './sessionPresentation'
const props = defineProps<{staged?:boolean;requirements:string[]; fields?:ClarificationField[]; generators:Record<string,any>; busy:boolean;turnRunning:boolean;pendingRequest:boolean;mode:CardMode;contextReady:boolean;confirmedDeleteEdit?:{id:string;mode:string}}>()
const answers = defineModel<Record<string, ClarificationAnswer>>('answers',{required:true})
defineEmits<{submit:[];openDelete:[]}>()
const { t, locale } = useI18n()
const locked = computed(() => ['stale', 'blocked', 'busy'].includes(props.mode))
const hint = computed(() => {
  const zh = locale.value.startsWith('zh')
  if (props.pendingRequest) return zh ? '正在确认提交结果，请勿重复提交。' : 'Checking the submission. Do not submit again.'
  if (props.mode === 'busy') return zh ? '当前任务正在处理，请稍候。' : 'Wait for the current operation to finish.'
  if (props.mode === 'blocked') return zh ? '当前任务只读。' : 'This task is read-only.'
  if (props.mode === 'stale') return zh ? '卡片已过期，请刷新会话。' : 'This card has expired. Refresh the session.'
  if (props.mode === 'missing') return zh ? '请填写或修改至少一项，并检查输入。' : 'Complete or change at least one field and check your entries.'
  if (props.mode === 'review') return zh ? '将复核研究目的和当前选择。通过后只保存选择，不会批准或启动任务。' : 'The research goal and choices will be reviewed before saving. This does not approve or start a task.'
  return ''
})
const prefix = props.staged ? 'staged' : 'requirement'
const range = (key: string) => answerRange(key, props.fields ?? [], answers.value, props.generators)
const invalid = (key: string) => answers.value[key] != null && !validCount(answers.value[key], range(key))
const kind = (requirement:string) => requirementKind(requirement, props.fields)
const clarificationField = (requirement:string) => props.fields?.find(field=>field.requirement===requirement)
const confirmationChoices = (requirement:string) => clarificationField(requirement)?.id === 'preparation_defaults' ? ['agent.ui.defaultsYes','agent.ui.defaultsNo'] : ['agent.ui.yes','agent.ui.no']
</script>
