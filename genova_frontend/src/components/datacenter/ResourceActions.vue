<script setup lang="ts">
import { computed } from 'vue'
import { Download, Edit2, MoreHorizontal, Trash2 } from 'lucide-vue-next'
import type { BackendDatasetFile } from '@/api/genovaBackend'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'

const props = defineProps<{
  item: { kind: string; files?: BackendDatasetFile[] }
  contextReady: boolean
}>()
const emit = defineEmits<{
  download: [file?: BackendDatasetFile]
  rename: [file?: BackendDatasetFile]
  remove: []
  openContext: [path: string]
  editContext: []
}>()
const multipleFiles = computed(() => props.item.kind !== 'protein_context' && (props.item.files?.length || 0) > 1)
</script>

<template>
  <div class="ml-auto flex shrink-0 items-center justify-end gap-1" @click.stop>
    <div class="size-8 shrink-0">
      <DropdownMenu v-if="item.kind === 'protein_context'">
        <DropdownMenuTrigger as-child>
          <Button size="icon" variant="ghost" class="size-8 text-muted-foreground hover:text-primary" :aria-label="$t('platform.moreActions')" :title="$t('platform.moreActions')"><MoreHorizontal class="size-4" aria-hidden="true" /></Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" class="min-w-44">
          <template v-if="contextReady">
            <DropdownMenuItem @select="emit('openContext', '/molgen')">{{ $t('platform.deNovoGeneration') }}</DropdownMenuItem>
            <DropdownMenuItem @select="emit('openContext', '/molopt')">{{ $t('platform.leadOptimization') }}</DropdownMenuItem>
          </template>
          <DropdownMenuItem v-else @select="emit('editContext')">{{ $t('platform.prepare') }}</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
    <DropdownMenu v-if="multipleFiles">
      <DropdownMenuTrigger as-child>
        <Button size="icon" variant="ghost" class="size-8 text-muted-foreground hover:text-primary" :aria-label="$t('data.下载')" :title="$t('data.下载')"><Download class="size-4" aria-hidden="true" /></Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" class="max-h-80 min-w-48 max-w-[320px] overflow-auto">
        <DropdownMenuItem v-for="file in item.files" :key="file.id" @select="emit('download', file)"><span class="break-all">{{ file.original_filename }}</span></DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
    <Button v-else size="icon" variant="ghost" class="size-8 text-muted-foreground hover:text-primary" :aria-label="$t('data.下载')" :title="$t('data.下载')" @click="emit('download')"><Download class="size-4" aria-hidden="true" /></Button>

    <DropdownMenu v-if="multipleFiles">
      <DropdownMenuTrigger as-child>
        <Button size="icon" variant="ghost" class="size-8 text-muted-foreground hover:text-primary" :aria-label="$t('data.重命名文件')" :title="$t('data.重命名文件')"><Edit2 class="size-4" aria-hidden="true" /></Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" class="max-h-80 min-w-48 max-w-[320px] overflow-auto">
        <DropdownMenuItem v-for="file in item.files" :key="file.id" @select="emit('rename', file)"><span class="break-all">{{ file.original_filename }}</span></DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
    <Button v-else size="icon" variant="ghost" class="size-8 text-muted-foreground hover:text-primary" :aria-label="$t('platform.renameResource')" :title="$t('platform.renameResource')" @click="emit('rename')"><Edit2 class="size-4" aria-hidden="true" /></Button>
    <Button size="icon" variant="ghost" class="size-8 text-muted-foreground hover:bg-destructive/10 hover:text-destructive" :aria-label="$t('platform.delete')" :title="$t('platform.delete')" @click="emit('remove')"><Trash2 class="size-4" aria-hidden="true" /></Button>

  </div>
</template>
