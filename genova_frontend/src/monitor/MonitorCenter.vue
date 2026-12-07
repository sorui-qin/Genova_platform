<template>
  <div class="shrink-0 border-b border-slate-200 bg-white px-4 py-3">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap gap-1" role="tablist">
        <button v-for="item in tabs" :key="item.key" role="tab" :aria-selected="tab===item.key" type="button" class="px-3 py-2 text-sm border-b-2" :class="tab===item.key ? 'border-sky-700 text-sky-800 font-semibold' : 'border-transparent text-slate-500 hover:text-slate-900'" @click="emit('update:tab', item.key)">{{ item.label }}</button>
      </div>
      <div class="flex items-center gap-2 text-xs text-slate-500"><span>{{ available ? `${tr('更新时间','Updated')} ${formatTime(snapshot?.ts)}` : loading ? tr('加载中','Loading') : tr('监控尚不可用','Monitoring unavailable') }}</span><Button v-if="tab !== 'tasks'" size="sm" variant="outline" :disabled="loading" @click="refresh">{{ tr('刷新','Refresh') }}</Button></div>
    </div>
  </div>
  <div v-if="warnings.length" class="shrink-0 border-b border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-700" role="status">
    {{ warnings.join(' · ') }}
    <span class="ml-1">{{ tr('部分业务数据可能缺失或过期，宿主机监控继续运行。', 'Some business data may be stale or missing. Host monitoring continues.') }}</span>
  </div>
  <div v-if="tab!=='tasks'" class="min-h-0 flex-1 overflow-auto bg-slate-50 p-4 space-y-4">
    <div v-if="!overview?.enabled && !loading" class="border border-slate-200 bg-white p-5"><h2 class="font-semibold">{{tr('监控服务尚未启用','Monitoring not enabled')}}</h2><p class="mt-2 text-sm text-slate-600">{{tr('安装宿主机监控服务后即可在这里查看实时状态。原有任务管理不受影响。','Enable the host monitoring service to view live data. Existing task management remains available.')}}</p></div>
    <div v-else-if="!available" class="border border-amber-200 bg-amber-50 p-4 text-sm">{{tr('采集服务暂不可用或数据已过期。下方数据不代表当前实时状态。','The collector is unavailable or data is stale. Values below are not necessarily current.')}}</div>
    <div v-if="error" class="border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{{error}}</div>
    <template v-if="snapshot">
      <div v-if="tab==='overview'" class="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <div v-for="card in cards" :key="card.label" class="border border-slate-200 bg-white p-4"><div class="text-xs text-slate-500">{{card.label}}</div><div class="mt-2 text-2xl tabular-nums font-semibold text-slate-900">{{card.value}}</div><div class="mt-1 text-xs text-slate-500">{{card.note}}</div></div>
      </div>
      <div v-if="['overview','traffic','system'].includes(tab)" class="flex items-center justify-between gap-2"><h2 class="font-semibold text-slate-800">{{tr('历史趋势','History')}}</h2><select v-model.number="hours" class="border border-slate-200 bg-white px-3 py-2 text-sm" @change="refreshHistory"><option :value="1">{{tr('最近1小时','Last hour')}}</option><option :value="24">{{tr('最近24小时','Last 24 hours')}}</option><option :value="168">{{tr('最近7天','Last 7 days')}}</option><option :value="336">{{tr('最近14天','Last 14 days')}}</option></select></div>
      <div v-if="['overview','system'].includes(tab)" class="grid gap-3 lg:grid-cols-2">
        <section class="bg-white border p-4"><h3 class="text-sm font-semibold">{{tr('CPU 与内存','CPU & memory')}}</h3><TrendChart :title="tr('CPU 与内存','CPU & memory')" :points="points" :fields="[{key:'cpu_percent',label:'CPU'},{key:'memory_percent',label:tr('内存','Memory')}]" unit="%" /></section>
        <section class="bg-white border p-4"><h3 class="text-sm font-semibold">{{tr('磁盘空间','Disk space')}}</h3><TrendChart :title="tr('磁盘空间','Disk space')" :points="points" :fields="[{key:'disk_data_percent',label:tr('共享数据所在磁盘','Data disk')},{key:'disk_docker_percent',label:'Docker'},{key:'disk_monitor_percent',label:tr('监控存储所在磁盘','Monitor disk')}]" unit="%" /></section>
        <section v-if="tab==='system'" class="bg-white border p-4"><h3 class="text-sm font-semibold">{{tr('数据与日志体积','Data and logs')}}</h3><TrendChart :title="tr('数据与日志体积','Data and logs')" :points="points" :fields="[{key:'data_bytes',label:tr('共享数据','Shared data'),scale:1073741824},{key:'logs_bytes',label:tr('容器日志','Container logs'),scale:1073741824}]" unit="GiB" /><p class="text-xs text-slate-500">{{tr('共享数据统计时间','Shared data measured')}}: {{formatTime(snapshot.data_timestamp)}}</p></section>
        <section v-for="gpu in snapshot.gpus" :key="gpu" class="bg-white border p-4"><h3 class="text-sm font-semibold">GPU {{gpu}} · {{fmt(snapshot.metrics[`gpu_${gpu}_percent`])}}% · {{formatBytes(snapshot.metrics[`gpu_${gpu}_memory_used`])}} / {{formatBytes(snapshot.metrics[`gpu_${gpu}_memory_total`])}}</h3><TrendChart :title="`GPU ${gpu}`" :points="points" :fields="[{key:`gpu_${gpu}_percent`,label:tr('使用率','Utilization')},{key:`gpu_${gpu}_temperature`,label:tr('温度 (°C)','Temperature (°C)')}]" /></section>
        <section v-if="tab==='system'" class="bg-white border p-4"><div class="flex justify-between items-center"><h3 class="text-sm font-semibold">{{tr('容器资源趋势','Container resources')}}</h3><select v-model="selectedService" class="border px-2 py-1 text-xs"><option v-for="service in snapshot.services" :key="service.name" :value="service.name">{{service.name}}</option></select></div><TrendChart :title="tr('容器资源趋势','Container resources')" :points="points" :fields="[{key:`${selectedService}_cpu`,label:'CPU'},{key:`${selectedService}_memory_percent`,label:tr('内存','Memory')}]" unit="%" /></section>
        <section v-for="gpu in tab==='system'?snapshot.gpus:[]" :key="`memory-${gpu}`" class="bg-white border p-4"><h3 class="text-sm font-semibold">GPU {{gpu}} · {{tr('显存','GPU memory')}}</h3><TrendChart :title="`GPU ${gpu} memory`" :points="points" :fields="[{key:`gpu_${gpu}_memory_used`,label:tr('已使用','Used'),scale:1073741824},{key:`gpu_${gpu}_memory_total`,label:tr('总量','Total'),scale:1073741824}]" unit="GiB" /></section>
        <div v-if="tab==='system' && !snapshot.gpus.length" class="border bg-white p-4 text-sm text-slate-500">{{tr('GPU 统计暂不可用或没有 GPU','GPU metrics unavailable or no GPU present')}}</div>
      </div>
      <div v-if="['overview','traffic'].includes(tab)" class="grid gap-3 lg:grid-cols-2">
        <section class="bg-white border p-4"><h3 class="text-sm font-semibold">{{tr('访问和请求','Page views and requests')}}</h3><TrendChart :title="tr('访问和请求','Page views and requests')" :points="points" :fields="[{key:'pv',label:'PV'},{key:'api_requests',label:tr('请求','Requests')},{key:'api_5xx',label:'5xx'}]" /></section>
        <section class="bg-white border p-4"><h3 class="text-sm font-semibold">{{tr('API P95 响应时间','API P95 response time')}}</h3><TrendChart :title="tr('API P95 响应时间','API P95 response time')" :points="points" :fields="[{key:'api_p95',label:'P95'}]" unit="ms" /></section>
        <section v-if="tab==='traffic'" class="bg-white border p-4"><h3 class="text-sm font-semibold">{{tr('访客与活跃情况','Visitors and activity')}}</h3><TrendChart :title="tr('访客与活跃情况','Visitors and activity')" :points="points" :fields="[{key:'uv_today',label:tr('当日累计 UV','Daily UV')},{key:'active',label:tr('活跃账号','Active accounts')},{key:'active_visitors',label:tr('活跃浏览器','Active browsers')}]" /></section>
        <section v-if="tab==='traffic'" class="bg-white border p-4"><h3 class="text-sm font-semibold">{{tr('API 服务端错误率','API server error rate')}}</h3><TrendChart :title="tr('API 服务端错误率','API server error rate')" :points="points" :fields="[{key:'api_error_percent',label:'5xx %'}]" unit="%" /></section>
      </div>
      <div v-if="tab==='traffic'" class="grid gap-3 lg:grid-cols-2">
        <section class="bg-white border p-4"><h3 class="font-semibold text-sm mb-3">{{tr('热门页面','Top pages')}}</h3><div v-for="[path,count] in pageRanks" :key="path" class="flex gap-3 items-center py-2 border-b text-sm"><span class="grow truncate">{{path}}</span><span class="w-24 bg-slate-100 h-2"><span class="block h-2 bg-sky-600" :style="{width:`${count/(pageRanks[0]?.[1]||1)*100}%`}" /></span><span class="w-16 text-right tabular-nums">{{count}}</span></div><p v-if="!pageRanks.length" class="text-sm text-slate-500">{{tr('暂无数据','No data')}}</p></section>
        <section class="bg-white border p-4 overflow-auto"><h3 class="font-semibold text-sm mb-3">{{tr('接口性能','API performance')}}</h3><table class="w-full text-xs"><thead><tr class="text-left text-slate-500"><th>{{tr('接口','Endpoint')}}</th><th>{{tr('请求','Requests')}}</th><th>5xx</th><th>P95 (ms)</th></tr></thead><tbody><tr v-for="[path,row] in routeRanks" :key="path" class="border-b"><td class="py-2 break-all">{{path}}</td><td>{{row[0]}}</td><td>{{row[2]}}</td><td>{{p95(row.slice(3))}}</td></tr></tbody></table></section>
      </div>
      <section v-if="['overview','system'].includes(tab)" class="bg-white border p-4 overflow-auto">
        <h3 class="font-semibold text-sm mb-3">{{tr('服务状态','Services')}}</h3>
        <details v-if="snapshot.host_gpu" class="mb-3 text-xs">
          <summary class="cursor-pointer" :class="snapshot.host_gpu.ok?'text-emerald-700':'text-red-700'">
            {{tr('宿主机 GPU','Host GPU')}}: {{snapshot.host_gpu.ok?tr('可访问','Accessible'):tr('检查失败','Check failed')}} · {{formatTime(snapshot.host_gpu.checked_at)}}
          </summary>
          <p v-if="snapshot.host_gpu.error" class="mt-1 whitespace-pre-wrap break-all text-red-700">{{snapshot.host_gpu.error}}</p>
        </details>
        <table class="min-w-full text-sm">
          <thead class="text-left text-xs text-slate-500">
            <tr><th class="py-2">{{tr('服务','Service')}}</th><th>{{tr('状态','Status')}}</th><th :title="tr('100% 表示占满一个逻辑核心','100% = one logical CPU')">{{tr('CPU（近1分钟平均）','CPU (1-min avg)')}}</th><th>{{tr('内存','Memory')}}</th><th>{{tr('心跳','Heartbeat')}}</th><th>{{tr('GPU / CUDA','GPU / CUDA')}}</th><th>{{tr('操作','Action')}}</th></tr>
          </thead>
          <tbody>
            <tr v-for="service in snapshot.services" :key="service.name" class="border-t">
              <td class="py-2 font-mono text-xs">{{service.name}}</td>
              <td><span :class="service.state==='running' && service.health!=='unhealthy' ? 'text-emerald-700':'text-amber-700'">{{serviceLabel(service)}}</span></td>
              <td>{{service.cpu_percent==null?'—':`${fmt(service.cpu_percent)}%`}}</td>
              <td>{{service.memory || '—'}}</td>
              <td>{{formatTime(service.heartbeat)}}</td>
              <td class="py-2 pr-3 min-w-44 max-w-xs">
                <details v-if="service.gpu_check" class="text-xs">
                  <summary class="cursor-pointer" :class="gpuCheckClass(service)">{{gpuCheckLabel(service)}}</summary>
                  <div class="text-slate-500 mt-1">{{formatTime(service.gpu_check.visibility?.checked_at)}}</div>
                  <div class="mt-2 space-y-2">
                    <div>
                      <div>{{tr('GPU 可见性','GPU visibility')}}: {{probeLabel(service.gpu_check.visibility)}}</div>
                      <div class="text-slate-500">{{formatTime(service.gpu_check.visibility?.checked_at)}}</div>
                      <p v-if="service.gpu_check.visibility?.error" class="whitespace-pre-wrap break-all text-red-700">{{service.gpu_check.visibility.error}}</p>
                    </div>
                    <div>
                      <div>{{service.gpu_check.kind==='driver'?tr('CUDA 设备读写验证','CUDA device read/write test'):tr('CUDA 张量运算验证','CUDA tensor test')}}: {{probeLabel(service.gpu_check.cuda)}}</div>
                      <div class="text-slate-500">{{formatTime(service.gpu_check.cuda?.checked_at)}}</div>
                      <p v-if="service.gpu_check.cuda?.error" class="whitespace-pre-wrap break-all text-red-700">{{service.gpu_check.cuda.error}}</p>
                      <p v-if="service.gpu_check.pending" class="text-slate-500">{{tr('等待空闲时验证','Awaiting idle verification')}}</p>
                    </div>
                  </div>
                </details>
                <span v-else class="text-xs text-slate-400">—</span>
              </td>
              <td><div class="flex flex-wrap gap-2">
                <Button v-if="service.can_start || service.can_restart" size="sm" variant="outline" :disabled="!available || service.restart_pending || operating || serviceOperationActive(service.name)" @click="askOperation(service.can_start?'start_service':'restart_service',service.name)">{{service.can_start?tr('启动','Start'):tr('安全重启','Safe restart')}}</Button>
                <span v-else class="text-xs text-slate-400">{{service.restart_pending?tr('维护中','Maintenance'): '—'}}</span>
                <Button v-if="service.can_check_cuda" size="sm" variant="outline" :disabled="!available || operating || serviceOperationActive(service.name)" @click="askOperation('check_cuda_service',service.name)">{{tr('验证 CUDA','Verify CUDA')}}</Button>
              </div>
                <p v-if="submittingTarget===service.name" role="status" class="mt-1 text-xs text-amber-700">{{tr('正在提交操作…','Submitting operation…')}}</p>
                <details v-if="serviceOperations[service.name]" :key="serviceOperations[service.name].id" :open="focusedOperationId===serviceOperations[service.name].id" class="mt-2 max-w-sm text-xs">
                  <summary class="cursor-pointer" :class="operationClass(serviceOperations[service.name].state)">
                    {{actionLabel(serviceOperations[service.name].action)}} · {{operationState(serviceOperations[service.name].state, serviceOperations[service.name].action)}}
                  </summary>
                  <div class="mt-1 text-slate-500">{{formatTime(serviceOperations[service.name].updated)}}</div>
                  <pre class="mt-1 max-h-40 overflow-auto whitespace-pre-wrap break-all rounded bg-slate-50 p-2 text-xs text-slate-700">{{serviceOperations[service.name].message || tr('等待执行…','Waiting to execute…')}}</pre>
                </details>
              </td>
            </tr>
          </tbody>
        </table>
      </section>
      <section v-if="['overview','system'].includes(tab)" class="bg-white border p-4"><h3 class="font-semibold text-sm mb-3">{{tr('任务队列','Task queues')}}</h3><p v-if="!snapshot.business?.queues" class="text-sm text-slate-500">{{tr('队列数据暂不可用','Queue data unavailable')}}</p><div v-else class="grid gap-2 sm:grid-cols-2 lg:grid-cols-4"><div v-for="(queue,name) in snapshot.business.queues" :key="name" class="border p-3"><div class="text-xs font-medium">{{name}}</div><div class="mt-1 text-sm">{{tr('排队','Queued')}}: {{queue.queued}} · {{tr('处理中','Processing')}}: {{queue.processing}}</div></div></div><p class="mt-3 text-xs text-slate-500">PostgreSQL: {{snapshot.business?.db_ok===true?'OK':snapshot.business?.db_ok===false?tr('异常','Error'):'—'}} · Redis: {{snapshot.business?.redis_ok===true?'OK':snapshot.business?.redis_ok===false?tr('异常','Error'):'—'}}</p></section>
    </template>
    <section v-if="tab==='alerts' || tab==='overview'" class="bg-white border p-4"><h3 class="font-semibold text-sm mb-3">{{tr('告警事件','Alerts')}}</h3><p v-if="!alerts.length" class="text-sm text-slate-500">{{available?tr('暂无告警','No alerts'):tr('告警数据不可用','Alerts unavailable')}}</p><div v-for="alert in (tab==='overview'?alerts.slice(0,5):alerts)" :key="alert.id" class="flex flex-wrap items-center gap-3 border-t py-3 text-sm"><span class="text-xs font-medium px-2 py-1" :class="alert.recovered?'bg-slate-100 text-slate-500':alert.severity==='critical'?'text-red-700 bg-red-50':'text-amber-700 bg-amber-50'">{{alert.recovered?tr('已恢复','Recovered'):alert.severity==='critical'?tr('严重','Critical'):tr('预警','Warning')}}</span><div class="grow"><div>{{alertMessage(alert)}}</div><div class="text-xs text-slate-500">{{formatTime(alert.opened)}} {{alert.recovered?` → ${formatTime(alert.recovered)}`:''}}</div></div><Button v-if="!alert.acknowledged" :disabled="!available" variant="outline" size="sm" @click="acknowledge(alert.id)">{{tr('确认','Acknowledge')}}</Button><span v-else class="text-xs text-slate-500">{{tr('已确认','Acknowledged')}}</span></div></section>
    <template v-if="tab==='alerts' && overview?.enabled">
      <section v-if="thresholds" class="bg-white border p-4"><h3 class="font-semibold text-sm mb-3">{{tr('告警阈值','Alert thresholds')}}</h3><div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3"><label v-for="item in thresholdFields" :key="item.key" class="text-xs text-slate-600">{{item.label}}<input v-model.number="thresholds[item.key]" type="number" class="mt-1 block w-full border p-2 text-sm" /></label></div><Button class="mt-3" size="sm" :disabled="!available" @click="saveThresholds">{{tr('保存阈值','Save thresholds')}}</Button></section>
      <section class="bg-white border p-4 overflow-auto"><h3 class="font-semibold text-sm mb-3">{{tr('操作记录','Operations')}}</h3><table class="min-w-full text-xs"><thead><tr class="text-left text-slate-500"><th>{{tr('时间','Time')}}</th><th>{{tr('操作','Action')}}</th><th>{{tr('对象','Target')}}</th><th>{{tr('管理员','Administrator')}}</th><th>{{tr('原因','Reason')}}</th><th>{{tr('结果','Result')}}</th></tr></thead><tbody><tr v-for="op in operations" :key="op.id" class="border-t"><td class="py-2">{{formatTime(op.created)}}</td><td>{{actionLabel(op.action)}}</td><td class="font-mono break-all">{{op.target}}</td><td class="font-mono break-all">{{actorLabel(op.actor)}}</td><td>{{op.reason}}</td><td><span :class="operationClass(op.state)">{{operationState(op.state, op.action)}}</span><div class="text-slate-500">{{formatTime(op.updated)}}</div><details v-if="op.message" :open="focusedOperationId===op.id"><summary class="cursor-pointer text-slate-600">{{tr('操作详情','Operation details')}}</summary><pre class="max-h-60 max-w-xl overflow-auto whitespace-pre-wrap break-all rounded bg-slate-50 p-2 text-xs">{{op.message}}</pre></details></td></tr></tbody></table></section>
    </template>
  </div>
  <Dialog v-model:open="dialogOpen"><DialogContent><DialogHeader><DialogTitle>{{actionLabel(selectedAction)}}</DialogTitle><DialogDescription>{{selectedTarget}}</DialogDescription></DialogHeader><p class="text-sm text-slate-600">{{tr('确认目标后填写操作原因。此操作将被记录。','Verify the target and enter a reason. The operation is audited.')}}</p><label class="text-sm">{{tr('操作原因','Reason')}}<Input v-model="reason" class="mt-1" maxlength="300" /></label><DialogFooter><Button variant="outline" @click="dialogOpen=false">{{tr('返回','Back')}}</Button><Button :disabled="!reason.trim() || operating || !available" @click="execute">{{tr('确认执行','Confirm operation')}}</Button></DialogFooter></DialogContent></Dialog>
</template>
<script setup lang="ts">
import { computed, ref, onMounted, onUnmounted, watch } from 'vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { monitorApi, monitorError, monitorIdentity, monitorSession, monitorText as tr, type MonitorAction, type MonitorOverview, type MonitorPoint, type MonitorAlert, type MonitorOperation, type MonitorThresholds, type MonitorApiStats, type MonitorService, type MonitorGpuProbe } from './api'
import { createPagePoller } from '@/utils/pagePolling'
import { randomMonitorId } from '@/utils/monitorTelemetry'
import { useToast } from '@/components/ui/toast'
import TrendChart from './TrendChart.vue'
export type MonitorTab = 'overview'|'traffic'|'system'|'tasks'|'alerts'
const props=defineProps<{tab:MonitorTab}>(); const emit=defineEmits<{(e:'update:tab',tab:MonitorTab):void;(e:'availability',value:boolean):void;(e:'operation'):void}>()
const tabs=computed<{key:MonitorTab;label:string}[]>(()=>[{key:'overview',label:tr('监控总览','Overview')},{key:'traffic',label:tr('访问与性能','Traffic & performance')},{key:'system',label:tr('系统与服务','System & services')},{key:'tasks',label:tr('任务管理','Tasks')},{key:'alerts',label:tr('告警与运维','Alerts & operations')}])
const selectedService=ref('backend-api');
const overview=ref<MonitorOverview>(); const snapshot=computed(()=>overview.value?.snapshot); const available=computed(()=>Boolean(snapshot.value && !overview.value?.unavailable && Date.now()/1000-snapshot.value.ts<=180)); watch(available,value=>emit('availability',value))
const warnings = computed(() => {
  const value = snapshot.value
  if (!value || !available.value) return []
  const issues = []
  const down = (name: string) => value.services.some(service => service.name === name && (service.state !== 'running' || service.health === 'unhealthy'))
  if (value.web_ok === false) issues.push(tr('Genova 普通前台不可用', 'Genova frontend unavailable'))
  if (down('backend-api')) issues.push(tr('Genova 后端不可用', 'Genova API unavailable'))
  if (down('postgres') || value.business?.db_ok === false) issues.push(tr('业务数据库不可用', 'Business database unavailable'))
  if (down('redis') || value.business?.redis_ok === false) issues.push(tr('Redis 不可用', 'Redis unavailable'))
  if (!value.business || !value.api_fresh) issues.push(tr('部分业务统计尚未更新', 'Business statistics awaiting updates'))
  return issues
})
const points=ref<MonitorPoint[]>([]); const historyApi=ref<MonitorApiStats>(); const alerts=ref<MonitorAlert[]>([]); const operations=ref<MonitorOperation[]>([]); const thresholds=ref<MonitorThresholds>(); const hours=ref(24); const loading=ref(false); const error=ref(''); let poller:ReturnType<typeof createPagePoller>|undefined; let historySequence=0
const fmt=(value?:number|null)=>value==null?'—':Number(value).toFixed(value%1===0?0:1)
const formatBytes=(value?:number|null)=>value==null?'—':`${(value/1073741824).toFixed(2)} GiB`
const formatTime=(ts?:number|null)=>ts?new Date(ts*1000).toLocaleString():'—'
const cards=computed(()=>{const m=snapshot.value?.metrics||{}; const service=snapshot.value?.services||[]; const jobs=snapshot.value?.business?.jobs; return [
  {label:tr('今日独立访客（UTC）','Unique visitors today (UTC)'),value:fmt(m.uv_today),note:tr('按日统计 UV','Daily UV')}, {label:tr('近5分钟活跃账号','Active accounts · 5 min'),value:fmt(m.active),note:`${tr('活跃浏览器','Active browsers')}: ${fmt(m.active_visitors)}`},
  {label:tr('每分钟页面访问','Page views / min'),value:fmt(m.pv),note:'PV'}, {label:tr('每分钟 API 请求','API requests / min'),value:fmt(m.api_requests),note:m.api_5xx==null?'—':`${m.api_5xx} 5xx`},
  {label:tr('服务运行中','Running services'),value:`${service.filter(x=>x.state==='running'&&x.health!=='unhealthy').length} / ${service.length}`,note:tr('查看服务明细','See service details')}, {label:tr('运行任务','Running jobs'),value:jobs?fmt(jobs.running||0):'—',note:tr('数据库状态','Database status')},
  {label:'CPU',value:m.cpu_percent==null?'—':`${fmt(m.cpu_percent)}%`,note:tr('宿主机','Host')}, {label:tr('内存','Memory'),value:formatBytes(m.memory_used),note:`/ ${formatBytes(m.memory_total)}`},
]})
const pageRanks=computed(()=>Object.entries(historyApi.value?.pages||{}).sort((a,b)=>b[1]-a[1]).slice(0,15)); const routeRanks=computed(()=>Object.entries(historyApi.value?.routes||{}).sort((a,b)=>b[1][0]-a[1][0]).slice(0,25))
function p95(bins:number[]) {const n=bins.reduce((a,b)=>a+b,0); if(!n)return '—'; let seen=0;const bounds=[10,25,50,100,250,500,1000,2000,5000,10000,30000,120000,120001];for(let i=0;i<bins.length;i++){seen+=bins[i];if(seen>=n*.95)return i===12?'>120000':String(bounds[i])}return '—'}
const thresholdFields=computed<{key:keyof MonitorThresholds;label:string}[]>(()=>[{key:'service_misses',label:tr('服务失联次数','Missed service samples')},{key:'disk_warning',label:tr('磁盘预警 (%)','Disk warning (%)')},{key:'disk_critical',label:tr('磁盘严重 (%)','Disk critical (%)')},{key:'api_error_percent',label:tr('API 错误率 (%)','API error rate (%)')},{key:'api_min_requests',label:tr('API 最少请求数/分钟','Minimum API requests/min')},{key:'api_minutes',label:tr('API 异常持续分钟','API error duration (min)')},{key:'queue_minutes',label:tr('队列停滞分钟','Queue stall (min)')}])
function serviceLabel(service:MonitorService){if(service.restart_pending)return tr('维护中','Maintenance');if(service.health==='unhealthy')return tr('不健康','Unhealthy');if(service.state==='running')return service.work_state==='busy'?tr('运行中 · 忙碌','Running · busy'):service.work_state==='maintenance'?tr('维护中','Maintenance'):(service.name.includes('worker')||service.name==='dispatcher')&&!service.heartbeat?tr('运行中 · 心跳未知','Running · heartbeat unknown'):tr('运行中','Running');return ({exited:tr('已停止','Stopped'),created:tr('未启动','Created'),missing:tr('不存在','Missing'),unknown:tr('未知','Unknown')})[service.state]||service.state}
function probeLabel(result: MonitorGpuProbe | null) {
  return result == null ? tr('未验证','Not checked') : result.ok ? tr('通过','Passed') : tr('失败','Failed')
}
function gpuCheckLabel(service: MonitorService) {
  if (serviceOperations.value[service.name]?.state === 'partial') return tr('等待 CUDA 验证','Awaiting CUDA verification')
  if (serviceOperationActive(service.name)) return tr('运维中','Maintenance in progress')
  const check = service.gpu_check
  if (!check?.visibility) return tr('未检查','Not checked')
  if (!check.visibility.ok) return tr('GPU 访问异常','GPU unavailable')
  if (check.cuda?.ok === false) return tr('CUDA 验证失败','CUDA check failed')
  if (check.cuda?.ok) return check.pending ? tr('CUDA 已验证 · 待复查','CUDA verified · recheck pending') : tr('CUDA 已验证','CUDA verified')
  return tr('GPU 可见 · CUDA 待验证','GPU visible · CUDA unverified')
}
function gpuCheckClass(service: MonitorService) {
  if (serviceOperationActive(service.name)) return 'text-amber-700'
  const check = service.gpu_check
  if (check?.visibility?.ok === false || check?.cuda?.ok === false) return 'text-red-700'
  return check?.cuda?.ok ? 'text-emerald-700' : 'text-slate-600'
}
function alertMessage(a:MonitorAlert){if(a.key==='gpu:host')return a.message.replace('Host GPU unavailable',tr('宿主机 GPU 不可用','Host GPU unavailable'));if(a.key.startsWith('gpu:visibility:'))return a.message.replace('GPU visibility:',tr('GPU 访问异常：','GPU visibility:'));if(a.key.startsWith('gpu:cuda:'))return a.message.replace('CUDA verification:',tr('CUDA 验证失败：','CUDA verification:'));if(a.key==='inventory')return tr('Docker 状态采集失败','Docker inventory unavailable');if(a.key.startsWith('service:'))return `${tr('服务失联','Service unavailable')}: ${a.key.slice(8)}`;if(a.key.startsWith('disk:'))return `${tr('磁盘容量告警','Disk capacity')}: ${a.key.slice(5)}`;if(a.key.startsWith('queue:'))return `${tr('队列停滞','Queue stalled')}: ${a.key.slice(6)}`;return a.key==='api_errors'?tr('API 服务端错误率过高','High API error rate'):a.key==='cancel_timeout'?tr('取消操作尚未确认','Cancellation not confirmed'):a.message}
function actionLabel(action:string){return ({start_service:tr('启动服务','Start service'),restart_service:tr('安全重启','Safe restart'),check_cuda_service:tr('验证 CUDA','Verify CUDA'),cancel_job:tr('取消任务','Cancel job'),cancel_workflow:tr('取消关联工作流','Cancel associated workflow')})[action]||action}
function operationState(state:string, action?:string){
  if (action?.endsWith('_service') && state==='succeeded') return tr('已完成','Completed')
  if (action==='restart_service' && state==='partial') return tr('已重启，待 CUDA 验证','Restarted, CUDA check pending')
  if (action==='restart_service' && state==='failed') return tr('已重启，GPU/CUDA 检查失败','Restarted, GPU/CUDA check failed')
  return ({pending:tr('等待','Pending'),running:tr('处理中','Running'),succeeded:tr('已提交/完成','Submitted/completed'),rejected:tr('已拒绝','Rejected'),failed:tr('失败','Failed'),partial:tr('等待空闲验证','Awaiting CUDA verification'),uncertain:tr('结果待确认','Unconfirmed')})[state]||state}
function operationClass(state: string) {
  if (state === 'succeeded') return 'text-emerald-700'
  if (state === 'failed' || state === 'rejected' || state === 'uncertain') return 'text-red-700'
  return 'text-amber-700'
}
const focusedOperationId = ref('')
const serviceOperations = computed(() => {
  const result: Record<string, MonitorOperation> = {}
  for (const op of operations.value) {
    if (op.action.endsWith('_service') && !result[op.target]) result[op.target] = op
  }
  return result
})
function inProgress(op?: MonitorOperation) {
  return op?.state === 'pending' || op?.state === 'running' || op?.state === 'partial'
}
function serviceOperationActive(name: string) {
  return operations.value.some(op => op.target === name && op.action.endsWith('_service') && inProgress(op))
}
const activeServiceOperations = computed(() => operations.value.filter(op => op.action.endsWith('_service') && inProgress(op)))
const showOperations = () => ['overview', 'system', 'alerts'].includes(props.tab)
let operationPoller: ReturnType<typeof createPagePoller> | undefined
let readingOperations = false
function mergeOperations(incoming: MonitorOperation[], replace = false) {
  const previous = new Map(operations.value.map(op => [op.id, op]))
  const next = replace ? new Map<string, MonitorOperation>() : new Map(previous)
  for (const op of incoming) {
    const old = previous.get(op.id)
    const newer = old && (old.updated > op.updated ||
      (old.updated === op.updated && old.action.endsWith('_service') && old.message.length > op.message.length))
    next.set(op.id, newer ? old : op)
  }
  // Preserve an in-flight submission if a concurrent history request predates it.
  if (replace) for (const op of previous.values()) {
    if (!next.has(op.id) && (inProgress(op) || op.id === focusedOperationId.value)) next.set(op.id, op)
  }
  operations.value = Array.from(next.values()).sort((a, b) => b.created - a.created || b.updated - a.updated).slice(0, 200)
}
async function refreshOperationProgress() {
  if (!operationPoller?.visible() || readingOperations || !showOperations()) return
  readingOperations = true
  let failed = false
  try {
    const ids = activeServiceOperations.value.map(op => op.id)
    const results = await Promise.all(ids.map(id => monitorApi.operation(id)))
    if (operationPoller?.active()) {
      const rows = results.map(r => r.data)
      mergeOperations(rows)
      if (rows.some(op => !inProgress(op))) {
        // Refresh only the small current snapshot, not all history charts.
        const { data } = await monitorApi.overview()
        if (operationPoller?.active() && !data.unavailable &&
            (data.snapshot?.ts ?? 0) >= (snapshot.value?.ts ?? 0)) overview.value = data
      }
    }
  } catch {
    failed = true
  } finally {
    readingOperations = false
    operationPoller?.schedule(failed)
  }
}
function actorLabel(actor: string) {
  const administrator = monitorSession.value
  return administrator?.actor_id === actor ? administrator.email : actor
}

function reportError(err: unknown) {
  error.value = monitorError(err)
  useToast().toast({ title: error.value, variant: 'destructive' })
}

async function refreshHistory() {
  const seq = ++historySequence
  if (!poller?.visible() || overview.value?.unavailable) return
  try {
    const { data } = await monitorApi.series(hours.value)
    if (poller?.active() && seq === historySequence) {
      points.value = data.points
      historyApi.value = data.api
    }
  } catch {
    if (poller?.active()) error.value = tr('历史数据暂不可用', 'History unavailable')
  }
}

let refreshRequested = false
async function refresh() {
  if (!poller?.visible()) return
  if (loading.value) {
    refreshRequested = true
    return
  }
  loading.value = true
  let failed = false
  try {
    const { data } = await monitorApi.overview()
    if (!poller?.active()) return
    overview.value = data.unavailable ? { ...data, snapshot: snapshot.value ?? null } : data
    error.value = ''
    if (data.unavailable) {
      failed = true
      return
    }
    const tasks: Promise<unknown>[] = []
    if (['overview', 'traffic', 'system'].includes(props.tab)) tasks.push(refreshHistory())
    if (['overview', 'alerts'].includes(props.tab)) {
      tasks.push(monitorApi.alerts().then(r => { if (poller?.active()) alerts.value = r.data }))
    }
    if (showOperations()) {
      tasks.push(monitorApi.operations().then(r => {
        if (poller?.active()) {
          mergeOperations(r.data, true)
          operationPoller?.schedule()
        }
      }))
    }
    if (props.tab === 'alerts') {
      if (!thresholds.value) tasks.push(monitorApi.settings().then(r => { if (poller?.active()) thresholds.value = r.data }))
    }
    await Promise.all(tasks)
  } catch (err) {
    failed = true
    if (poller?.active()) {
      overview.value = { enabled: true, snapshot: snapshot.value ?? null, unavailable: true }
      error.value = monitorError(err)
    }
  } finally {
    loading.value = false
    if (refreshRequested && poller?.visible()) {
      refreshRequested = false
      void refresh()
    } else {
      poller?.schedule(failed)
    }
  }
}

watch(() => props.tab, () => { if (poller?.visible()) void refresh() })
onMounted(() => {
  poller = createPagePoller(refresh, () => true, 60000, () => true, monitorIdentity)
  const shouldReadProgress = () => showOperations() && activeServiceOperations.value.length > 0
  operationPoller = createPagePoller(refreshOperationProgress, shouldReadProgress, 2000, shouldReadProgress, monitorIdentity)
  void refresh()
})
onUnmounted(() => { poller?.dispose(); operationPoller?.dispose(); historySequence++ })

const dialogOpen = ref(false)
const selectedAction = ref<MonitorAction>('cancel_job')
const selectedTarget = ref('')
const operationId = ref('')
const reason = ref('')
const operating = ref(false)
const submittingTarget = ref('')
function askOperation(action: MonitorAction, target: string) {
  if (!available.value || !monitorSession.value || operating.value) return
  if (action === 'restart_service' || action === 'check_cuda_service') {
    if (!serviceOperationActive(target)) void submitOperation(randomMonitorId(), action, target)
    return
  }
  selectedAction.value = action
  selectedTarget.value = target
  operationId.value = randomMonitorId()
  reason.value = ''
  dialogOpen.value = true
}

async function execute() {
  if (!reason.value.trim()) return
  await submitOperation(operationId.value, selectedAction.value, selectedTarget.value, reason.value.trim())
}

async function submitOperation(id: string, action: MonitorAction, target: string, operationReason?: string) {
  if (operating.value || !available.value) return
  operating.value = true
  submittingTarget.value = target
  try {
    const { data } = await monitorApi.operate(id, action, target, operationReason)
    if (!poller?.active()) return
    dialogOpen.value = false
    if (action.endsWith('_service')) {
      focusedOperationId.value = data.id
      mergeOperations([data])
      void refreshOperationProgress()
    } else {
      useToast().toast({ title: tr('操作已提交，请查看状态和操作记录', 'Operation submitted; check status and operation history') })
      emit('operation')
      await refresh()
    }
  } catch (err) {
    if (poller?.active()) reportError(err)
  } finally {
    operating.value = false
    submittingTarget.value = ''
  }
}

async function acknowledge(id: string) {
  try { await monitorApi.acknowledge(id); await refresh() } catch (err) { reportError(err) }
}

async function saveThresholds() {
  if (!thresholds.value) return
  try {
    const { data } = await monitorApi.saveSettings(thresholds.value)
    thresholds.value = data
    useToast().toast({ title: tr('阈值已保存', 'Thresholds saved') })
  } catch (err) { reportError(err) }
}
defineExpose({askOperation})
</script>
