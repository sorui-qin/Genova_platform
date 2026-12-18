<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { Button } from '@/components/ui/button'
defineProps<{ count: number; limit: number; affinity?: boolean }>()
defineEmits<{ choose: [number] }>()
const { locale } = useI18n()
const L = (zh: string, en: string) => locale.value.startsWith('zh') ? zh : en
</script>

<template>
  <div class="flex flex-wrap gap-2" role="group" :aria-label="L('快速设置分子数量', 'Molecule count presets')">
    <Button v-for="n in [10, 100, 1000]" :key="n" type="button" size="sm"
      :disabled="n > limit" :aria-pressed="count === n" :variant="count === n ? 'default' : 'outline'"
      @click="$emit('choose', n)">{{ n }}</Button>
  </div>
  <p v-if="!Number.isInteger(count) || count < 1 || count > limit" role="alert" class="text-xs text-rose-700">
    {{ L('请输入 1 到 ' + limit + ' 之间的整数。', 'Enter a whole number from 1 to ' + limit + '.') }}
  </p>
  <p class="text-xs text-muted-foreground">{{ L('实际返回的有效分子可能少于目标数量。', 'The number of valid molecules returned may be lower than requested.') }}</p>
  <p v-if="affinity" class="text-xs text-amber-800">{{ L('亲和力目标会增加对接计算，耗时还取决于粒子数和迭代步数。', 'Affinity scoring adds docking time, which also depends on particle count and optimization steps.') }}</p>
</template>
