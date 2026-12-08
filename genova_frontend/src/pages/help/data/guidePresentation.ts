import type { HelpCatalog, HelpLanguage, HelpText } from '@/api/help'

type GuideSection = [title: string, items: string[]]

function uiGuide(title: string, summary: string, action: string, sections: GuideSection[]): HelpText {
  return {
    title, summary, action, details: '', guidance: '', range: '',
    sections: sections.map(([title, items]) => ({ title, items, ordered: false })),
  }
}

// The independent frontend shares a backend with the current deployment.
// Keep UI-specific corrections here; do not replace the backend's model specifications or knowledge source.
const currentUiGuides: Record<string, {
  route: string
  related: string[]
  translations: Record<HelpLanguage, HelpText>
}> = {
  'workflow-overview': {
    route: '/dashboard', related: ['assistant-workflow', 'datasets-workflow', 'tasks-results'],
    translations: {
      'zh-CN': uiGuide('平台使用概览', '工作台提供常用入口，各功能页面也可从左侧导航直接打开。', '打开工作台', [
        ['主要入口', [
          '工作台：查看待我处理事项、任务状态及最近结构与数据。',
          '设计工具与智能体助手：从左侧功能导航进入对应页面。',
          '任务与结果、数据资源：查看和管理已有记录及文件。',
          '设置：查看账户信息和智能体配置。',
        ]],
        ['查阅指南', ['主要功能页面的页首提供对应的使用指南入口。也可通过指南顶部的分类或搜索查找所需说明。']],
      ]),
      'en-US': uiGuide('Platform overview', 'Use Dashboard for common actions, or open individual pages directly from the sidebar.', 'Open Dashboard', [
        ['Main entry points', [
          'Dashboard: review items needing attention, task status, and recent structures and data.',
          'Design tools and Agent Assistant: open the corresponding page from the sidebar.',
          'Tasks & Results and Data Resources: view and manage existing records and files.',
          'Settings: view account information and assistant configuration.',
        ]],
        ['Reading the guide', ['The main feature pages link to their corresponding guides from the page header. The categories and search at the top of the User guide help you find other articles.']],
      ]),
    },
  },
  'assistant-workflow': {
    route: '/agent', related: ['workflow-overview', 'datasets-workflow', 'tasks-results'],
    translations: {
      'zh-CN': uiGuide('智能体助手操作说明', '通过对话界面提出问题，查看回复和相关任务记录。', '打开智能体助手', [
        ['配置与对话', [
          '语言模型的配置位于页首的“LLM 配置”，也可在设置页查看。配置是否可用以界面提示为准。',
          '在“会话列表”中选择“新会话”或打开已有会话。附件按需通过输入区的“添加”选择。',
          '“发送”“停止回复”和重试等操作随会话状态显示。需要确认的操作应核对相应的确认提示。',
        ]],
        ['历史记录', [
          '会话顶部提供删除入口。删除对话会一并移除消息、方案、候选集合及由此对话创建的工作流历史。独立工作流、关联任务、文件和结果不会因此直接删除，仍受数据保留规则约束。',
          '会话或关联任务正在执行时，删除操作可能受到限制。删除范围以确认提示为准。',
        ]],
      ]),
      'en-US': uiGuide('Agent Assistant', 'Use the conversation interface to ask questions, read replies, and review related task records.', 'Open Agent Assistant', [
        ['Configuration and conversation', [
          'Language model configuration is available under LLM settings in the page header and in Settings. Check the configuration status shown in the interface.',
          'In Conversations, select New conversation or reopen an existing one. Use Add in the composer if an attachment is needed.',
          'Send, Stop response, and retry actions depend on the conversation state. Review the confirmation prompt for any action requiring confirmation.',
        ]],
        ['Conversation history', [
          'The delete control is at the top of the conversation. Deleting a conversation removes its messages, proposals, candidate sets, and workflows created by it. Independent workflows, related tasks, files, and results are not directly deleted by this action and remain subject to data retention rules.',
          'Deletion can be restricted while the conversation or related tasks are active. Review the scope of deletion in the confirmation prompt.',
        ]],
      ]),
    },
  },
  'datasets-workflow': {
    route: '/datacenter', related: ['workflow-overview', 'tasks-results', 'exports'],
    translations: {
      'zh-CN': uiGuide('数据资源操作说明', '上传、查找和管理个人资源，浏览内置数据库。', '打开数据资源', [
        ['浏览与查找', [
          '数据资源顶部区分“我的数据”和“内置数据库”。个人资源默认为“全部”分类和列表视图，可切换网格视图；内置数据库采用卡片展示。',
          '个人资源支持分类、资源名称或文件名搜索、文件类型筛选及排序。',
          '每项资源以独立记录展示。一项资源可能包含多个文件，预览窗口按可用内容提供文件选择或关联文件列表。',
          '功能页面中的数据选择器称内置资源为“示例数据”，且仅列出符合当前选择条件的文件。',
        ]],
        ['管理资源', [
          '上传和下载入口直接显示，重命名和删除位于“更多操作”菜单。部分多文件资源下载时需要先选择文件；“重命名文件”仅修改选中的文件名。内置数据库仅供浏览和下载，不可重命名或删除。',
          '单项或批量删除针对资源记录及其包含的文件，而不是当前预览中的单个文件。删除前检查资源名称和选中数量。',
          '切换资源分类会清除选择；名称搜索或文件类型筛选可能隐藏已选资源。批量删除前核对选中数量和未显示项提示。',
          '被其他记录引用的资源可能无法直接删除。请先核对引用关系和删除影响，不要为解除提示而随意删除关联记录。',
          '数据保留期限以当前部署的提示为准。',
        ]],
      ]),
      'en-US': uiGuide('Data Resources', 'Upload, find and manage personal resources, and browse built-in databases.', 'Open Data Resources', [
        ['Browsing and finding resources', [
          'Data Resources separates My Data and Built-in Databases. Personal resources open in the All category and list view; grid view is also available. Built-in databases use cards.',
          'Personal resources support categories, resource or filename search, file-type filters, and sorting.',
          'Each resource is shown as one record. For resources containing multiple files, the preview provides a file selector or a related-file list when available.',
          'File selectors in tool pages call built-in resources Example Data and list only files that meet the current selection conditions.',
        ]],
        ['Managing resources', [
          'Upload File and Download are directly accessible; Rename and Delete are under More actions. Some multi-file resources require choosing a file to download. Rename File applies only to the selected file. Built-in databases can be browsed and downloaded, but not renamed or deleted.',
          'Single and bulk deletion apply to the resource record and its files, not just the file currently shown in the preview. Review the resource name and selection count before deleting.',
          'Changing resource categories clears the selection. Name searches or file-type filters can hide selected resources. Review the selection count and hidden selection indicator before bulk deletion.',
          'Resources referenced by other records may be protected from deletion. Review the relationships and consequences rather than deleting associated records indiscriminately.',
          'Data retention follows the notices for the current deployment.',
        ]],
      ]),
    },
  },
  'tasks-results': {
    route: '/results', related: ['workflow-overview', 'datasets-workflow', 'exports'],
    translations: {
      'zh-CN': uiGuide('任务与结果操作说明', '查看任务状态、详情和已有结果，管理任务记录。', '打开任务与结果', [
        ['查看任务', [
          '工作台提供“待我处理”“运行中”和“最近完成”三个栏目。“待我处理”也包括需要处理的智能体会话，部分成功的任务可能同时出现在“待我处理”和“最近完成”中。',
          '计算任务列表位于“任务与结果”。',
          '列表顶部按模块、状态筛选，或按任务名称和编号搜索。点击任务名称打开详情面板。',
          '在“任务与结果”中，只有支持专用结果页且状态为“已成功”或“部分成功”的任务才显示“查看结果”。',
          '支持恢复的任务可在详情中使用相关恢复入口，例如“恢复任务参数”。恢复不会自动启动新任务；配置能否完整恢复以界面提示为准。',
          '任务失败时，优先查看其状态和错误详情。',
        ]],
        ['删除与保留', [
          '可从单条任务的删除入口操作，也可勾选任务进行批量删除。确认前核对删除预览中的关联记录、文件和保留对象。',
          '正在执行或等待中的任务不提供删除入口。删除预览若提示存在受保护的引用，则不能确认删除。',
          '删除关联对话会丢失其历史内容。不要把删除整段对话当作解决任务引用提示的默认操作。',
        ]],
      ]),
      'en-US': uiGuide('Tasks & Results', 'Review task status, details and existing results, and manage task records.', 'Open Tasks & Results', [
        ['Viewing tasks', [
          'Dashboard provides three views: Needs attention, Running, and Recently completed. Needs attention also includes assistant conversations requiring attention. Partially succeeded tasks may appear in both Needs attention and Recently completed.',
          'The list of computation tasks is in Tasks & Results.',
          'Filter by module or status, or search by task name or ID. Click a task name to open its details panel.',
          'In Tasks & Results, View results is shown only for tasks that support a dedicated results page and have succeeded or partially succeeded.',
          'For supported tasks, restoration actions such as Restore task parameters are available in the details panel. Restoration does not start a new task automatically; the interface indicates whether the saved configuration can be fully restored.',
          'For failed tasks, first review the task status and error details.',
        ]],
        ['Deletion and retention', [
          'Use the individual delete action or select tasks for bulk deletion. Before confirming, review the related records, files, and retained objects in the deletion preview.',
          'Tasks that are running or waiting do not have a delete action. Deletion cannot be confirmed if the preview lists protected references.',
          'Deleting a related conversation removes its history. Do not treat deletion of an entire conversation as the default response to a task reference warning.',
        ]],
      ]),
    },
  },
  'exports': {
    route: '/results', related: ['tasks-results', 'datasets-workflow'],
    translations: {
      'zh-CN': uiGuide('下载与导出结果', '结果页根据实际可用文件和结果提供下载及导出操作。', '打开任务与结果', [
        ['下载与导出', [
          '已提供结果页的任务可从“任务与结果”查看。具体下载按钮和可用文件格式取决于该任务实际交付的结果。',
          '直接下载任务已有的结果文件时，页面筛选不会修改文件内容。导出页面数据时，应以对应的导出范围为准。',
          '需要长期保留的文件应在本地确认下载成功；平台数据保留期限以当前部署提示为准。',
        ]],
      ]),
      'en-US': uiGuide('Downloading and exporting results', 'Results pages offer download and export actions according to the available files and results.', 'Open Tasks & Results', [
        ['Downloads and exports', [
          'Tasks with results pages can be viewed from Tasks & Results. Available download buttons and formats depend on the results actually delivered by the task.',
          'Page filters do not change an existing result file downloaded directly from the task. When exporting data from the page, check the scope of that export.',
          'Verify local downloads of files you need to retain. Platform data retention follows the current deployment notices.',
        ]],
      ]),
    },
  },
}

function formatTitle(title: string, language: HelpLanguage): string {
  const parts = title.split('·').map(part => part.trim())
  if (parts.length !== 2 || parts.some(part => !part)) return title
  return language === 'zh-CN' ? `${parts[0]}（${parts[1]}）` : `${parts[0]} (${parts[1]})`
}

function updatePageWording(id: string, language: HelpLanguage, text: HelpText): HelpText {
  const zh = language === 'zh-CN'
  const updated = { ...text, title: formatTitle(text.title, language) }
  if (id === 'tarpass') updated.title = zh ? '评价与筛选（TarPass）' : 'Evaluation (TarPass)'
  if (id === 'tarpass' || id === 'interactions') updated.action = zh ? '打开评价与筛选' : 'Open Evaluation'
  // Remove outdated page-control instructions without changing the scientific descriptions or values.
  if (['tarpass', 'molecule-generation', 'lead-optimization', 'filtering', 'interactions'].includes(id)) {
    updated.sections = text.sections?.map(section => ({
      ...section,
      items: section.items.map(item => {
        if (/在后处理中打开|打开后处理|Open in postprocessing|Open postprocessing/i.test(item)) {
          return zh ? '结果页上的相关操作入口以当前任务和可用结果为准。' : 'Related actions on the results page depend on the task and available results.'
        }
        if (id === 'tarpass' && /左侧.*右侧|right.*left|left.*right/i.test(item)) {
          return zh ? '页面将主工作区与操作面板分区展示，操作面板可以收起和调整宽度。' : 'The page separates the main workspace from the controls. The controls can be collapsed and resized.'
        }
        return zh
          ? item.replaceAll('“清除筛选”', '“清空筛选”').replaceAll('“后处理”', '“评价与筛选”')
          : item.replaceAll('Postprocessing', 'Evaluation')
      }),
    }))
  }
  return updated
}

export function presentHelpCatalog(catalog: HelpCatalog): HelpCatalog {
  // Do not mask a newer backend catalog with copy reviewed against this version.
  const legacyCopy = catalog.version === '2026-11-03.1'
  return {
    ...catalog,
    entries: catalog.entries.map(entry => {
      const guide = legacyCopy && entry.group === 'guides' ? currentUiGuides[entry.id] : undefined
      if (guide) return { ...entry, ...guide }
      const presentTranslation = (language: HelpLanguage) => {
        const text = entry.translations[language]
        return legacyCopy && entry.group === 'guides'
          ? updatePageWording(entry.id, language, text)
          : { ...text, title: formatTitle(text.title, language) }
      }
      return {
        ...entry,
        translations: {
          'zh-CN': presentTranslation('zh-CN'),
          'en-US': presentTranslation('en-US'),
        },
      }
    }),
  }
}
