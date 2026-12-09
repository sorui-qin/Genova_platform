<template><div ref="container" class="h-60 min-w-0 w-full" role="img" :aria-label="title" /></template>
<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { init, use, type EChartsType } from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, LegendComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import type { MonitorPoint } from './api'
use([LineChart, GridComponent, TooltipComponent, LegendComponent, CanvasRenderer])
const props = defineProps<{title: string; points: MonitorPoint[]; fields: {key: string; label: string; scale?: number}[]; unit?: string}>()
const container = ref<HTMLDivElement>(); let chart: EChartsType | undefined; let resize: ResizeObserver | undefined
function render() {
  const palette = ['#1f4b99', '#6697cc', '#5f6b7c']
  const colors = props.fields.map((field, index) => ['api_5xx', 'api_error_percent'].includes(field.key) ? '#b42318' : palette[index % palette.length])
  chart?.setOption({ animation: false, color: colors,
    tooltip: {trigger: 'axis', confine: true}, legend: {bottom: 0}, grid: {left: 48,right: 18,top: 16,bottom: 55},
    xAxis: {type: 'time', axisLabel: {hideOverlap: true}}, yAxis: {type: 'value', name: props.unit || '', min: 0},
    series: props.fields.map(field => ({name: field.label, type: 'line', showSymbol: false, connectNulls: false,
      data: props.points.map(point => [point.ts*1000, point.metrics[field.key] == null ? null : Number(point.metrics[field.key])/(field.scale || 1)])})),
  }, true)
}
onMounted(() => { if (container.value) { chart=init(container.value); render(); resize=new ResizeObserver(() => chart?.resize()); resize.observe(container.value) } })
watch(() => [props.points, props.fields], render)
onUnmounted(() => { resize?.disconnect(); chart?.dispose() })
</script>
