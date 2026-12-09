<script setup lang="ts">
import { useId } from 'vue'
import { useI18n } from 'vue-i18n'
import { setLanguage } from '@/i18n'

const { locale, t } = useI18n({ useScope: 'global' })
const groupName = useId()
</script>

<template>
  <div
    role="radiogroup"
    :aria-label="t('common.language')"
    class="language-switch"
  >
    <label class="relative cursor-pointer" lang="zh-CN">
      <input
        type="radio"
        :name="groupName"
        value="zh-CN"
        :checked="locale === 'zh-CN'"
        class="peer sr-only"
        @change="setLanguage('zh-CN')"
      >
      <span class="language-label">中</span>
    </label>
    <label class="relative cursor-pointer" lang="en-US">
      <input
        type="radio"
        :name="groupName"
        value="en-US"
        :checked="locale === 'en-US'"
        class="peer sr-only"
        @change="setLanguage('en-US')"
      >
      <span class="language-label">EN</span>
    </label>
  </div>
</template>

<style scoped>
.language-switch {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  height: 36px;
  width: 80px;
  flex-shrink: 0;
  padding: 2px;
  border: 0.5px solid var(--border-emphasis);
  border-radius: 6px;
  background: var(--surface-secondary);
  font-size: 14px;
  font-weight: 600;
}
.language-label {
  display: flex;
  height: 100%;
  align-items: center;
  justify-content: center;
  border-radius: 4px;
  color: var(--text-secondary);
}
input:checked + .language-label { color: var(--action-primary); background: var(--selection-bg); }
input:focus-visible + .language-label { outline: 2px solid var(--action-primary); }
</style>
