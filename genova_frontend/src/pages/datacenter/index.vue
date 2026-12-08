<template>
  <app_frame>
    <PageHeader :title="t('platform.dataCenter')" :help="{ path: '/help', query: { article: 'datasets-workflow' } }" :help-label="t('platform.usageGuide')" />
    <div class="resource-page mx-auto flex max-w-[1680px] flex-col gap-3">
      <nav class="resource-source-tabs" :aria-label="t('platform.dataCenter')">
        <button v-for="tab in tabs" :key="tab.value" type="button" class="resource-source-tab" :aria-pressed="activeTab === tab.value" :disabled="tab.disabled" @click="updateTabUrl(tab.value)">
          <component :is="tab.icon" class="size-4" aria-hidden="true" />{{ t(tab.label) }}
        </button>
      </nav>

      <section v-if="activeTab === 'builtin'" class="space-y-3">
        <div class="flex items-center justify-between gap-3">
          <span class="text-sm text-muted-foreground">{{ builtinLoaded ? builtinDatasets.length : '—' }} {{ t('data.个数据库') }}</span>
          <ResourceSort v-model="builtinSort" />
        </div>
        <div v-if="builtinError" role="alert" class="workbench-panel flex items-center justify-between gap-3 p-4 text-sm text-destructive">
          <span>{{ builtinError }}</span><Button size="sm" variant="outline" :disabled="builtinRefreshing" @click="loadBuiltinDatasets()">{{ $t('platform.retryLoad') }}</Button>
        </div>
        <FeedbackState v-if="builtinRefreshing && !builtinLoaded" kind="loading" :title="$t('platform.loading')" />
        <p v-else-if="builtinRefreshing" role="status" class="text-xs text-muted-foreground">{{ $t('platform.refreshing') }}</p>
        <FeedbackState v-if="builtinLoaded && !builtinDatasets.length" :title="t('data.数据中心为空')" />
        <div v-if="builtinLoaded && builtinDatasets.length" class="resource-grid">
          <button v-for="dataset in sortedBuiltinDatasets" :key="dataset.dataset_id" type="button" class="resource-card builtin-card" @click="openDataPreview(dataset)">
            <div class="flex items-start gap-3">
              <span class="resource-icon"><component :is="getResourceIcon(dataset)" class="size-5" aria-hidden="true" /></span>
              <h3 class="min-w-0 flex-1 break-words text-base font-semibold">{{ dataset.name }}</h3>
              <ChevronRight class="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
            </div>
            <p v-if="dataset.description" class="builtin-description" :title="dataset.description">{{ dataset.description }}</p>
            <div class="mt-auto flex items-center justify-between gap-2 border-t pt-3 text-xs text-muted-foreground">
              <span>{{ getFileExtension(dataset.name).toUpperCase() }}</span><span>{{ formatFileSize(dataset.file_size) }}</span>
            </div>
          </button>
        </div>
      </section>

      <section v-else-if="activeTab === 'mydata'" class="space-y-3">
        <div class="workbench-panel resource-toolbar">
          <div class="resource-category-row">
            <div class="resource-categories" role="group" :aria-label="t('platform.resourceCategories')">
              <button v-for="category in resourceCategories" :key="category.value" type="button" class="resource-category" :aria-pressed="resourceCategory === category.value" @click="resourceCategory = category.value">
                <span>{{ t(category.label) }}</span>
                <span class="resource-category-count">{{ dataLoaded ? categoryCounts[category.value] : '—' }}</span>
              </button>
            </div>
            <Button class="shrink-0" @click="showUploadDialog = true"><Plus class="size-4" />{{ t('data.上传文件') }}</Button>
          </div>
          <div class="resource-filter-row">
            <div class="resource-search relative min-w-0">
              <Search class="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
              <Input v-model="searchQuery" :placeholder="t('platform.resourceSearch')" :aria-label="t('platform.resourceSearch')" class="w-full pl-9" />
            </div>
            <Select v-model="fileTypeFilter">
              <SelectTrigger class="w-36 shrink-0" :aria-label="t('data.文件类型')"><SelectValue :placeholder="t('data.文件类型')" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">{{ t('platform.allFileTypes') }}</SelectItem>
                <SelectItem v-if="['all', 'other'].includes(resourceCategory)" value="csv">CSV/TSV</SelectItem>
                <SelectItem v-if="['all', 'raw'].includes(resourceCategory)" value="pdb">PDB</SelectItem>
                <SelectItem v-if="['all', 'raw'].includes(resourceCategory)" value="cif">CIF</SelectItem>
                <SelectItem v-if="['all', 'ligand'].includes(resourceCategory)" value="sdf">SDF</SelectItem>
                <SelectItem v-if="['all', 'ligand'].includes(resourceCategory)" value="mol">MOL</SelectItem>
                <SelectItem v-if="['all', 'ligand'].includes(resourceCategory)" value="mol2">MOL2</SelectItem>
                <SelectItem v-if="['all', 'prepared'].includes(resourceCategory)" value="prepared_receptor">{{ $t('platform.preparedReceptor') }}</SelectItem>
                <SelectItem v-if="['all', 'prepared'].includes(resourceCategory)" value="protein_context">{{ $t('platform.proteinContextLabel') }}</SelectItem>
              </SelectContent>
            </Select>
            <ResourceSort v-model="resourceSort" />
            <div class="ml-auto flex flex-wrap items-center justify-end gap-2">
              <template v-if="selectedItems.length">
                <span class="text-xs text-muted-foreground" role="status">{{ t('platform.resourceSelection', { count: selectedItems.length }) }}<span v-if="hiddenSelectedCount"> ({{ t('platform.resourceHiddenSelection', { count: hiddenSelectedCount }) }})</span></span>
                <Button size="icon" variant="ghost" class="size-8" :aria-label="t('platform.clearSelection')" :title="t('platform.clearSelection')" @click="selectedItems = []"><X class="size-4" /></Button>
                <Button variant="outline" class="text-destructive" :disabled="deleting" @click="confirmBatchDelete"><Trash2 class="size-4" />{{ t('data.批量删除') }}</Button>
              </template>
              <span v-else-if="dataLoaded" class="text-xs text-muted-foreground">{{ t('platform.resourceCount', { count: filteredDataList.length }) }}</span>
              <span v-if="dataLoaded && isRefreshing" role="status" class="text-xs text-muted-foreground">{{ $t('platform.refreshing') }}</span>
              <div class="resource-view-switch" :aria-label="`${t('data.列表视图')} / ${t('data.网格视图')}`" role="group">
                <Button variant="ghost" size="icon" class="resource-view-option" :aria-label="t('data.列表视图')" :title="t('data.列表视图')" :aria-pressed="viewMode === 'list'" @click="viewMode = 'list'"><List class="size-4" /></Button>
                <Button variant="ghost" size="icon" class="resource-view-option" :aria-label="t('data.网格视图')" :title="t('data.网格视图')" :aria-pressed="viewMode === 'grid'" @click="viewMode = 'grid'"><LayoutGrid class="size-4" /></Button>
              </div>
            </div>
          </div>
        </div>

        <div v-if="dataError" role="alert" class="workbench-panel flex items-center justify-between gap-3 p-4 text-sm text-destructive">
          <span>{{ dataError }}</span><Button size="sm" variant="outline" :disabled="isRefreshing" @click="loadDataList()">{{ $t('platform.retryLoad') }}</Button>
        </div>
        <FeedbackState v-if="isLoading" kind="loading" :title="$t('platform.loading')" />
        <div v-else-if="dataLoaded && !filteredDataList.length" class="workbench-panel">
          <FeedbackState :title="dataList.length ? $t('platform.noMatchingFiles') : $t('platform.noPersonalData')">
            <Button v-if="!dataList.length" variant="outline" @click="showUploadDialog = true">{{ t('data.上传文件') }}</Button>
          </FeedbackState>
        </div>
        <template v-else-if="dataLoaded">
          <div v-if="viewMode === 'list'" class="workbench-panel overflow-x-auto">
            <table class="workbench-list-table resource-table">
              <colgroup><col class="w-11" /><col /><col class="w-[18%]" /><col class="w-[13%]" /><col class="w-[17%]" /><col class="w-[100px]" /></colgroup>
              <thead>
                <tr><th></th><th>{{ t('platform.resourceName') }}</th><th>{{ t('platform.resourceType') }}</th><th>{{ t('platform.resourceSize') }}</th><th>{{ t('platform.created') }}</th><th class="text-right">{{ t('task.操作') }}</th></tr>
              </thead>
              <tbody v-for="group in groupedDataList" :key="group.label">
                <tr v-if="resourceSort === 'time'" class="resource-group"><td colspan="6"><span>{{ t(group.label) }}</span><span class="ml-2 font-normal text-muted-foreground">{{ group.items.length }}</span></td></tr>
                <tr v-for="item in group.items" :key="item.dataset_id" :class="{ 'is-selected': selectedItems.includes(item.dataset_id) }">
                  <td><Checkbox :checked="selectedItems.includes(item.dataset_id)" :aria-label="resourceName(item)" @update:checked="toggleSelection(item.dataset_id, $event)" /></td>
                  <td>
                    <div class="flex min-w-0 items-center gap-3">
                      <component :is="getResourceIcon(item)" class="size-5 shrink-0 text-info-foreground" aria-hidden="true" />
                      <div class="min-w-0 flex-1">
                        <button type="button" :title="resourceName(item)" class="resource-name" @click="openDataPreview(item)">{{ resourceName(item) }}</button>
                        <div v-if="item.kind === 'protein_context' || item.resource_file_count > 1" class="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                          <span v-if="item.kind === 'protein_context'" class="status-badge" :class="statusTone(item.status)">{{ statusLabel(item.status) }}</span>
                          <span v-if="item.resource_file_count > 1">{{ t('platform.resourceFileCount', { count: item.resource_file_count }) }}</span>
                        </div>
                      </div>
                    </div>
                  </td>
                  <td><span class="block truncate text-muted-foreground" :title="resourceType(item)">{{ resourceType(item) }}</span></td>
                  <td class="whitespace-nowrap text-muted-foreground">{{ formatFileSize(item.resource_size ?? item.file_size) }}</td>
                  <td class="whitespace-nowrap text-muted-foreground">{{ formatDate(item.created_at) }}</td>
                  <td>
                    <ResourceActions :item="item" :context-ready="item.kind === 'protein_context' && isProteinContextReady({ ...item.meta, status: item.status })"
                      @download="file => downloadFile(file ? resourceFileItem(item, file) : item)" @rename="file => openRenameDialog(file ? resourceFileItem(item, file) : item)"
                      @remove="confirmDeleteSingle(item)" @open-context="path => openContext(item, path)" @edit-context="editContext(item)" />
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-else class="space-y-4">
            <section v-for="group in groupedDataList" :key="group.label">
              <h3 v-if="resourceSort === 'time'" class="resource-group-heading">{{ t(group.label) }} <span class="ml-1 font-normal">{{ group.items.length }}</span></h3>
              <div class="resource-grid">
                <article v-for="item in group.items" :key="item.dataset_id" class="resource-card personal-card" :class="{ 'resource-card-selected': selectedItems.includes(item.dataset_id) }">
                  <div class="flex items-center gap-3">
                    <Checkbox :checked="selectedItems.includes(item.dataset_id)" :aria-label="resourceName(item)" @update:checked="toggleSelection(item.dataset_id, $event)" />
                    <button type="button" class="resource-card-body min-w-0 flex-1 text-left" @click="openDataPreview(item)">
                      <div class="flex items-start gap-3">
                        <span class="resource-icon"><component :is="getResourceIcon(item)" class="size-5" aria-hidden="true" /></span>
                        <div class="min-w-0 flex-1">
                          <h3 class="resource-name" :title="resourceName(item)">{{ resourceName(item) }}</h3>
                          <div class="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                            <span>{{ resourceType(item) }}</span>
                            <span v-if="item.resource_file_count > 1">{{ t('platform.resourceFileCount', { count: item.resource_file_count }) }}</span>
                          </div>
                        </div>
                        <ChevronRight class="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                      </div>
                    </button>
                  </div>
                  <div class="mt-auto flex items-center justify-between gap-2 border-t pt-2">
                    <div class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                      <span>{{ formatFileSize(item.resource_size ?? item.file_size) }}</span><span>{{ formatDate(item.created_at) }}</span>
                      <span v-if="item.kind === 'protein_context'" class="status-badge" :class="statusTone(item.status)">{{ statusLabel(item.status) }}</span>
                    </div>
                    <ResourceActions :item="item" :context-ready="item.kind === 'protein_context' && isProteinContextReady({ ...item.meta, status: item.status })"
                      @download="file => downloadFile(file ? resourceFileItem(item, file) : item)" @rename="file => openRenameDialog(file ? resourceFileItem(item, file) : item)"
                      @remove="confirmDeleteSingle(item)" @open-context="path => openContext(item, path)" @edit-context="editContext(item)" />
                  </div>
                </article>
              </div>
            </section>
          </div>
        </template>
      </section>
    </div>

    <!-- Upload Dialog -->
    <Dialog v-model:open="showUploadDialog">
      <DialogContent class="sm:max-w-md">
        <div class="space-y-4">
          <div class="space-y-1">
            <DialogTitle as="h3">{{ t('data.上传文件') }}</DialogTitle>
            <DialogDescription>{{ t('data.支持PDB、CIF、CSV/TSV、SDF、MOL、MOL2格式') }}</DialogDescription>
          </div>
          
          <FileUploader
            accept=".pdb,.ent,.cif,.mmcif,.csv,.tsv,.txt,.sdf,.mol,.mol2"
            @upload-complete="handleUploadComplete"
            @upload-error="handleUploadError"
          />
        </div>
      </DialogContent>
    </Dialog>

    <!-- Data Preview Dialog -->
    <Dialog v-model:open="showPreviewDialog">
      <DialogContent class="max-w-7xl h-[85vh] flex flex-col">
        <DialogDescription class="sr-only">{{ t('platform.dialogA11y.preview') }}</DialogDescription>
        <div v-if="previewData.dataset_id" class="flex h-full min-h-0 flex-col">
          <div class="mb-4 flex shrink-0 items-start justify-between gap-3 pr-6">
            <div class="min-w-0 flex-1">
              <DialogTitle as="h3" class="truncate text-base font-semibold leading-6" :title="resourceName(previewResource || previewData)">{{ resourceName(previewResource || previewData) }}</DialogTitle>
              <div v-if="previewResource" class="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
                <span>{{ resourceType(previewResource) }}</span>
                <span>{{ formatFileSize(previewResource.resource_size ?? previewResource.file_size) }}</span>
                <span v-if="previewResource.source">{{ getSourceDisplay(previewResource.source) }}</span>
              </div>
            </div>
            <div class="flex items-center space-x-2">
              <Button size="sm" variant="outline" :disabled="previewLoading" @click="downloadFile(previewData)">
                <Download class="w-4 h-4 mr-2" />
                {{ t('result.下载') }}
              </Button>
            </div>
          </div>
          
          <div v-if="previewResource?.kind !== 'protein_context' && previewResource?.files?.length > 1" class="mb-3 flex shrink-0 items-center gap-3 rounded-md border bg-secondary p-3">
            <Label for="preview-resource-file" class="shrink-0">{{ t('platform.datasetFile') }}</Label>
            <select id="preview-resource-file" class="min-w-0 flex-1 rounded-md border bg-card px-3 text-sm" :value="previewData.file_id" @change="selectPreviewFile(($event.target as HTMLSelectElement).value)">
              <option v-for="file in previewResource.files" :key="file.id" :value="file.id">{{ artifactLabel(file) }}</option>
            </select>
          </div>
          <dl v-if="previewData.contextDetails" class="mb-3 grid shrink-0 grid-cols-1 gap-x-6 gap-y-1 text-xs text-slate-600 sm:grid-cols-2"><div v-for="(value, label) in previewData.contextDetails" :key="label" class="flex gap-2"><dt>{{ label }}</dt><dd>{{ value }}</dd></div></dl>
          <details v-if="previewData.resourceFiles?.length" class="mb-3 shrink-0 rounded-md border p-3 text-sm">
            <summary class="cursor-pointer font-medium">{{ t('platform.resourceFiles') }} <span class="ml-1 font-normal text-muted-foreground">{{ previewData.resourceFiles.length }}</span></summary>
            <div class="mt-2 grid max-h-40 gap-1 overflow-auto">
              <button v-for="file in previewData.resourceFiles" :key="file.id" class="flex items-center justify-between gap-3 rounded px-2 py-1 text-left hover:bg-slate-100" @click="downloadFile({ dataset_id: file.dataset_id, file_id: file.id, name: file.original_filename })">
                <span class="min-w-0 truncate">{{ artifactLabel(file) }}</span>
                <Download class="h-4 w-4 shrink-0" />
              </button>
            </div>
          </details>
          <div class="min-h-0 flex-1 overflow-hidden">
            <FeedbackState v-if="previewLoading" kind="loading" :title="t('platform.loading')" class="h-full" />
            <FeedbackState v-else-if="previewNotice" :title="previewNotice" class="h-full" />
            <iframe
              v-else-if="isPdf(previewData.name)"
              :src="previewData.fileUrl"
              class="h-full w-full border-0"
            />
            
            <!-- PDB/CIF 结构预览器 -->
            <Protein3dMolstar 
              v-else-if="isStructure(previewData.name)" 
              ref="proteinViewerRef"
              :key="`${previewData.dataset_id}:${previewData.file_id}`"
              class="h-full"
              :wait_molstar_init="true"
            />
            
            <!-- 图片预览 -->
            <div v-else-if="isImage(previewData.name)" class="h-full flex items-center justify-center bg-gray-50">
              <img :src="previewData.fileUrl" class="max-h-full max-w-full object-contain" />
            </div>
            
            <div v-else-if="isDelimitedFile(previewData.name)" class="flex h-full min-h-0 flex-col gap-3 lg:flex-row">
              <div class="flex min-h-0 min-w-0 flex-1 flex-col gap-2">
                <template v-if="!csvTable.error">
                  <ul v-if="csvTable.warnings.length" role="status" class="shrink-0 space-y-1 rounded border border-amber-200 bg-amber-50 p-2 text-xs text-amber-800">
                    <li v-for="(warning, index) in csvTable.warnings" :key="index">{{ tableIssueText(warning) }}</li>
                  </ul>
                  <div class="min-h-[120px] flex-1 overflow-auto border border-slate-200">
                    <table class="w-full text-sm">
                      <thead class="sticky top-0 bg-slate-50">
                        <tr>
                          <th v-if="csvSmilesColumn >= 0" class="px-3 py-2 text-left">{{ t('data_preview.structure') }}</th>
                          <th v-for="(header, column) in csvTable.headers" :key="column" class="whitespace-nowrap px-3 py-2 text-left">{{ header || t('platform.tableColumn', { number: column + 1 }) }}</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr v-for="(row, rowIndex) in csvPageRows" :key="(csvPage - 1) * 50 + rowIndex" class="border-t" :class="selectedCsvRow === (csvPage - 1) * 50 + rowIndex ? 'bg-blue-50' : ''">
                          <td v-if="csvSmilesColumn >= 0" class="px-3 py-2">
                            <Button size="sm" variant="outline" :disabled="!row[csvSmilesColumn]?.trim()"
                              :aria-label="t('platform.previewMoleculeRow', { row: (csvPage - 1) * 50 + rowIndex + 1 })"
                              @click="selectedCsvRow = (csvPage - 1) * 50 + rowIndex">{{ t('data_preview.show2dstructure') }}</Button>
                          </td>
                          <td v-for="(_, column) in csvTable.headers" :key="column" class="max-w-xs whitespace-pre-wrap break-words px-3 py-2">{{ row[column] ?? '' }}</td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                  <div class="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
                    <span>{{ t('platform.tableRows', { count: csvTable.rows.length }) }}</span>
                    <div class="flex items-center gap-2">
                      <Button size="sm" variant="outline" :disabled="csvPage <= 1" @click="csvPage--">{{ t('data_preview.上一页') }}</Button>
                      <span>{{ t('platform.tablePage', { page: csvPage, pages: csvPages }) }}</span>
                      <Button size="sm" variant="outline" :disabled="csvPage >= csvPages" @click="csvPage++">{{ t('data_preview.下一页') }}</Button>
                    </div>
                  </div>
                </template>
                <template v-else>
                  <p role="alert" class="text-sm text-red-700">{{ csvTable.issue ? tableIssueText(csvTable.issue) : t('platform.tableParseFailed') }}</p>
                  <pre class="flex-1 overflow-auto whitespace-pre-wrap bg-slate-50 p-4 text-xs">{{ previewData.textContent }}</pre>
                </template>
              </div>
              <div v-if="selectedCsvInput" class="flex h-[min(40vh,360px)] min-h-[260px] flex-col gap-2 lg:h-auto lg:w-2/5 lg:min-w-[300px]">
                <Button size="sm" variant="outline" class="self-end" @click="selectedCsvRow = null">{{ t('platform.closeMoleculePreview') }}</Button>
                <MoleculePreview :input="selectedCsvInput" :caption="t('platform.previewMoleculeRow', { row: (selectedCsvRow ?? 0) + 1 })" class="min-h-0 flex-1" />
              </div>
            </div>

            <MoleculePreview
              v-else-if="previewData.moleculeInput"
              :input="previewData.moleculeInput"
            />
            
            <pre
              v-else-if="previewData.dataset_id && !isSpecialFile(previewData.name)"
              class="h-full overflow-auto whitespace-pre-wrap bg-slate-50 p-4 text-xs"
            >{{ previewData.textContent }}</pre>
            
            <!-- 不支持的文件类型 -->
            <div v-else class="h-full flex items-center justify-center bg-gray-50">
              <div class="text-center">
                <FileText class="w-12 h-12 mx-auto mb-4 text-gray-400" />
                <p class="text-sm text-gray-500">{{ t('data.预览不支持此文件类型') }}</p>
              </div>
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>

    <!-- Rename Dialog -->
    <Dialog v-model:open="showRenameDialog">
      <DialogContent class="sm:max-w-md">
        <div class="space-y-4">
          <DialogTitle as="h3" class="text-base font-semibold leading-6">{{ t('data.重命名文件') }}</DialogTitle>
          <DialogDescription class="sr-only">{{ t('platform.dialogA11y.rename') }}</DialogDescription>
          <div class="space-y-2">
            <Label for="new-name">{{ t('data.新文件名') }}</Label>
            <div class="flex">
              <Input
                id="new-name"
                v-model="renameForm.newName"
                :maxlength="renameForm.fileId ? undefined : NAME_MAX_LENGTH"
                class="h-11 flex-1 py-1.5 font-mono text-base font-medium leading-normal"
              />
              <div v-if="renameForm.extension" class="flex items-center px-3">
                <div class="relative flex-shrink-0">
                  <component 
                    :is="getFileIcon(`dummy.${renameForm.extension}`)" 
                    class="w-10 h-10 text-muted-foreground"
                  />
                  <Badge 
                    variant="outline"
                    class="absolute -bottom-1 -right-1 text-xs px-1"
                  >
                    {{ renameForm.extension.toUpperCase() }}
                  </Badge>
                </div>
              </div>
            </div>
            <p v-if="renameForm.fileId" class="text-xs" :class="renameNameTooLong ? 'text-rose-700' : 'text-slate-500'">
              {{ t('platform.uploadCheck.filenameBytes', { bytes: renameFilenameBytes, max: MAX_FILENAME_BYTES }) }}
            </p>
            <p v-else class="text-xs" :class="renameNameTooLong ? 'text-rose-700' : 'text-slate-500'">{{ nameLengthHint(renameForm.newName) }}</p>
          </div>
          <div class="flex justify-end space-x-2">
            <Button variant="outline" @click="showRenameDialog = false">
              {{ t('result.取消') }}
            </Button>
            <Button @click="confirmRename" :disabled="!renameForm.newName.trim() || renameNameTooLong">
              {{ t('result.确认') }}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>

    <!-- Delete Confirmation Dialog -->
    <AlertDialog v-model:open="showDeleteDialog">
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            {{ deleteTarget.type === 'single' ? t('data.确认删除') : t('data.确认批量删除') }}
          </AlertDialogTitle>
          <AlertDialogDescription>
            <template v-if="deleteTarget.type === 'single'">
              {{ t('platform.deleteResourceConfirm', { name: resourceName(deleteTarget.item) }) }}
            </template>
            <template v-else>
              {{ t('platform.deleteResourcesConfirm', { count: selectedItems.length }) }}
              <span v-if="hiddenSelectedCount" class="mt-2 block">{{ t('platform.resourceHiddenSelection', { count: hiddenSelectedCount }) }}</span>
            </template>
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>{{ t('result.取消') }}</AlertDialogCancel>
          <AlertDialogAction :disabled="deleting" @click="handleDeleteConfirm" class="bg-destructive text-destructive-foreground hover:bg-destructive/90">
            <Loader2 v-if="deleting" class="mr-2 h-4 w-4 animate-spin" aria-hidden="true" />
            {{ t('result.确认删除') }}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>

  </app_frame>
</template>

<script setup lang="ts">
import PageHeader from '@/components/workbench/PageHeader.vue'
import FeedbackState from '@/components/workbench/FeedbackState.vue'
import { getBackendDataset, listAllBackendDatasets, listBuiltinBackendDatasets, downloadBackendDataset } from '@/api/genovaBackend'
import type { BackendDatasetFile } from '@/api/genovaBackend'
import { datacenterIdentity, queryClient } from '@/plugins/tanstack-vue-query'
import { isCancelledError } from '@tanstack/vue-query'
import { isProteinContextReady } from '@/types/proteinContext'
import i18n, { translate, statusLabel } from '@/i18n'
import { isNotFoundError, requestErrorMessage, displayErrorMessage } from '@/utils/requestError'
import { nonEmptyQueryValue, useQueryCleanup } from '@/utils/routeQuery'
import { NAME_MAX_LENGTH, nameLengthHint, nameTooLong } from '@/utils/nameLength'
import { statusTone } from '@/utils/taskPresentation'

import { ref, computed, watch, nextTick, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import { 
  Plus, Trash2, LayoutGrid, List, Search, ChevronRight, X,
  Download, FileText, File, Files, FileSpreadsheet, FileImage, FileJson, FileCode,
  FileArchive, FileType2, FileBox, Atom, Layers3, Server, FolderHeart, Loader2
} from 'lucide-vue-next'

// Components
import app_frame from '@/components/Layout/appFrame.vue'
import AlphaHelixIcon from '@/components/Layout/AlphaHelixIcon.vue'
import FileUploader from '@/components/common/fileUploader.vue'
import ResourceSort from '@/components/common/ResourceSort.vue'
import ResourceActions from '@/components/datacenter/ResourceActions.vue'
import Protein3dMolstar from '@/components/molecule/protein3d_molstar.vue'
import MoleculePreview from '@/components/common/MoleculePreview.vue'
import { getFirstMoleculeInput } from '@/utils/rdkit'
import { inspectDelimitedText, parseDelimitedText, type DelimitedTextIssue } from '@/utils/delimitedText'

// UI Components
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Checkbox } from '@/components/ui/checkbox'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from '@/components/ui/alert-dialog'
import { toast } from '@/components/ui/toast/use-toast'
// APIs
import { renameBackendDataset, deleteBackendDataset } from '@/api/genovaBackend'
import { filenameByteLength, MAX_FILENAME_BYTES } from '@/utils/uploadFileCheck'


const { t } = useI18n()
const route = useRoute()
const router = useRouter()

// Tab state
const activeTab = computed(() => route.query.tab === 'builtin' ? 'builtin' : 'mydata')
// An unknown tab or parameter is removed from the address bar, which shows the default tab.
useQueryCleanup(route, router, { tab: value => ['mydata', 'builtin'].includes(value), dataset_id: nonEmptyQueryValue })

// Tabs configuration
const tabs = [
  {
    value: 'mydata',
    label: 'data.我的数据',
    icon: FolderHeart,
    disabled: false
  },
  {
    value: 'builtin',
    label: 'data.内置数据库',
    icon: Server,
    disabled: false
  }
]

const updateTabUrl = (tabValue: string) => {
  router.push({ query: { ...route.query, tab: tabValue } })
}

const builtinDatasets = ref<any[]>([])
const resourceSort = ref<'time' | 'name'>('time')
const builtinSort = ref<'time' | 'name'>('time')
const sortedBuiltinDatasets = computed(() => [...builtinDatasets.value].sort((a, b) => builtinSort.value === 'name' ? a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' }) : b.created_at.localeCompare(a.created_at)))
const referenceModeKeys: Record<string, string> = { ligand: 'ligand', residues: 'residueMode', coordinates: 'coordinates' }
const builtinLoaded = ref(false)
const dataLoaded = ref(false)
const builtinRefreshing = ref(false)
const isRefreshing = ref(false)
const builtinError = ref('')
const dataError = ref('')
let dataRequest = 0, builtinRequest = 0

// State
const isLoading = ref(false)
const dataList = ref<any[]>([])
const selectedItems = ref<string[]>([])
const viewMode = ref<'grid' | 'list'>('list')
const searchQuery = ref('')
const fileTypeFilter = ref('all')
type ResourceCategory = 'raw' | 'prepared' | 'ligand' | 'other' | 'all'
const resourceCategory = ref<ResourceCategory>('all')
const resourceCategories: Array<{ value: ResourceCategory; label: string }> = [
  { value: 'all', label: 'data.全部' },
  { value: 'raw', label: 'platform.rawStructures' },
  { value: 'prepared', label: 'platform.preparedStructure' },
  { value: 'ligand', label: 'platform.ligandFiles' },
  { value: 'other', label: 'platform.otherFiles' },
]
const preparedFileRoles = new Set(['prepared_pocket_pdb', 'prepared_complex', 'effective_receptor', 'context_receptor', 'surfgen_protein_pdb', 'ecloudgen_protein_pdb', 'delete_protein_pdb'])
function categoryOf(item: any): Exclude<ResourceCategory, 'all'> {
  if (['prepared_receptor', 'protein_context'].includes(item.kind)) return 'prepared'
  const structures = (item.files || []).filter((file: any) => /\.(pdb|ent|cif|mmcif)$/i.test(file.original_filename))
  if (structures.length) return structures.every((file: any) => preparedFileRoles.has(file.file_role)) ? 'prepared' : 'raw'
  return (item.files || []).some((file: any) => /\.(sdf|mol|mol2)$/i.test(file.original_filename)) ? 'ligand' : 'other'
}
const categoryCounts = computed(() => {
  const counts = { raw: 0, prepared: 0, ligand: 0, other: 0, all: dataList.value.length }
  for (const item of dataList.value) counts[categoryOf(item)]++
  return counts
})
watch(resourceCategory, () => { fileTypeFilter.value = 'all'; selectedItems.value = [] })

// Dialog states
const showUploadDialog = ref(false)
const showPreviewDialog = ref(false)
const showRenameDialog = ref(false)
const showDeleteDialog = ref(false)
// Set from the first confirm click until the delete requests finish, so repeated clicks send nothing.
const deleting = ref(false)
let confirmedTarget: unknown = null

// Delete confirmation
const deleteTarget = ref<{
  type: 'single' | 'batch'
  item?: any
}>({
  type: 'single'
})

// Preview data
const previewResource = ref<any>(null)
const previewLoading = ref(false)
const previewNotice = ref('')
const previewData = ref<{
  file_id?: string
  dataset_id: string
  name: string
  smilesOptions: Array<{ value: string; label: string }>
  fileUrl?: string
  textContent?: string
  moleculeInput?: string
  contextDetails?: Record<string, string>
  preparedReceptor?: Record<string, any>
  context?: Record<string, any>
  resourceFiles?: any[]
}>({
  dataset_id: '',
  name: '',
  smilesOptions: [],
  fileUrl: '',
  textContent: '',
  moleculeInput: ''
})

const proteinViewerRef = ref<any>(null)
const isDelimitedFile = (name: string) => /\.(csv|tsv)$/i.test(name)
const csvPage = ref(1)
const selectedCsvRow = ref<number | null>(null)
const csvTable = computed((): { headers: string[]; rows: string[][]; error: boolean; issue: DelimitedTextIssue | null; warnings: DelimitedTextIssue[] } => {
  if (!isDelimitedFile(previewData.value.name)) return { headers: [], rows: [], error: false, issue: null, warnings: [] }
  const text = previewData.value.textContent || '', delimiter = /\.tsv$/i.test(previewData.value.name) ? '\t' : ','
  try {
    const table = parseDelimitedText(text, delimiter)
    // Broken quoting is reported with its line instead of showing a table whose lines were merged.
    const { error, warnings } = inspectDelimitedText(text, delimiter, table)
    if (error) return { headers: [], rows: [], error: true, issue: error, warnings: [] }
    return { ...table, error: false, issue: null, warnings }
  } catch {
    return { headers: [], rows: [], error: true, issue: inspectDelimitedText(text, delimiter).error, warnings: [] }
  }
})
const tableIssueText = (issue: DelimitedTextIssue) => translate(`platform.tableIssues.${issue.kind}`, { line: issue.line ?? 0, count: issue.count ?? 0 })
const csvSmilesColumn = computed(() => csvTable.value.headers.findIndex(header => ['smiles', 'smiles_canonical', 'gen_smiles'].includes(header.trim().toLowerCase())))
const csvPages = computed(() => Math.max(1, Math.ceil(csvTable.value.rows.length / 50)))
const csvPageRows = computed(() => csvTable.value.rows.slice((csvPage.value - 1) * 50, csvPage.value * 50))
const selectedCsvInput = computed(() => selectedCsvRow.value === null ? '' : (csvTable.value.rows[selectedCsvRow.value]?.[csvSmilesColumn.value] || '').trim())
watch(() => [previewData.value.dataset_id, previewData.value.file_id, previewData.value.textContent], () => {
  csvPage.value = 1
  selectedCsvRow.value = null
})

// Rename form
const renameForm = ref({
  datasetId: '',
  fileId: '',
  newName: '',
  extension: ''
})

// Computed
const filteredDataList = computed(() => {
  let filtered = resourceCategory.value === 'all' ? dataList.value : dataList.value.filter(item => categoryOf(item) === resourceCategory.value)
  
  // Search filter
  if (searchQuery.value.trim()) {
    const query = searchQuery.value.trim().toLowerCase()
    filtered = filtered.filter(item => 
      [resourceName(item), item.name, ...(item.files || []).map((file: any) => file.original_filename)].some(name => name.toLowerCase().includes(query))
    )
  }
  
  // File type filter
  if (fileTypeFilter.value !== 'all') {
    filtered = filtered.filter(item => {
      if (fileTypeFilter.value === 'protein_context') return item.kind === 'protein_context'
      if (fileTypeFilter.value === 'prepared_receptor') return categoryOf(item) === 'prepared' && item.kind !== 'protein_context'
      if (categoryOf(item) === 'prepared') return false
      return (item.files || []).some((file: any) => {
      const ext = getFileExtension(file.original_filename).toLowerCase()
      if (fileTypeFilter.value === 'csv') {
        return ['csv', 'tsv', 'txt'].includes(ext)
      }
      if (fileTypeFilter.value === 'pdb') {
        return ['pdb', 'ent'].includes(ext)
      }
      if (fileTypeFilter.value === 'cif') {
        return ['cif', 'mmcif'].includes(ext)
      }
      return ext === fileTypeFilter.value
      })
    })
  }
  
  if (resourceSort.value === 'name') filtered = [...filtered].sort((a, b) => resourceName(a).localeCompare(resourceName(b), undefined, { numeric: true, sensitivity: 'base' }))
  return filtered
})
const hiddenSelectedCount = computed(() => {
  const visible = new Set(filteredDataList.value.map(item => item.dataset_id))
  return selectedItems.value.filter(id => !visible.has(id)).length
})

// 按时间分组的文件列表
const groupedDataList = computed(() => {
  if (resourceSort.value === 'name') return filteredDataList.value.length ? [{ label: 'data.全部', items: filteredDataList.value }] : []
  const now = new Date()
  const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const weekAgo = new Date(now.getTime() - 7 * 24 * 60 * 60 * 1000)
  const monthAgo = new Date(now.getTime() - 30 * 24 * 60 * 60 * 1000)
  
  const groups = {
    today: { label: 'data.今日', items: [] as any[] },
    week: { label: 'data.最近一周', items: [] as any[] },
    month: { label: 'data.最近一月', items: [] as any[] },
    older: { label: 'data.更久', items: [] as any[] }
  }
  
  filteredDataList.value.forEach(item => {
    const itemDate = new Date(item.created_at)
    
    if (itemDate >= todayStart) {
      groups.today.items.push(item)
    } else if (itemDate >= weekAgo) {
      groups.week.items.push(item)
    } else if (itemDate >= monthAgo) {
      groups.month.items.push(item)
    } else {
      groups.older.items.push(item)
    }
  })
  
  // 只返回有内容的分组
  return Object.values(groups).filter(group => group.items.length > 0)
})

function resourceName(item: any): string {
  return item?.resource_name || item?.name || '—'
}

function resourceType(item: any): string {
  if (item.kind === 'protein_context') return t('platform.proteinContextLabel')
  if (item.kind === 'prepared_receptor') return t('platform.preparedStructure')
  const extensions = [...new Set<string>((item.files || []).map((file: BackendDatasetFile) => getFileExtension(file.original_filename).toUpperCase()))]
  return extensions.join(' / ') || getFileExtension(item.file_name || item.name).toUpperCase() || '—'
}

// A resource stays one row when an individual file is previewed or downloaded.
function resourceFileItem(item: any, file: BackendDatasetFile) {
  return {
    ...item, file_id: file.id, file_name: file.original_filename, file_size: file.size_bytes,
    name: item.kind === 'prepared_receptor' ? item.name : file.original_filename,
  }
}

function selectPreviewFile(fileId: string) {
  const file = previewResource.value?.files?.find((file: BackendDatasetFile) => file.id === fileId)
  if (file) void openDataPreview(resourceFileItem(previewResource.value, file))
}

const loadDataList = async (invalidate = false) => {
  const identity = datacenterIdentity.value
  const request = ++dataRequest
  const queryKey = ['datacenter', ...identity, 'mydata', 'summary']
  const cached = queryClient.getQueryData<any[]>(queryKey)
  if (cached) {
    dataList.value = cached.map(item => ({ ...item }))
    dataLoaded.value = true
  }
  isLoading.value = !dataLoaded.value
  isRefreshing.value = true
  dataError.value = ''
  try {
    if (invalidate) {
      await queryClient.cancelQueries({ queryKey, exact: true })
      await queryClient.invalidateQueries({ queryKey, exact: true, refetchType: 'none' })
    }
    if (request !== dataRequest || identity !== datacenterIdentity.value) return
    const datasets = await queryClient.fetchQuery({
      queryKey, staleTime: 0, gcTime: 60_000, retry: false,
      queryFn: async ({ signal }) => (await listAllBackendDatasets({ summary: true, signal })).map((item: any) => {
        const resource = ['protein_context', 'prepared_receptor'].includes(item.kind)
        const allFiles: BackendDatasetFile[] = item.files || []
        const files = allFiles.filter((file: BackendDatasetFile) => item.kind === 'prepared_receptor'
          ? ['prepared_complex', 'context_receptor'].includes(file.file_role)
          : item.kind === 'protein_context' ? file.file_role === 'effective_receptor' : true)
        const identity = item.kind === 'prepared_receptor' ? item.meta?.artifacts?.prepared_complex
          : item.meta?.artifacts?.effective_receptor
        const file = files.find((file: any) => file.id === identity?.file_id)
          || files.find((file: any) => file.file_role === 'source_structure') || files[0]
        return { ...item, files, dataset_id: item.id, file_id: file?.id, file_name: file?.original_filename, file_size: file?.size_bytes,
          resource_name: resource || allFiles.length > 1 ? item.name : file?.original_filename || item.name,
          resource_file_count: allFiles.length, resource_size: allFiles.reduce((sum, file) => sum + file.size_bytes, 0),
          name: resource ? item.name : file?.original_filename || item.name }
      }),
    })
    if (request !== dataRequest || identity !== datacenterIdentity.value) return
    dataList.value = datasets.map(item => ({ ...item }))
    dataLoaded.value = true
  } catch (error: any) {
    if (request !== dataRequest || identity !== datacenterIdentity.value || isCancelledError(error)) return
    dataError.value = `${t('data.加载失败')}: ${displayErrorMessage(error, translate('platform.unknownError'))}`
  } finally {
    if (request === dataRequest && identity === datacenterIdentity.value) {
      isLoading.value = false
      isRefreshing.value = false
    }
  }
}

const loadBuiltinDatasets = async () => {
  const identity = datacenterIdentity.value
  const request = ++builtinRequest
  const queryKey = ['datacenter', ...identity, 'builtin', 'summary']
  const cached = queryClient.getQueryData<any[]>(queryKey)
  if (cached) {
    builtinDatasets.value = cached.map(item => ({ ...item }))
    builtinLoaded.value = true
  }
  builtinRefreshing.value = true
  builtinError.value = ''
  try {
    const datasets = await queryClient.fetchQuery({
      queryKey, staleTime: 0, gcTime: 60_000, retry: false,
      queryFn: async ({ signal }) => {
        const res = await listBuiltinBackendDatasets({ summary: true, signal })
        return res.data.map((item: any) => ({
          ...item, dataset_id: item.id, file_id: item.files?.[0]?.id,
          name: item.files?.[0]?.original_filename || item.name,
          file_size: item.files?.[0]?.size_bytes,
        }))
      },
    })
    if (request !== builtinRequest || identity !== datacenterIdentity.value) return
    builtinDatasets.value = datasets.map(item => ({ ...item }))
    builtinLoaded.value = true
  } catch (error: any) {
    if (request !== builtinRequest || identity !== datacenterIdentity.value || isCancelledError(error)) return
    builtinError.value = `${t('data.加载失败')}: ${displayErrorMessage(error, translate('platform.unknownError'))}`
  } finally {
    if (request === builtinRequest && identity === datacenterIdentity.value) builtinRefreshing.value = false
  }
}

const getFileIcon = (fileName: string) => {
  const ext = getFileExtension(fileName).toLowerCase()
  switch (ext) {
    case 'csv':
    case 'tsv':
    case 'xls':
    case 'xlsx': return FileSpreadsheet
    case 'txt':
    case 'md':
    case 'log': return FileText
    case 'pdf': return FileType2
    case 'json': return FileJson
    case 'xml':
    case 'yaml':
    case 'yml': return FileCode
    case 'png':
    case 'jpg':
    case 'jpeg':
    case 'gif':
    case 'svg':
    case 'webp': return FileImage
    case 'zip':
    case 'gz':
    case 'tar': return FileArchive
    case 'sdf':
    case 'mol':
    case 'mol2': return Atom
    case 'pdb':
    case 'ent':
    case 'cif':
    case 'mmcif': return AlphaHelixIcon
    default: return File
  }
}

const getResourceIcon = (item: any) => {
  if (item.kind === 'protein_context') return Layers3
  if (item.kind === 'prepared_receptor') return FileBox
  if ((item.resource_file_count ?? item.files?.length ?? 0) > 1) return Files
  return getFileIcon(item.file_name || item.name)
}

const getFileExtension = (fileName: string) => {
  return fileName.split('.').pop() || ''
}

const getBaseName = (fileName: string) => {
  const parts = fileName.split('.')
  return parts.length > 1 ? parts.slice(0, -1).join('.') : fileName
}

const formatDate = (dateString: string) => {
  if (!dateString) return '-'
  try {
    return new Date(dateString).toLocaleDateString(i18n.global.locale.value)
  } catch {
    return '-'
  }
}

const formatFileSize = (bytes: number) => {
  if (!bytes) return '-'
  const sizes = ['B', 'KB', 'MB', 'GB']
  const i = Math.floor(Math.log(bytes) / Math.log(1024))
  return Math.round(bytes / Math.pow(1024, i) * 100) / 100 + ' ' + sizes[i]
}

const getSourceDisplay = (source: any) => {
  if (!source) return '-'
  if (typeof source === 'string') return source
  if (source.module) {
    const moduleMap: { [key: string]: string } = {
      'rescoring': t('data.重打分'),
      'docking': t('data.分子对接'),
      'admet': t('data.ADMET预测'),
      'ligand_prep': t('data.配体准备'),
      'qsar': t('data.QSAR建模'),
      'qsar_application': t('data.QSAR应用'),
      'spectrum_ai': t('data.光谱AI'),
      'datacenter': t('data.数据中心')
    }
    return moduleMap[source.module] || source.module
  }
  return t('data.未知来源')
}

const isPdf = (fileName: string) => {
  const ext = getFileExtension(fileName).toLowerCase()
  return ext === 'pdf'
}

const isPdb = (fileName: string) => {
  const ext = getFileExtension(fileName).toLowerCase()
  return ['pdb', 'ent'].includes(ext)
}

const isCif = (fileName: string) => {
  const ext = getFileExtension(fileName).toLowerCase()
  return ['cif', 'mmcif'].includes(ext)
}

const isStructure = (fileName: string) => {
  return isPdb(fileName) || isCif(fileName)
}

const isImage = (fileName: string) => {
  const ext = getFileExtension(fileName).toLowerCase()
  return ['png', 'jpg', 'jpeg'].includes(ext)
}

const isSpecialFile = (fileName: string) => {
  return isPdf(fileName) || isStructure(fileName) || isImage(fileName)
}

const toggleSelection = (itemId: string, checked: boolean) => {
  if (checked) {
    selectedItems.value.push(itemId)
  } else {
    const index = selectedItems.value.indexOf(itemId)
    if (index > -1) {
      selectedItems.value.splice(index, 1)
    }
  }
}

function artifactLabel(file: any): string {
  const match = /^(surfgen|delete|ecloudgen|epso)_(.+)$/.exec(file.file_role)
  const role = match?.[2] || file.file_role
  const labels: Record<string, string> = {
    prepared_complex: 'preparedComplex', context_receptor: 'apoReceptor', protein_pdb: 'apoReceptor',
    reference_ligand: 'referenceLigand', report: 'report', atom_map: 'artifactMapping',
    context_receptor_map: 'artifactMapping', 'model_receptor_map.json': 'artifactMapping',
    component_manifest: 'artifactManifest', cache: 'artifactCache', input_features: 'artifactFeatures',
  }
  const label = labels[role] ? t(`platform.${labels[role]}`) : file.original_filename
  return match ? `${match[1]}: ${label}` : label
}

function contextDetails(item: any, prepared?: any, source?: any): Record<string, string> {
  const meta = item.meta || {}
  prepared ||= dataList.value.find(row => row.dataset_id === meta.prepared_receptor_id)
  const identity = prepared?.meta?.source
  source ||= [...dataList.value, ...builtinDatasets.value].find(row => row.dataset_id === identity?.dataset_id || row.id === identity?.dataset_id)
  const box = meta.site?.box
  const mode = ({ source_components: 'ligand', prepared_residues: 'residues', coordinates: 'coordinates' } as Record<string, string>)[meta.site?.anchor?.kind]
  const details: Record<string, string> = {
    [t('platform.sourceLabel')]: source?.files?.find((file: any) => file.id === identity?.file_id)?.original_filename || meta.source_filename || '—',
  }
  details[t('platform.preparedStructure')] = prepared?.name || meta.prepared_receptor_id
  details[t('platform.mode')] = mode ? t('platform.' + referenceModeKeys[mode]) : '—'
  details[t('platform.centerCoordinatesAngstrom')] = box?.center ? box.center.map((value: number) => Number(value).toFixed(3)).join(', ') : '—'
  details[t('platform.size')] = box?.size ? box.size.map((value: number) => Number(value).toFixed(3)).join(' × ') + ' Å' : '—'
  details[t('platform.referenceLigand')] = meta.generation_reference ? t('platform.boundReference') : t('platform.noReference')
  return details
}

let previewRequest = 0
watch([proteinViewerRef, () => previewData.value.textContent, () => previewData.value.context], async ([viewer, content, context]) => {
  if (!viewer || !showPreviewDialog.value || !isStructure(previewData.value.name) || !context && !content) return
  const request = previewRequest
  try {
    if (context) await viewer.loadContext(context, previewData.value.preparedReceptor)
    else await viewer.loadStructure(content, isCif(previewData.value.name) ? 'mmcif' : 'pdb', false, true)
  } catch (error: any) {
    if (request !== previewRequest) return
    toast({ title: t('data.加载预览失败'), description: requestErrorMessage(error, translate('platform.previewErrors.content')), variant: 'destructive' })
  }
}, { flush: 'post' })
// Already-rendered previews keep showing after revoke; this only releases the Blob.
const releasePreviewUrl = () => { if (previewData.value.fileUrl) URL.revokeObjectURL(previewData.value.fileUrl) }
watch(showPreviewDialog, open => { if (!open) { previewRequest++; previewLoading.value = false; releasePreviewUrl() } })
// Leaving the page also invalidates an unfinished download, so a late response creates no Blob URL.
onBeforeUnmount(() => { dataRequest++; builtinRequest++; previewRequest++; releasePreviewUrl() })
const openDataPreview = async (item: any) => {
  const requestId = ++previewRequest
  previewResource.value = item
  previewLoading.value = true
  previewNotice.value = ''
  try {
    releasePreviewUrl()
    previewData.value = {
      dataset_id: item.dataset_id,
      file_id: item.file_id,
      name: item.kind === 'protein_context' ? `${item.name}.pdb` : item.kind === 'prepared_receptor' ? `${item.name}.${getFileExtension(item.file_name)}` : item.name,
      smilesOptions: [],
      fileUrl: '',
      textContent: '',
      moleculeInput: '',
    }
    showPreviewDialog.value = true
    if (item.kind === 'protein_context') {
      await nextTick()
      if (requestId !== previewRequest) return
      const dataset = (await getBackendDataset(item.dataset_id)).data
      const prepared = (await getBackendDataset(dataset.meta.prepared_receptor_id)).data
      const sourceId = prepared?.meta?.source?.dataset_id
      const source = sourceId ? (await getBackendDataset(sourceId)).data : undefined
      if (requestId !== previewRequest) return
      previewData.value.resourceFiles = [...prepared.files, ...dataset.files].map(file => ({ ...file, dataset_id: prepared.files.includes(file) ? prepared.id : dataset.id }))
      previewData.value.preparedReceptor = prepared.meta
      previewData.value.contextDetails = contextDetails(dataset, prepared, source)
      previewData.value.context = { ...dataset.meta, id: dataset.id, name: dataset.name }
      return
    }
    if (item.kind === 'prepared_receptor') {
      const dataset = (await getBackendDataset(item.dataset_id)).data
      if (requestId !== previewRequest) return
      previewData.value.resourceFiles = dataset.files.map(file => ({ ...file, dataset_id: dataset.id }))
    }
    const size = item.files?.find((file: any) => file.id === item.file_id)?.size_bytes ?? item.file_size
    // The preview reads the whole file into the browser; large files are downloaded instead.
    if (size > 20 * 1024 * 1024) {
      previewNotice.value = t('data.预览文件过大')
      return
    }
    const res = await downloadBackendDataset(item.dataset_id, item.file_id)
    if (requestId !== previewRequest) return
    const blob = res.data as Blob

    if (isPdf(previewData.value.name) || isImage(previewData.value.name)) {
      previewData.value.fileUrl = URL.createObjectURL(blob)
      return
    }

    const text = await blob.text()
    if (requestId !== previewRequest) return
    previewData.value.textContent = text
    previewData.value.moleculeInput = isDelimitedFile(previewData.value.name) || isStructure(previewData.value.name) ? '' : getFirstMoleculeInput(previewData.value.textContent, previewData.value.name)

  } catch (error: any) {
    if (requestId !== previewRequest) return
    console.error('Failed to load preview data:', error)
    // The file was removed elsewhere: say so and drop it from the list.
    if (isNotFoundError(error)) {
      showPreviewDialog.value = false
      toast({ title: translate('platform.previewErrors.fileGone'), variant: 'destructive' })
      void loadDataList(true)
      return
    }
    previewNotice.value = requestErrorMessage(error, translate('platform.previewErrors.load'))
  } finally {
    if (requestId === previewRequest) previewLoading.value = false
  }
}

const openContext = (item: any, path: string) => router.push({
  path,
  query: { protein_context_id: item.dataset_id },
})

const editContext = (item: any) => router.push({
  path: '/protein-preparation',
  query: { context_id: item.dataset_id },
})

const openRenameDialog = (item: any) => {
  // Protein contexts have a plain name; files keep their extension.
  const fileId = item.kind === 'protein_context' ? '' : item.file_id || ''
  const name = fileId ? item.file_name || item.name : item.name
  const dot = fileId ? name.lastIndexOf('.') : -1
  renameForm.value = {
    datasetId: item.dataset_id,
    fileId,
    newName: dot > 0 ? name.slice(0, dot) : name,
    extension: dot > 0 ? name.slice(dot + 1) : ''
  }
  showRenameDialog.value = true
}

const renameName = computed(() => {
  const { extension, newName } = renameForm.value
  return newName.trim() + (extension ? '.' + extension : '')
})
const renameFilenameBytes = computed(() => filenameByteLength(renameName.value))
const renameNameTooLong = computed(() => renameForm.value.fileId
  ? renameFilenameBytes.value > MAX_FILENAME_BYTES
  : nameTooLong(renameForm.value.newName))

const confirmRename = async () => {
  if (!renameForm.value.newName.trim() || renameNameTooLong.value) return
  try {
    const { datasetId, fileId } = renameForm.value
    await renameBackendDataset(datasetId, {
      name: renameName.value,
      ...(fileId ? { file_id: fileId } : {})
    })
    
    toast({
      title: t('data.重命名成功'),
      variant: 'default'
    })
    
    showRenameDialog.value = false
    void loadDataList(true)
  } catch (error: any) {
    console.error('Rename failed:', error)
    toast({
      title: t('data.重命名失败'),
      description: requestErrorMessage(error),
      variant: 'destructive'
    })
  }
}

const downloadFile = async (item: any) => {
  try {
    const identity = (item.kind === 'protein_context' ? item.meta : item.context)?.artifacts.effective_receptor
    const datasetId = identity?.dataset_id || item.dataset_id
    const fileId = identity?.file_id || item.file_id
    const filename = identity
      ? (await getBackendDataset(datasetId)).data.files.find(file => file.id === fileId)!.original_filename
      : item.file_name || item.name
    const res = await downloadBackendDataset(datasetId, fileId)
    const url = URL.createObjectURL(res.data)
    const link = document.createElement('a')
    link.href = url
    link.download = identity || item.kind === 'prepared_receptor' ? `${item.context?.name || item.name}.${getFileExtension(filename)}` : item.name
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(url)
  } catch (error: any) {
    console.error('Download failed:', error)
    toast({
      title: t('data.下载失败'),
      description: requestErrorMessage(error),
      variant: 'destructive'
    })
  }
}

const confirmDeleteSingle = (item: any) => {
  deleteTarget.value = {
    type: 'single',
    item
  }
  showDeleteDialog.value = true
}

const confirmBatchDelete = () => {
  if (selectedItems.value.length === 0) {
    toast({
      title: t('data.请先选择数据'),
      variant: 'destructive'
    })
    return
  }
  
  deleteTarget.value = {
    type: 'batch'
  }
  showDeleteDialog.value = true
}

const handleDeleteConfirm = async () => {
  // One confirmation per opened dialog: clicks that land while it closes are ignored even after the request finished.
  if (deleting.value || confirmedTarget === deleteTarget.value) return
  confirmedTarget = deleteTarget.value
  deleting.value = true
  showDeleteDialog.value = false
  try {
    if (deleteTarget.value.type === 'single' && deleteTarget.value.item) {
      await deleteSingleItem(deleteTarget.value.item.dataset_id)
    } else if (deleteTarget.value.type === 'batch') {
      await batchDelete()
    }
  } finally {
    deleting.value = false
  }
}

// Deleting is idempotent: data that is already gone counts as deleted.
const deleteDataset = async (datasetId: string) => {
  try {
    await deleteBackendDataset(datasetId)
  } catch (error) {
    if (!isNotFoundError(error)) throw error
  }
}

const deleteSingleItem = async (datasetId: string) => {
  try {
    await deleteDataset(datasetId)
    toast({
      title: t('data.删除成功'),
      variant: 'default'
    })
    void loadDataList(true)
  } catch (error: any) {
    console.error('Delete failed:', error)
    toast({
      title: t('data.删除失败'),
      description: inUseMessage(error) || requestErrorMessage(error),
      variant: 'destructive'
    })
  }
}

const inUseMessage = (error: any) => {
  const detail = error?.response?.data?.detail
  return ['DATASET_IN_USE_BY_AGENT', 'DATASET_IN_USE_BY_CONTEXT', 'DATASET_IN_USE_BY_JOB'].includes(detail) ? t(`data.${detail}`) : ''
}

const batchDelete = async () => {
  try {
    const ids = [...selectedItems.value]
    const outcomes: PromiseSettledResult<void>[] = []
    // At most four requests at a time, so a large selection does not flood the server.
    for (let i = 0; i < ids.length; i += 4) outcomes.push(...await Promise.allSettled(ids.slice(i, i + 4).map(deleteDataset)))
    const failure = outcomes.find(outcome => outcome.status === 'rejected')
    if (failure) throw failure.reason
    
    selectedItems.value = []
    toast({
      title: t('data.批量删除成功'),
      variant: 'default'
    })
    void loadDataList(true)
  } catch (error: any) {
    console.error('Batch delete failed:', error)
    toast({
      title: t('data.部分数据删除失败'),
      description: inUseMessage(error) || requestErrorMessage(error),
      variant: 'destructive'
    })
    void loadDataList(true)
  }
}

const handleUploadComplete = ({ uploaded, failed, canceled }: { uploaded: number; failed: number; canceled?: boolean }) => {
  if (canceled) toast({ title: translate('platform.uploadCancel.done'), description: uploaded ? translate('platform.uploadCancel.partial', { count: uploaded }) : undefined })
  if (uploaded) {
    if (!canceled) toast({ title: t('result.上传成功'), variant: 'default' })
    void loadDataList(true)
  }
  if (!failed) showUploadDialog.value = false
}

const handleUploadError = (error: string) => {
  toast({
    title: t('common.上传失败'),
    description: error,
    variant: 'destructive'
  })
}

watch([() => route.query.dataset_id, dataLoaded], ([id, loaded]) => {
  if (!id || !loaded) return
  const item = dataList.value.find(row => row.dataset_id === String(id))
  if (item) void openDataPreview(item)
}, { immediate: true })

// Lifecycle
watch([datacenterIdentity, activeTab], ([identity, tab], previous) => {
  if (previous && identity !== previous[0]) {
    dataRequest++; builtinRequest++; previewRequest++
    dataList.value = []; builtinDatasets.value = []; selectedItems.value = []
    dataLoaded.value = false; builtinLoaded.value = false
    isLoading.value = false; isRefreshing.value = false; builtinRefreshing.value = false
    dataError.value = ''; builtinError.value = ''
    releasePreviewUrl()
    previewResource.value = null; previewLoading.value = false; previewNotice.value = ''
    previewData.value = { dataset_id: '', name: '', smilesOptions: [] }
    showPreviewDialog.value = false; showRenameDialog.value = false; showDeleteDialog.value = false; showUploadDialog.value = false
  }
  if (!identity[0]) return
  if (tab === 'builtin') void loadBuiltinDatasets()
  else void loadDataList()
}, { immediate: true })

</script>

<style scoped>
.resource-page { padding: 18px 24px 32px; }
.resource-source-tabs { display: flex; align-items: center; gap: 4px; padding-bottom: 10px; border-bottom: 0.5px solid var(--border-default); }
.resource-source-tab { display: inline-flex; min-height: 36px; align-items: center; gap: 8px; padding: 0 12px; border-radius: 6px; color: var(--text-secondary); font-size: 14px; font-weight: 500; }
.resource-source-tab:hover, .resource-category:hover { background: var(--surface-secondary); color: var(--action-primary); }
.resource-source-tab[aria-pressed="true"], .resource-category[aria-pressed="true"] { background: var(--selection-bg); color: var(--action-primary); font-weight: 600; }
.resource-source-tab:focus-visible, .resource-category:focus-visible, .resource-name:focus-visible, .resource-card:focus-visible, .resource-card-body:focus-visible { outline: 2px solid var(--action-primary); outline-offset: 2px; }
.resource-category-row, .resource-filter-row { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; padding: 10px 12px; }
.resource-category-row { justify-content: space-between; border-bottom: 0.5px solid var(--border-default); }
.resource-categories { display: flex; min-width: 0; flex-wrap: wrap; align-items: center; gap: 4px; }
.resource-category { display: inline-flex; min-height: 32px; align-items: center; gap: 7px; padding: 0 10px; border-radius: 6px; color: var(--text-secondary); font-size: 14px; }
.resource-category-count { font-size: 12px; font-weight: 400; font-variant-numeric: tabular-nums; color: var(--text-secondary); }
.resource-category[aria-pressed="true"] .resource-category-count { color: var(--action-secondary-text); }
.resource-search { flex: 0 1 310px; min-width: 200px; }
.resource-view-switch { display: inline-flex; height: 36px; flex-shrink: 0; align-items: center; gap: 2px; padding: 2px; border: 0.5px solid var(--border-default); border-radius: 6px; background: var(--surface-secondary); }
.resource-view-switch .resource-view-option { width: 30px; height: 30px; border-radius: 4px; color: var(--text-secondary); }
.resource-view-switch .resource-view-option[aria-pressed="true"] { background: var(--selection-bg); color: var(--action-primary); }
.resource-table { min-width: 840px; table-layout: fixed; }
.resource-table td { height: 52px; padding-block: 8px; }
.resource-table td:first-child, .resource-table th:first-child { padding-inline: 13px; }
.resource-table th:nth-child(2) { padding-left: 44px; }
.resource-table .status-badge { padding: 2px 6px; }
.resource-group td { height: auto; padding-block: 6px; background: var(--surface-secondary); font-size: 12px; font-weight: 600; color: var(--text-secondary); }
.resource-group-heading { margin-bottom: 8px; font-size: 12px; font-weight: 600; color: var(--text-secondary); }
.resource-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.resource-card { display: flex; min-width: 0; flex-direction: column; gap: 12px; padding: 16px; border: 0.5px solid var(--border-default); border-radius: 8px; background: var(--surface); transition: border-color 250ms ease-out, background-color 250ms ease-out; }
.resource-card:hover { border-color: var(--border-emphasis); }
.resource-card-selected { border-color: var(--action-primary); background: var(--selection-bg); }
.resource-icon { display: inline-flex; width: 36px; height: 36px; flex-shrink: 0; align-items: center; justify-content: center; border-radius: 6px; background: var(--action-secondary-bg); color: var(--action-secondary-text); }
.resource-name { display: block; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--action-primary); font-size: 14px; font-weight: 600; text-align: left; }
.resource-name:hover, .resource-card-body:hover .resource-name { text-decoration: underline; text-underline-offset: 3px; }
.builtin-card { min-height: 142px; text-align: left; }
.builtin-description { display: -webkit-box; overflow: hidden; -webkit-line-clamp: 3; -webkit-box-orient: vertical; color: var(--text-secondary); font-size: 14px; line-height: 1.55; }
.personal-card { gap: 10px; }
.resource-card-body { display: block; }
@media (max-width: 1279px) { .resource-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
</style>

<route lang="yaml">
meta:
  layout: blank
</route>
