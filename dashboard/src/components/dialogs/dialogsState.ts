import { NButton, NCheckbox, NDropdown, NInput, NInputNumber, NModal, NSelect, NSpin, NSwitch, NTag, useDialog, useMessage } from 'naive-ui'
import { computed, nextTick, onMounted, reactive, ref, shallowRef, watch } from 'vue'
import { api, ConflictError, type BatchCreateItemT, type BatchCreateResultT, type DirListing, type ModelInfo, type PermissionMode, type RunDetailT, type RunSummaryT, type TaskApprovalT, type TaskDepT, type TaskSourcePreviewItemT, type TaskSourceScopeT, type TaskSourceSyncResultT, type TaskTransactionInfoT, type TeamMemberT } from '../../api'
import { PRI_COLOR } from '../../theme'
import { isMobile, viewportHeight } from '../../mobile'
import { miIcon } from '../../mi'
import { beginRestartWait, navigateTo, openTaskView, refresh, ui, store } from '../../store'
import { tNow as t, tFmt } from '../../lang'
import { lookupTierCapability, recordModelTierCaps, tierHintText, tierSelectOptions, type ReasoningEffort, type TierCapability } from '../../modelTiers'
import ProjectFormSection from '../project/ProjectFormSection.vue'
import ProviderHelp from '../ProviderHelp.vue'
import TaskComments from '../TaskComments.vue'

// 把 useMessage/useDialog 桥接到 window，供任意组件调用。
// bridge 兼容两种用法：message('文本') 默认 info；message.success('文本') 等——
// 本组件内统一用 message.xxx，window.$message 供其它组件直呼
// dialogs 内的消息/对话框桥接在 initDialogsState()（组件 setup 内调用，满足 Composition API 约束）
export let message: any = ((content: string, type: 'success' | 'warning' | 'error' | 'info' = 'info') => {
  const m = (window as any).$message
  if (typeof m === 'function') m(content, type)
}) as any
// 本会话内从厂商模型列表拿到的档位能力（按 provider|base_url|model 缓存）
export const fetchedTierCaps = reactive<Record<string, TierCapability>>({})

// ---------- 项目对话框 ----------
export interface TaskSourceDraft {
  id: string
  type: string
  label: string
  enabled: boolean
  base_url: string
  credential: string            // 明文只进草稿：留空=保持已存引用
  credential_configured: boolean
  saved: boolean                // 已保存来源：id 不可改
  scope_object: string          // 禅道对象：task / story / bug（ADO 不使用）
  scope_project: string
  statuses_text: string
  types_text: string
  area_path: string
  iteration_path: string
  assigned_to: string
  interval_min: number
  limit: number
  require_human_approval: boolean
  api_version: string
  // 运行期 UI 状态（不入配置）
  testing: boolean
  test_result: string
  test_ok: boolean | null
  loading_scopes: boolean
  scopes: TaskSourceScopeT[]
  scope_error: string
}

export interface KnowledgeRefDraft {
  id: string
  title: string
  description: string
  kind: 'file' | 'dir' | 'url'
  path: string
  url: string
  enabled: boolean
}

export interface TeamMemberDraft {
  id: string
  profile: string
  enabled: boolean
  name: string
  role: string
  description: string
  ll_model: string
  ll_protocol: string
  ll_reasoning_effort: string
  ll_base: string
  ll_key: string
  ll_key_masked: string
  allow_test_scripts: boolean
  extra_prompt: string
  produces_code: boolean | null
  // 成员级执行器覆盖：'' = 继承项目；external 时必须引用已注册 Harness
  runner: '' | 'builtin' | 'external'
  harness: string
}

export const pDraft = reactive({
  name: '', path: '', tasks_dir: 'tasks', guide_file: 'AGENT.md',
  max_tasks: 1, max_turns: 40, branch: '', cmds: '', enabled: true,
  stack: '', run: '', test: '', err: '',
  // 专属模型绑定：use_llm 关=跟随全局；开=部分覆盖（空字段仍继承全局）
  use_llm: false, ll_provider: '' as '' | 'openai' | 'anthropic',
  ll_protocol: '' as '' | 'native' | 'text',
  ll_reasoning_effort: '' as ReasoningEffort,
  ll_base: '', ll_key: '', ll_model: '',
  // 远程仓库绑定：拉取 open Issues 入任务队列（单向）；token 与账号密码二选一；
  // repo_auto_pull 为自动拉取间隔（分钟，0=仅手动）
  use_repo: false, repo_url: '', repo_token: '', repo_user: '', repo_pass: '',
  repo_provider: '' as '' | 'github' | 'gitee' | 'gitlab' | 'gitea',
  repo_auto_pull: 0,
  // 第三方任务源（M5）：列表编辑，凭据留空保持已存引用
  task_sources: [] as TaskSourceDraft[],
  // 外部知识引用（轻量引用注入）：索引进系统提示词，按需 read_knowledge 读取
  knowledge_refs: [] as KnowledgeRefDraft[],
  // 项目级工具开关覆盖：use_tools 关=跟随全局；开=tools 里的逐项布尔全量覆盖
  use_tools: false, tools: {} as Record<string, boolean>,
  // 项目级访问权限覆盖：'' = 跟随全局 permissions.mode
  perm_mode: '' as '' | PermissionMode,
  // 审查 Agent：use_review 三态开关（false=跟随全局 review.enabled）；
  // 审查模型绑定部分覆盖全局 review.llm；rounds null=跟随全局（1~10 自定义）
  use_review: false, review_ll_provider: '' as '' | 'openai' | 'anthropic',
  review_ll_base: '', review_ll_key: '', review_ll_model: '',
  review_ll_protocol: '' as '' | 'native' | 'text',
  review_ll_reasoning_effort: '' as ReasoningEffort,
  review_rounds: null as number | null,
  debug_hosts_text: '',
  use_cam: false,
  cam_enabled: false,
  premerge_test_enabled: false,
  premerge_test_command: '',
  // 合入前 CI 门禁 + 确定性质量门（VAL-01）：默认关闭，项目级 opt-in
  ci_enabled: false,
  ci_steps: [] as { name: string; command: string; timeout: number; required: boolean }[],
  quality_enabled: false,
  quality_fail_on: 'major' as 'major' | 'blocker',
  quality_exclude: '',
  quality_cve_mode: 'off' as 'off' | 'auto' | 'online' | 'offline',
  quality_cve_snapshot: '',
  code_graph_mode: 'inherit' as 'inherit' | 'on' | 'off',
  code_graph_max_files: null as number | null,
  replan_mode: 'inherit' as 'inherit' | 'on' | 'off',
  replan_max_replans: null as number | null,
  // 编码执行器：builtin 内置 Agent；external 走 config.yaml harnesses 注册的本机 CLI
  runner: 'builtin' as 'builtin' | 'external',
  harness: '',
  git_author_name: '', git_author_email: '',
  team: {
    enabled: false,
    execution_mode: 'parallel_worktree' as 'parallel_worktree' | 'sequential',
    max_qa_rounds: 3,
    max_split_depth: 1,
    chain_within_cycle: true,
    max_chain_steps_per_cycle: 10,
    fallback_role: 'backend',
    members: [] as TeamMemberDraft[],
  },
})

export const teamMemberKeyTouched = reactive<Record<string, boolean>>({})
// 项目小组成员卡折叠：与全局预设池一致，同一时间只展开一名成员
export const expandedTeamMemberId = shallowRef<string | null>(null)
export const gitIniting = shallowRef(false)

// 项目 Git 状态（/api/state）：外部 Harness 依赖每任务 worktree 隔离，
// 无 Git / 嵌套仓库（gitlink）/ 未启用 worktree 时前端直接禁用并说明原因。
export const pGit = reactive({
  isGit: true,
  nested: [] as string[],
  worktreeIsolation: true,
})

// 选项标签随语言切换更新：tNow 为一次性取值，须包 computed 才响应 lang 变化
export const roleSelectOptions = computed(() => [
  { label: t('项目经理 (PM)'), value: 'pm' },
  { label: t('系统架构师'), value: 'architect' },
  { label: t('后端开发工程师'), value: 'backend' },
  { label: t('前端开发工程师'), value: 'frontend' },
  { label: t('测试工程师 (QA)'), value: 'qa' },
  { label: t('运维/DevOps 工程师'), value: 'devops' },
  { label: t('UI 视觉审查专家'), value: 'ui_critic' },
  { label: t('安全合规审计工程师'), value: 'security' },
  { label: t('自定义专职角色'), value: 'custom' },
])
export const runnerOptions = computed(() => [
  { label: t('内置 Agent（builtin）'), value: 'builtin' },
  { label: t('外部 Harness（external）'), value: 'external', disabled: !!externalHarnessBlockReason.value },
])
export const knowledgeKindOptions = computed(() => [
  { label: t('本地文件'), value: 'file' },
  { label: t('本地目录'), value: 'dir' },
  { label: t('公网 URL'), value: 'url' },
])
export const harnessOptions = computed(() =>
  Object.keys(store.state?.harnesses || {}).map(name => ({ label: name, value: name })))

// 外部 Harness 预检与后端 fail closed 同源：项目须为 Git 仓库并启用每任务 worktree；
// 嵌套仓库（gitlink）会回退主工作区串行，不能提供隔离；注册表为空无法选择。
export const externalHarnessBlockReason = computed(() => {
  if (!pGit.isGit) return t('项目不是 Git 仓库，外部 Harness 需要 Git worktree 隔离')
  if (pGit.nested.length) {
    return tFmt('项目包含嵌套仓库（{p0}），任务在主工作区串行执行，无法提供 Git worktree 隔离', {
      p0: pGit.nested.join(', '),
    })
  }
  if (!pGit.worktreeIsolation) return t('项目未启用每任务 worktree 隔离，外部 Harness 无法启动')
  if (harnessOptions.value.length === 0) return t('尚未在 config.yaml 注册任何 Harness，请先在设置页注册')
  return ''
})

export function memberProducesCode(m: TeamMemberDraft): boolean {
  if (m.produces_code !== null) return m.produces_code
  const roleMeta = m.role ? store.state?.built_in_roles?.[m.role] : undefined
  if (roleMeta) return !!roleMeta.produces_code
  const prof = m.profile ? store.state?.agent_profiles?.[m.profile] : undefined
  if (prof?.produces_code !== undefined && prof?.produces_code !== null) return !!prof.produces_code
  return true
}

export function memberExternalBlockReason(m: TeamMemberDraft): string {
  if (externalHarnessBlockReason.value) return externalHarnessBlockReason.value
  if (!memberProducesCode(m)) return t('该角色不产出代码（规划/测试/审查类），运行期强制 builtin')
  return ''
}

export function memberRunnerOptions(m: TeamMemberDraft) {
  const projectLabel = pDraft.runner === 'external'
    ? t('外部 Harness（external）') : t('内置 Agent（builtin）')
  return [
    { label: tFmt('继承项目设置（{p0}）', { p0: projectLabel }), value: '' },
    { label: t('内置 Agent（builtin）'), value: 'builtin' },
    { label: t('外部 Harness（external）'), value: 'external', disabled: !!memberExternalBlockReason(m) },
  ]
}

export function getMemberRoleIcon(role: string): string {
  const map: Record<string, string> = {
    pm: 'manage_accounts', architect: 'architecture', backend: 'terminal',
    frontend: 'palette', qa: 'science', devops: 'dns',
    ui_critic: 'visibility', security: 'gpp_maybe', custom: 'extension',
  }
  return map[role] || 'smart_toy'
}

export const globalProfileOptions = computed(() => {
  const profs = store.state?.agent_profiles || {}
  return Object.values(profs).map(p => ({
    label: `${p.name} (${p.role.toUpperCase()})`,
    value: p.id,
  }))
})

export const globalProfileAddOptions = computed(() => {
  const profs = store.state?.agent_profiles || {}
  return Object.values(profs).map(p => ({
    key: p.id,
    label: `${p.name} (${(p.role || 'custom').toUpperCase()})`,
  }))
})

export function nextTeamMemberId(profileId: string): string {
  const root = String(profileId || 'member').trim()
    .replace(/[^A-Za-z0-9_-]+/g, '_').replace(/^[_-]+/, '').slice(0, 36) || 'member'
  const used = new Set(pDraft.team.members.map(m => m.id))
  if (!used.has(root)) return root
  let n = 2
  while (used.has(`${root}_${n}`)) n++
  return `${root}_${n}`
}

export function addTeamMemberFromProfile(profileId: string): void {
  const prof = store.state?.agent_profiles?.[profileId]
  if (!prof) return
  const id = nextTeamMemberId(profileId)
  pDraft.team.members.push({
    id, profile: profileId, enabled: true,
    name: prof.name || '', role: prof.role || 'custom', description: prof.description || '',
    ll_model: '', ll_protocol: '', ll_reasoning_effort: '', ll_base: '', ll_key: '', ll_key_masked: '',
    allow_test_scripts: false, extra_prompt: '',
    produces_code: null, runner: '', harness: '',
  })
  expandedTeamMemberId.value = id
  message.success(tFmt('已从全局预设添加成员：{p0}', { p0: prof.name || profileId }))
}

export function onMemberProfileChange(m: TeamMemberDraft, profileId: string | null): void {
  m.profile = profileId || ''
  const prof = profileId ? store.state?.agent_profiles?.[profileId] : undefined
  if (!prof) return
  if (!m.name.trim()) m.name = prof.name || ''
  if (!m.role || m.role === 'custom') m.role = prof.role || 'custom'
  if (!m.description.trim()) m.description = prof.description || ''
}

export function addTeamMember(): void {
  const base = 'custom'
  let id = base
  let n = 2
  const existing = new Set(pDraft.team.members.map(m => m.id))
  while (existing.has(id)) {
    id = `${base}_${n}`
    n++
  }
  pDraft.team.members.push({
    id, profile: '', enabled: true, name: '', role: 'custom',
    description: '', ll_model: '', ll_protocol: '', ll_reasoning_effort: '', ll_base: '', ll_key: '', ll_key_masked: '',
    allow_test_scripts: false, extra_prompt: '',
    produces_code: null, runner: '', harness: '',
  })
  expandedTeamMemberId.value = id
}

// 新建项目默认小组成员：内置角色逐个绑定同名预设（预设不存在则留空自定义配置）。
// 0.31.0 起角色池扩展了 devops / ui_critic / security——老版本升级后没有这些
// 预设也照常加成员，模型与工具走角色内置默认（可在成员卡里再改）
export function defaultTeamMembers(): TeamMemberDraft[] {
  const roles: Array<{ id: string, profile: string, role: string }> = [
    { id: 'pm', profile: 'pm_default', role: 'pm' },
    { id: 'architect', profile: 'architect_default', role: 'architect' },
    { id: 'backend', profile: 'backend_default', role: 'backend' },
    { id: 'frontend', profile: 'frontend_default', role: 'frontend' },
    { id: 'qa', profile: 'qa_default', role: 'qa' },
    { id: 'devops', profile: 'devops_default', role: 'devops' },
    { id: 'ui_critic', profile: 'ui_critic_default', role: 'ui_critic' },
    { id: 'security', profile: 'security_default', role: 'security' },
  ]
  const profs = store.state?.agent_profiles || {}
  return roles.map(r => ({
    id: r.id, profile: r.profile in profs ? r.profile : '', enabled: true,
    name: '', role: r.role, description: '', ll_model: '', ll_key: '',
    ll_key_masked: '', allow_test_scripts: false, extra_prompt: '',
    ll_protocol: '', ll_reasoning_effort: '', ll_base: '',
    produces_code: null, runner: '', harness: '',
  }))
}

export function removeTeamMember(idx: number): void {
  const removed = pDraft.team.members[idx]
  if (removed && expandedTeamMemberId.value === removed.id) expandedTeamMemberId.value = null
  pDraft.team.members.splice(idx, 1)
}

export async function onGitInitProject(): Promise<void> {
  const pName = pDraft.name.trim() || ui.projectDlg?.original || ''
  if (!pName) return
  gitIniting.value = true
  try {
    const res = await api.gitInitProject({ name: pName })
    message.success(res.message || t('已成功初始化 Git 仓库'))
    void refresh(true)
  } catch (e: any) {
    message.error(e.message)
  } finally {
    gitIniting.value = false
  }
}

export const browserToolNames = [
  'browser_navigate', 'browser_snapshot', 'browser_click',
  'browser_type', 'browser_wait', 'browser_screenshot',
  'browser_console', 'browser_network', 'browser_eval',
  'browser_close',
]
export const devServerToolNames = [
  'dev_server_start', 'dev_server_logs', 'dev_server_stop',
]

export const pBrowserGroupEnabled = computed({
  get: () => browserToolNames.some(k => pDraft.tools[k]),
  set: (val: boolean) => {
    for (const k of browserToolNames) pDraft.tools[k] = val
  },
})

export const pDevServerGroupEnabled = computed({
  get: () => devServerToolNames.some(k => pDraft.tools[k]),
  set: (val: boolean) => {
    for (const k of devServerToolNames) pDraft.tools[k] = val
  },
})

// 选项标签随语言切换更新（tNow 一次性取值，须包 computed）
export const defaultProjectToolCategories = computed(() => [
  {
    key: 'file_ops',
    label: t('文件操作与编辑'),
    icon: 'folder',
    tools: ['read_file', 'write_file', 'edit_file', 'multi_edit', 'delete_file', 'move_file', 'list_dir'],
  },
  {
    key: 'code_search',
    label: t('代码搜索与定位'),
    icon: 'search',
    tools: ['find_files', 'grep'],
  },
  {
    key: 'command_exec',
    label: t('终端命令执行'),
    icon: 'terminal',
    tools: ['run_command'],
  },
  {
    key: 'task_collab',
    label: t('任务管理与协议'),
    icon: 'task_alt',
    tools: ['create_tasks', 'post_task_comment', 'finish'],
  },
  {
    key: 'session_bus',
    label: t('批次共享状态'),
    icon: 'share',
    tools: ['session_share', 'session_read'],
  },
  {
    key: 'project_memory',
    label: t('项目架构记忆'),
    icon: 'account_tree',
    tools: ['update_architecture', 'update_project_notes'],
  },
  {
    key: 'external_net',
    label: t('网络与外部知识'),
    icon: 'language',
    tools: ['read_skill', 'read_knowledge', 'web_fetch', 'speedtest_mirrors'],
  },
  {
    key: 'local_debug',
    label: t('本地开发服务与 API'),
    icon: 'rocket_launch',
    tools: ['dev_server_start', 'dev_server_logs', 'dev_server_stop', 'http_request'],
  },
  {
    key: 'browser_auto',
    label: t('Chromium 浏览器自动化'),
    icon: 'explore',
    tools: [
      'browser_navigate', 'browser_snapshot', 'browser_click',
      'browser_type', 'browser_wait', 'browser_screenshot',
      'browser_console', 'browser_network', 'browser_eval',
      'browser_close',
    ],
  },
])

export const projectToolCategories = computed(() => {
  return store.state?.tool_categories ?? defaultProjectToolCategories.value
})

export function pToggleToolsGroup(tools: string[], enable: boolean): void {
  for (const name of tools) {
    if (name === 'finish') continue
    pDraft.tools[name] = enable
  }
}

export function pGetGroupToolsCount(tools: string[]): { enabled: number; total: number } {
  let enabled = 0
  for (const t of tools) {
    if (t === 'finish' || pDraft.tools[t]) enabled++
  }
  return { enabled, total: tools.length }
}

export const pMutatingToolsSet = new Set([
  'write_file', 'edit_file', 'multi_edit', 'delete_file', 'move_file', 'run_command',
  'create_tasks', 'dev_server_start', 'browser_click', 'browser_type', 'browser_eval',
])
export const pRiskyToolsSet = new Set(['delete_file', 'move_file', 'run_command', 'dev_server_start'])

export function pGetToolRiskTag(name: string): { label: string; type: 'success' | 'warning' | 'error' | 'info' } {
  if (name === 'finish') return { label: '核心协议', type: 'info' }
  if (pRiskyToolsSet.has(name)) return { label: '高危', type: 'error' }
  if (pMutatingToolsSet.has(name)) return { label: '变更', type: 'warning' }
  return { label: '只读', type: 'success' }
}

export function pGetToolDesc(name: string): string {
  const t = store.state?.tools_catalog?.find(x => x.name === name)
  return t ? t.description : ''
}

// 密钥类字段三态（H2）：看板只回显掩码，不回填明文。未触碰的字段保存时不带
// 对应的键（后端保持原值）；触碰过（含又清空）才上报，空串 = 显式清除
export const llKeyTouched = shallowRef(false)
export const repoTokenTouched = shallowRef(false)
export const repoPassTouched = shallowRef(false)
export const reviewKeyTouched = shallowRef(false)
// 正在编辑的项目（占位符展示已配置掩码用；新建时为空）
export const editingProject = computed(() =>
  ui.projectDlg?.original
    ? store.state?.projects.find(x => x.name === ui.projectDlg?.original) ?? null
    : null)
export const llKeyPlaceholder = computed(() => {
  const pl = editingProject.value?.llm
  if (pl?.api_key_configured) return `已配置：${pl.api_key_masked}（留空保持不变）`
  return store.state?.llm.key_configured ? '留空继承全局密钥' : 'sk-...'
})
export const repoTokenPlaceholder = computed(() => {
  const r = editingProject.value?.repo
  if (r?.token_configured) return `已配置：${r.token_masked}（留空保持不变）`
  return 'ghp_... / gitee私人令牌 / glpat-... / gitea token'
})
export const repoPassPlaceholder = computed(() => {
  const r = editingProject.value?.repo
  if (r?.password_configured) return `已配置：${r.password_masked}（留空保持不变）`
  return 'password'
})

// ---------- 访问权限（人工审批）公共文案 ----------
// 选项标签随语言切换更新（tNow 一次性取值，须包 computed）
export const PERM_LABEL = computed<Record<string, string>>(() => ({
  ask_on_change: t('变更前询问'),
  autonomous: t('自主模式'),
  full_access: t('完全访问'),
}))
export const permOptions = computed(() => [
  { label: tFmt('跟随全局（当前：{p0}）', { p0: PERM_LABEL.value[store.state?.permissions_cfg?.mode || 'full_access'] }), value: '' },
  { label: t('变更前询问（文件/命令变更都询问）'), value: 'ask_on_change' },
  { label: t('自主模式（仅高风险询问：删除/移动/执行命令）'), value: 'autonomous' },
  { label: t('完全访问（不询问，减少确认次数）'), value: 'full_access' },
])

// ---------- 人工审批面板 ----------
// 列表直接绑定 store.state.approvals：5s 轮询自动刷新，被处理/超时的条目自动消失
export const approvalVisible = computed({
  get: () => ui.approvalDlg,
  set: (v: boolean) => { ui.approvalDlg = v },
})
export const approvals = computed(() => store.state?.approvals ?? [])
export const alwaysAllow = reactive<Record<string, boolean>>({})  // 审批 id → 「始终允许」勾选
export const responding = shallowRef('')

export function fmtWaited(s: number): string {
  if (s < 60) return `${s} 秒`
  const m = Math.floor(s / 60)
  return m < 60 ? `${m} 分 ${s % 60} 秒` : `${Math.floor(m / 60)} 小时 ${m % 60} 分`
}

export async function respondApproval(id: string, approved: boolean): Promise<void> {
  responding.value = id
  try {
    await api.approvalRespond(id, approved, !!alwaysAllow[id])
    message(approved ? t('已批准，任务继续执行') : t('已拒绝，模型将调整方案或按受阻收尾'),
            approved ? 'success' : 'warning')
    delete alwaysAllow[id]
  } catch (e: any) { message(e.message, 'error') }
  finally { responding.value = '' }
  void refresh(true)
}

// 合入前风险审批：与工具审批共用弹窗，但决定的是「是否合入」，不能勾「始终允许」
export const riskApprovals = computed(() => store.state?.risk_approvals ?? [])
export const riskComments = reactive<Record<string, string>>({})
export const riskResponding = shallowRef('')
export function riskLevelLabel(level: string): string {
  return level === 'high' ? t('高风险')
    : level === 'medium' ? t('中风险') : t('低风险')
}
export function riskLevelType(level: string): 'error' | 'warning' | 'info' {
  return level === 'high' ? 'error' : level === 'medium' ? 'warning' : 'info'
}
export async function respondRiskApproval(id: string, approved: boolean): Promise<void> {
  riskResponding.value = id
  try {
    await api.riskApprovalRespond(id, approved, riskComments[id] || '')
    message(approved ? t('已批准合入') : t('已拒绝合入，任务保持受阻'),
            approved ? 'success' : 'warning')
    delete riskComments[id]
  } catch (e: any) { message(e.message, 'error') }
  finally { riskResponding.value = '' }
  void refresh(true)
}

// 任务级人工审批（执行前，roadmap #12）：决定的是「做不做」，意见必填；
// 与工具审批、风险合入审批并列，互不替代
export const taskApprovals = computed(() => store.state?.task_approvals ?? [])
export const taskApprovalComments = reactive<Record<string, string>>({})
export const taskApprovalBusy = shallowRef('')
export function taskApprovalWaited(iso: string): string {
  const ms = Date.now() - new Date(iso).getTime()
  return isNaN(ms) || ms < 0 ? '' : fmtWaited(Math.floor(ms / 1000))
}
export async function respondTaskApproval(a: TaskApprovalT, approved: boolean): Promise<void> {
  const opinion = (taskApprovalComments[a.id] || '').trim()
  if (!opinion) {
    message(t('审批意见必填：请说明同意或拒绝的理由'), 'warning')
    return
  }
  taskApprovalBusy.value = a.id
  try {
    const r = await api.taskApprovalRespond({ project: a.project, ids: [a.id], approved, comment: opinion })
    if (r.failed?.length) message(r.failed.map(f => f.reason).join('；'), 'error')
    else {
      message(approved ? t('已同意，任务重新入队执行') : t('已拒绝，任务转为受阻'), approved ? 'success' : 'warning')
      delete taskApprovalComments[a.id]
    }
  } catch (e: any) { message(e.message, 'error') }
  finally { taskApprovalBusy.value = '' }
  void refresh(true)
}
export const pVisible = computed({
  get: () => !!ui.projectDlg,
  set: (v: boolean) => { if (!v) ui.projectDlg = null },
})
watch(() => ui.projectDlg, (dlg) => {
  if (!dlg) return
  pDraft.err = ''
  expandedTeamMemberId.value = null
  const p = dlg.original ? store.state?.projects.find(x => x.name === dlg.original) : null
  pDraft.name = p?.name ?? ''
  pDraft.path = p?.path ?? ''
  pDraft.tasks_dir = p?.tasks_dir ?? 'tasks'
  pDraft.guide_file = p?.guide_file ?? 'AGENT.md'
  pDraft.max_tasks = p?.max_tasks_per_cycle ?? 1
  pDraft.max_turns = p?.max_agent_turns ?? 40
  pDraft.branch = p?.allowed_branch ?? ''
  pDraft.cmds = p?.allowed_commands?.join(', ') ?? ''
  pDraft.enabled = p?.enabled ?? true
  const pl = p?.llm ?? null
  pDraft.use_llm = !!pl
  pDraft.ll_provider = (pl?.provider as '' | 'openai' | 'anthropic') ?? ''
  pDraft.ll_base = pl?.base_url ?? ''
  pDraft.ll_protocol = (pl?.tool_protocol as '' | 'native' | 'text') ?? ''
  pDraft.ll_key = ''  // 不回填明文：只显示掩码占位，留空即保持原值
  llKeyTouched.value = false
  pDraft.ll_model = pl?.model ?? ''
  pDraft.ll_reasoning_effort = (pl?.reasoning_effort || '') as ReasoningEffort
  pModels.value = []
  const pr = p?.repo ?? null
  pDraft.use_repo = !!pr
  pDraft.repo_url = pr?.url ?? ''
  pDraft.repo_token = ''  // 同上：token/密码均只回掩码
  pDraft.repo_user = pr?.username ?? ''
  pDraft.repo_pass = ''
  repoTokenTouched.value = false
  repoPassTouched.value = false
  pDraft.repo_provider = (pr?.provider as '' | 'github' | 'gitee' | 'gitlab' | 'gitea') ?? ''
  pDraft.repo_auto_pull = pr?.auto_pull_interval ? Math.round(pr.auto_pull_interval / 60) : 0
  // 第三方任务源（公开形态 → 编辑草稿；凭据只回「已配置」标记，不回填明文/引用）
  pDraft.task_sources = (p?.task_sources ?? []).map(s => taskSourceToDraft(s))
  pDraft.knowledge_refs = (p?.knowledge_refs ?? []).map(r => knowledgeRefToDraft(r as Record<string, any>))
  // 工具开关覆盖：项目已有覆盖用其值；否则以当前全局生效值打底（开覆盖即所见即所得）
  // finish 只是展示行（常开且禁用），不进覆盖 map
  const pt = p?.tools ?? null
  pDraft.use_tools = !!pt
  pDraft.tools = {}
  const defaultOff = new Set(store.state?.default_off_tools ?? [
    ...browserToolNames, ...devServerToolNames, 'http_request',
  ])
  for (const t of store.state?.tools_catalog ?? []) {
    if (t.name === 'finish') continue
    const defVal = !defaultOff.has(t.name)
    pDraft.tools[t.name] = pt?.[t.name] ?? store.state?.tools_cfg?.[t.name] ?? defVal
  }
  pDraft.perm_mode = (p?.permission_mode ?? '') as '' | PermissionMode
  // 审查 Agent：开关三态（review_enabled null/true/false）+ 绑定回显 + 返工次数
  pDraft.use_review = p?.review_enabled ?? false
  const prl = p?.review_llm ?? null
  pDraft.review_ll_provider = (prl?.provider as '' | 'openai' | 'anthropic') ?? ''
  pDraft.review_ll_base = prl?.base_url ?? ''
  pDraft.review_ll_protocol = (prl?.tool_protocol as '' | 'native' | 'text') ?? ''
  pDraft.review_ll_key = ''  // 不回填明文：掩码占位，留空保持原值
  reviewKeyTouched.value = false
  pDraft.review_ll_model = prl?.model ?? ''
  pDraft.review_ll_reasoning_effort = (prl?.reasoning_effort || '') as ReasoningEffort
  pDraft.review_rounds = p?.review_max_rounds ?? null
  pDraft.debug_hosts_text = (p?.debug_allowed_hosts ?? []).join('\n')
  pDraft.use_cam = p?.commit_and_merge !== undefined && p?.commit_and_merge !== null
  pDraft.git_author_name = p?.git_author_name ?? ''
  pDraft.git_author_email = p?.git_author_email ?? ''
  pDraft.cam_enabled = p?.commit_and_merge ?? false
  pDraft.premerge_test_enabled = p?.premerge_test_enabled ?? false
  pDraft.premerge_test_command = p?.premerge_test_command
    ? JSON.stringify(p.premerge_test_command)
    : ''
  pDraft.ci_enabled = p?.ci?.enabled ?? false
  pDraft.ci_steps = (p?.ci?.steps ?? []).map(s => ({
    name: s.name,
    command: JSON.stringify(s.command ?? []),
    timeout: s.timeout_seconds ?? 300,
    required: s.required !== false,
  }))
  pDraft.quality_enabled = p?.quality_gate?.enabled ?? false
  pDraft.quality_fail_on = (p?.quality_gate?.fail_on as 'major' | 'blocker') ?? 'major'
  pDraft.quality_exclude = (p?.quality_gate?.exclude ?? []).join('\n')
  pDraft.quality_cve_mode = (p?.quality_gate?.cve_mode as any) ?? 'off'
  pDraft.quality_cve_snapshot = p?.quality_gate?.cve_snapshot ?? ''
  pDraft.code_graph_mode = p?.code_graph ? (p.code_graph.enabled === false ? 'off' : 'on') : 'inherit'
  pDraft.code_graph_max_files = p?.code_graph?.max_files ?? null
  pDraft.replan_mode = p?.replan ? (p.replan.enabled === false ? 'off' : 'on') : 'inherit'
  pDraft.replan_max_replans = p?.replan?.max_replans ?? null
  pDraft.runner = (p?.runner as 'builtin' | 'external') ?? 'builtin'
  pDraft.harness = p?.harness ?? ''
  pGit.isGit = p?.is_git_repo !== false
  pGit.nested = [...(p?.nested_gitlinks ?? [])]
  pGit.worktreeIsolation = p?.worktree_isolation_effective !== false

  for (const k of Object.keys(teamMemberKeyTouched)) delete teamMemberKeyTouched[k]
  const ptTeam = p?.team ?? null
  if (ptTeam) {
    pDraft.team.enabled = !!ptTeam.enabled
    pDraft.team.execution_mode = ptTeam.execution_mode || 'parallel_worktree'
    pDraft.team.max_qa_rounds = ptTeam.max_qa_rounds ?? 3
    pDraft.team.max_split_depth = ptTeam.max_split_depth ?? 1
    pDraft.team.chain_within_cycle = ptTeam.chain_within_cycle ?? true
    pDraft.team.max_chain_steps_per_cycle = ptTeam.max_chain_steps_per_cycle ?? 10
    pDraft.team.fallback_role = ptTeam.fallback_role || 'backend'
    pDraft.team.members = (ptTeam.members || []).map((m: TeamMemberT) => ({
      id: m.id,
      profile: m.profile || '',
      enabled: m.enabled !== false,
      name: m.name || '',
      role: m.role || '',
      description: m.description || '',
      ll_model: m.llm?.model || '',
      ll_protocol: m.llm?.tool_protocol || '',
      ll_reasoning_effort: m.llm?.reasoning_effort || '',
      ll_base: m.llm?.base_url || '',
      ll_key: '',
      ll_key_masked: m.llm?.api_key_masked || '',
      allow_test_scripts: m.allow_test_scripts ?? false,
      extra_prompt: m.extra_prompt || '',
      produces_code: m.produces_code ?? null,
      runner: (m.runner as '' | 'builtin' | 'external') ?? '',
      harness: m.harness || '',
    }))
  } else {
    pDraft.team.enabled = false
    pDraft.team.execution_mode = 'parallel_worktree'
    pDraft.team.max_qa_rounds = 3
    pDraft.team.max_split_depth = 1
    pDraft.team.chain_within_cycle = true
    pDraft.team.max_chain_steps_per_cycle = 10
    pDraft.team.fallback_role = 'backend'
    pDraft.team.members = defaultTeamMembers()
  }

  pDraft.stack = ''; pDraft.run = ''; pDraft.test = ''
})

// ---- 专属模型绑定：拉取列表 / 测试连接（未填字段回退全局 llm 配置） ----
export const pModels = ref<ModelInfo[]>([])
export const pFetching = shallowRef(false)
export const pTesting = shallowRef(false)
export const pModelOptions = computed(() => pModels.value.map(m => ({ label: m.id, value: m.id })))
// ---- 模型推理档位（仅厂商模型列表回报能力的模型显示；留空 = 继承上级） ----
export const savedTierCaps = computed(() => store.state?.model_capabilities || {})
export const mainThinkingEnabled = computed(() => !!store.state?.llm?.enable_thinking)
export const reviewThinkingEnabled = computed(() => !!store.state?.review_cfg?.enable_thinking)
export function effectiveProjectBase(): string {
  return pDraft.ll_base.trim() || store.state?.llm?.base_url || ''
}
export function effectiveProjectReviewBase(): string {
  return pDraft.review_ll_base.trim() || store.state?.review_cfg?.base_url || store.state?.llm?.base_url || ''
}
export const projectTierCap = computed(() => lookupTierCapability(
  pDraft.ll_provider || store.state?.llm?.provider || 'openai',
  effectiveProjectBase(),
  pDraft.ll_model.trim() || store.state?.llm?.model || '',
  fetchedTierCaps, savedTierCaps.value,
))
export const reviewTierCap = computed(() => lookupTierCapability(
  pDraft.review_ll_provider || store.state?.review_cfg?.provider || 'openai',
  effectiveProjectReviewBase(),
  pDraft.review_ll_model.trim() || store.state?.review_cfg?.model || '',
  fetchedTierCaps, savedTierCaps.value,
))
export function memberTierCap(m: TeamMemberDraft): TierCapability {
  const prof = m.profile ? store.state?.agent_profiles?.[m.profile] : null
  const projProvider = (pDraft.use_llm ? pDraft.ll_provider : '') || store.state?.llm?.provider || 'openai'
  const provider = prof?.llm?.provider || projProvider || 'openai'
  const model = m.ll_model.trim() || prof?.llm?.model || (pDraft.use_llm ? pDraft.ll_model.trim() : '')
    || store.state?.llm?.model || ''
  const baseUrl = (m.ll_base || '').trim() || (prof?.llm?.base_url || '').trim()
    || (pDraft.use_llm ? pDraft.ll_base.trim() : '') || store.state?.llm?.base_url || ''
  return lookupTierCapability(provider, baseUrl, model, fetchedTierCaps, savedTierCaps.value)
}
export function validTierFor(cap: TierCapability, value: string): string {
  const v = String(value || '').trim().toLowerCase()
  return cap.supported && cap.values.includes(v) ? v : ''
}
// 选项标签随语言切换更新（tNow 一次性取值，须包 computed）
export const llProviderOptions = computed(() => [
  { label: t('继承全局'), value: '' },
  { label: t('openai（兼容协议）'), value: 'openai' },
  { label: 'anthropic', value: 'anthropic' },
])
export const effLlm = () => ({
  provider: pDraft.ll_provider || store.state?.llm.provider || 'openai',
  base_url: pDraft.ll_base.trim() || store.state?.llm.base_url || '',
  // 明文密钥不再下发；留空时后端自动回退已存密钥（fetch_models/test_model 逻辑）
  api_key: pDraft.ll_key.trim(),
  model: pDraft.ll_model.trim() || store.state?.llm.model || '',
})

export async function fetchProjectModels(): Promise<void> {
  pFetching.value = true
  try {
    const eff = effLlm()
    const r = await api.models(eff)
    pModels.value = r.models
    recordModelTierCaps(fetchedTierCaps, eff.provider, eff.base_url, r.models)
    message.success(tFmt('已获取 {p0} 个模型：在「模型」框下拉选择或输入', { p0: r.models.length }))
  } catch (e: any) { message.error(e.message) }
  finally { pFetching.value = false }
}

// 仓库平台：显式选择优先，否则按 host 关键词识别（与后端 detect_repo 同规则）
export const repoPlatform = computed(() => {
  if (pDraft.repo_provider) return pDraft.repo_provider.toUpperCase()
  const m = /^https?:\/\/([^/]+)/.exec(pDraft.repo_url.trim())
  if (!m) return ''
  const host = m[1].toLowerCase()
  const hit = ['github', 'gitee', 'gitlab'].find(k => host.includes(k))
  return hit ? hit.toUpperCase() : ''
})
// 选项标签随语言切换更新（tNow 一次性取值，须包 computed）
export const repoProviderOptions = computed(() => [
  { label: t('自动识别（按 URL）'), value: '' },
  { label: 'GitHub', value: 'github' },
  { label: 'Gitee', value: 'gitee' },
  { label: t('GitLab（含自托管）'), value: 'gitlab' },
  { label: t('Gitea（含自托管）'), value: 'gitea' },
])
// 编辑对话框里回显上次自动拉取结果（状态来自 /api/state 的 issue_auto_pull）
export const repoAutoPullHint = computed(() => {
  const p = ui.projectDlg?.original
    ? store.state?.projects.find(x => x.name === ui.projectDlg?.original) : null
  const s = p?.issue_auto_pull
  if (pDraft.repo_auto_pull <= 0) return '未启用自动拉取'
  if (!s) return '尚未自动拉取（保存后生效）'
  if (s.last_error) return `上次失败：${s.last_error}`
  if (s.imported || s.skipped) return `上次：导入 ${s.imported}，跳过 ${s.skipped}`
  return '上次：无新 Issue'
})

export async function testProjectModel(): Promise<void> {
  const eff = effLlm()
  if (!eff.model) { message.warning('请先填写或选择模型名'); return }
  pTesting.value = true
  try {
    const r = await api.testModel(eff)
    message.success(r.message || t('连接成功'))
  } catch (e: any) { message.error(e.message) }
  finally { pTesting.value = false }
}

// ---- 审查 Agent：模型列表拉取 / 与任务模型的互斥校验 ----
export const rModels = ref<ModelInfo[]>([])
export const rFetching = shallowRef(false)
export const rModelOptions = computed(() => rModels.value.map(m => ({ label: m.id, value: m.id })))

// ---- Team 成员可用模型候选池（仅动态整合全局大模型、项目模型、预设池模型、审查模型与在线拉取列表，不写死任何硬编码预设） ----
export const availableTeamModelOptions = computed(() => {
  const set = new Set<string>()
  if (store.state?.llm?.model) set.add(store.state.llm.model)
  if (pDraft.ll_model?.trim()) set.add(pDraft.ll_model.trim())
  for (const m of pModels.value) {
    if (m.id) set.add(m.id)
  }
  for (const p of Object.values(store.state?.agent_profiles || {})) {
    if (p.llm?.model) set.add(p.llm.model)
  }
  if (store.state?.review_cfg?.model) set.add(store.state.review_cfg.model)
  if (pDraft.review_ll_model?.trim()) set.add(pDraft.review_ll_model.trim())
  for (const m of rModels.value) {
    if (m.id) set.add(m.id)
  }
  return Array.from(set).map(id => ({ label: id, value: id }))
})

export function getMemberModelPlaceholder(m: TeamMemberDraft): string {
  if (m.profile && store.state?.agent_profiles?.[m.profile]?.llm?.model) {
    return `继承预设（${store.state?.agent_profiles?.[m.profile]?.llm?.model}）`
  }
  if (pDraft.use_llm && pDraft.ll_model?.trim()) {
    return `继承项目（${pDraft.ll_model.trim()}）`
  }
  if (store.state?.llm?.model) {
    return `继承全局（${store.state.llm.model}）`
  }
  return '留空继承预设/全局'
}

export const memberFetchingId = shallowRef<string | null>(null)

export async function fetchMemberModels(m: TeamMemberDraft): Promise<void> {
  memberFetchingId.value = m.id
  try {
    const prof = m.profile ? store.state?.agent_profiles?.[m.profile] : null
    const provider = prof?.llm?.provider || (pDraft.use_llm ? pDraft.ll_provider : '') || store.state?.llm.provider || 'openai'
    const baseUrl = (m.ll_base || '').trim() || (prof?.llm?.base_url || '').trim()
      || (pDraft.use_llm ? pDraft.ll_base.trim() : '') || store.state?.llm.base_url || ''
    const apiKey = (m.ll_key || '').trim() || (prof?.llm?.api_key || '').trim() || pDraft.ll_key.trim()
    const r = await api.models({
      provider,
      base_url: baseUrl,
      api_key: apiKey,
      model: m.ll_model || prof?.llm?.model || pDraft.ll_model || store.state?.llm.model || '',
    })
    recordModelTierCaps(fetchedTierCaps, provider, baseUrl, r.models)
    for (const item of r.models) {
      if (item.id && !pModels.value.some(existing => existing.id === item.id)) {
        pModels.value.push(item)
      }
    }
    message.success(tFmt('已为角色「{p0}」获取 {p1} 个模型，可在专属模型下拉框选择', { p0: m.name || m.role || m.id, p1: r.models.length }))
  } catch (e: any) {
    message.error(e.message || t('获取模型列表失败'))
  } finally {
    memberFetchingId.value = null
  }
}

export function getMemberRoleTemplate(role: string): string {
  if (store.state?.role_prompt_templates?.[role]) {
    return store.state.role_prompt_templates[role]
  }
  const builtIn = store.state?.built_in_roles?.[role]
  if (builtIn?.default_prompt_template) {
    return builtIn.default_prompt_template
  }
  return ''
}

export function loadMemberTemplate(m: TeamMemberDraft): void {
  const tpl = getMemberRoleTemplate(m.role || m.id)
  if (!tpl) {
    message.warning(t('未找到该角色的内置模版'))
    return
  }
  m.extra_prompt = tpl
  message.success(tFmt('已为角色「{p0}」载入内置模版', { p0: m.name || m.role || m.id }))
}
// 生效任务模型（项目绑定优先，回退全局）：审查模型与之同名即「自审自批」禁止
export const effTaskModel = computed(() => {
  if (pDraft.use_llm && pDraft.ll_model.trim()) return pDraft.ll_model.trim()
  return store.state?.llm.model || ''
})
// 生效审查模型（项目绑定优先，回退全局审查配置）：互斥校验与占位提示共用
export const effReviewModel = computed(() => {
  if (!pDraft.use_review) return ''
  if (pDraft.review_ll_model.trim()) return pDraft.review_ll_model.trim()
  return store.state?.review_cfg?.model || ''
})
export const reviewModelConflict = computed(() => {
  if (!effReviewModel.value || !effTaskModel.value) return ''
  return effReviewModel.value.trim().toLowerCase() === effTaskModel.value.trim().toLowerCase()
    ? '审查模型不能与任务模型相同（独立模型交叉审查，禁止自审自批）' : ''
})
export const reviewKeyPlaceholder = computed(() => {
  const p = ui.projectDlg?.original
    ? store.state?.projects.find(x => x.name === ui.projectDlg?.original) : null
  return p?.review_llm?.api_key_masked
    ? `已配置（${p.review_llm.api_key_masked}），留空保持原值`
    : '审查模型服务密钥'
})

export async function fetchReviewModels(): Promise<void> {
  rFetching.value = true
  try {
    const provider = pDraft.review_ll_provider || store.state?.review_cfg?.provider || 'openai'
    const baseUrl = pDraft.review_ll_base.trim() || store.state?.review_cfg?.base_url || store.state?.llm?.base_url || ''
    const r = await api.models({
      provider,
      base_url: baseUrl,
      api_key: pDraft.review_ll_key.trim(),
      model: pDraft.review_ll_model.trim() || store.state?.review_cfg?.model || '',
    })
    rModels.value = r.models
    recordModelTierCaps(fetchedTierCaps, provider, baseUrl, r.models)
    message.success(tFmt('已获取 {p0} 个模型：在「模型」框下拉选择或输入', { p0: r.models.length }))
  } catch (e: any) { message.error(e.message) }
  finally { rFetching.value = false }
}

// ---- 结构化审查意见解析：从任务正文「## 审查结果」节提取 - [severity] file:line — msg ----
export interface ReviewIssueVm { severity: string; loc: string; message: string; id?: string }
export const reviewIssues = computed<ReviewIssueVm[]>(() => {
  const body = tDraft.description || ''
  const m = /## 审查结果([\s\S]*?)(?=\n## |$)/.exec(body)
  if (!m) return []
  const out: ReviewIssueVm[] = []
  for (const line of m[1].split('\n')) {
    const hit = /^\s*-\s*\[(blocker|major|minor)\]\s*(.+?)\s+—\s+(.+)$/.exec(line.trim())
    if (hit) {
      const idm = /\[id:([A-Za-z0-9_-]+)\]/.exec(hit[3])
      out.push({
        severity: hit[1], loc: hit[2],
        message: hit[3].replace(/\s*\[id:[^\]]+\]\s*$/, ''),
        id: idm?.[1] || '',
      })
    }
  }
  return out
})

// 新建项目时按路径自动探测技术栈预填（防抖 400ms，输入完整路径后触发）；
// 编辑项目不探测——AGENT.md 已存在，保存时不会重写
export let probeTimer: ReturnType<typeof setTimeout> | undefined
watch(() => pDraft.path, (path) => {
  if (ui.projectDlg?.original) return
  clearTimeout(probeTimer)
  const p = path.trim()
  if (!p) return
  probeTimer = setTimeout(async () => {
    try {
      const r = await api.probe(p)
      pDraft.stack = r.stack; pDraft.run = r.run; pDraft.test = r.test
    } catch { /* 目录不存在等情况：留空等用户手填 */ }
  }, 400)
})

export function browsePath(): void {
  ui.browserPick = (path: string) => { pDraft.path = path }
  ui.browserStart = pDraft.path
  ui.browserDlg = true
}

export function parsePremergeTestCommand(): string[] | null {
  const raw = pDraft.premerge_test_command.trim()
  if (!raw) return null
  try {
    const parsed: unknown = JSON.parse(raw)
    if (!Array.isArray(parsed) || parsed.length === 0
        || parsed.some(part => typeof part !== 'string' || !part.trim() || part.includes('\0'))) {
      return null
    }
    return parsed as string[]
  } catch {
    return null
  }
}

export function addCiStep(): void {
  pDraft.ci_steps.push({
    name: `step-${pDraft.ci_steps.length + 1}`,
    command: '["npm", "run", "build"]',
    timeout: 300,
    required: true,
  })
}

export function removeCiStep(index: number): void {
  pDraft.ci_steps.splice(index, 1)
}

/** CI 步骤前端校验：名称唯一、argv JSON 合法、超时 1~3600；失败返回 null。 */
export function parseCiSteps(): {
  name: string; command: string[]; timeout_seconds: number; required: boolean
}[] | null {
  const steps: { name: string; command: string[]; timeout_seconds: number; required: boolean }[] = []
  const names = new Set<string>()
  for (const s of pDraft.ci_steps) {
    const name = s.name.trim()
    if (!name || name.length > 40 || names.has(name)) return null
    names.add(name)
    let parsed: unknown
    try {
      parsed = JSON.parse(s.command.trim())
    } catch {
      return null
    }
    if (!Array.isArray(parsed) || parsed.length === 0
        || parsed.some(part => typeof part !== 'string' || !part.trim() || part.includes('\0'))) {
      return null
    }
    const timeout = Number(s.timeout)
    if (!Number.isInteger(timeout) || timeout < 1 || timeout > 3600) return null
    steps.push({ name, command: parsed as string[], timeout_seconds: timeout,
                 required: s.required !== false })
  }
  return steps
}

export function qualityExcludeList(): string[] {
  return pDraft.quality_exclude.split(/[\n,;]+/).map(s => s.trim()).filter(Boolean)
}

// ---- 第三方任务源（M5）：项目设置里的来源列表编辑 ----

export function _tsListText(v: unknown): string {
  if (Array.isArray(v)) return v.map(x => String(x)).join(', ')
  return v === undefined || v === null ? '' : String(v)
}

export function _tsSplitList(text: string): string[] {
  return String(text || '').split(/[,，;；\n]+/).map(x => x.trim()).filter(Boolean)
}

export function taskSourceToDraft(s: Record<string, any>): TaskSourceDraft {
  const filters = (s.filters && typeof s.filters === 'object') ? s.filters : {}
  const pull = (s.pull && typeof s.pull === 'object') ? s.pull : {}
  const scope = (s.scope && typeof s.scope === 'object') ? s.scope as Record<string, any> : {}
  return {
    id: String(s.id ?? ''),
    type: String(s.type ?? ''),
    label: String(s.label ?? ''),
    enabled: s.enabled !== false,
    base_url: String(s.base_url ?? ''),
    credential: '',
    credential_configured: !!s.credential_configured,
    saved: true,
    scope_object: String(scope.object ?? 'task') || 'task',
    scope_project: String(scope.execution_id ?? scope.product_id ?? scope.project_id ?? scope.project ?? ''),
    statuses_text: _tsListText(filters.statuses),
    types_text: _tsListText(filters.types ?? filters.work_item_types),
    area_path: String(filters.area_path ?? ''),
    iteration_path: String(filters.iteration_path ?? ''),
    assigned_to: String(filters.assigned_to ?? ''),
    interval_min: pull.interval_seconds ? Math.round(Number(pull.interval_seconds) / 60) : 0,
    limit: Number(pull.limit ?? 100) || 100,
    require_human_approval: !!(s.mapping && (s.mapping as any).require_human_approval),
    api_version: String((s.options && typeof s.options === 'object') ? (s.options as any).api_version ?? '' : ''),
    testing: false, test_result: '', test_ok: null,
    loading_scopes: false, scopes: [], scope_error: '',
  }
}

export function knowledgeRefToDraft(r: Record<string, any>): KnowledgeRefDraft {
  const kind = r.kind === 'url' || r.kind === 'dir' ? r.kind : 'file'
  return {
    id: String(r.id ?? ''),
    title: String(r.title ?? ''),
    description: String(r.description ?? ''),
    kind: kind as KnowledgeRefDraft['kind'],
    path: String(r.path ?? ''),
    url: String(r.url ?? ''),
    enabled: r.enabled !== false,
  }
}

export function addKnowledgeRef(): void {
  const used = new Set(pDraft.knowledge_refs.map(r => r.id))
  let i = 1
  while (used.has(`ref-${i}`)) i++
  pDraft.knowledge_refs.push({
    id: `ref-${i}`, title: '', description: '', kind: 'file',
    path: '', url: '', enabled: true,
  })
}

export function knowledgeRefPayload(r: KnowledgeRefDraft): Record<string, unknown> {
  const out: Record<string, unknown> = {
    id: r.id.trim(),
    title: r.title.trim(),
    description: r.description.trim(),
    kind: r.kind,
    enabled: r.enabled,
  }
  if (r.kind === 'url') out.url = r.url.trim()
  else out.path = r.path.trim().replace(/\\/g, '/')
  return out
}

export function validateKnowledgeRefs(): string {
  const seen = new Set<string>()
  for (const r of pDraft.knowledge_refs) {
    const id = r.id.trim()
    if (!id) return t('知识引用的 ID 不能为空')
    if (!/^[a-z0-9][a-z0-9_-]{0,39}$/.test(id)) {
      return tFmt('知识引用 ID 只能包含小写字母、数字、下划线和短横线（且以小写字母或数字开头）：{p0}', { p0: id })
    }
    if (seen.has(id)) return tFmt('知识引用 ID 重复：{p0}', { p0: id })
    seen.add(id)
    if (!r.title.trim()) return tFmt('知识引用 {p0}：请填写标题', { p0: id })
    if (r.title.trim().length > 120) return tFmt('知识引用 {p0}：标题不能超过 120 字符', { p0: id })
    if (r.description.trim().length > 300) return tFmt('知识引用 {p0}：描述不能超过 300 字符', { p0: id })
    if (r.kind === 'url') {
      const url = r.url.trim()
      if (!/^https?:\/\//i.test(url)) return tFmt('知识引用 {p0}：URL 必须是 http(s) 地址', { p0: id })
      if (/\/\/[^/@]*@/.test(url)) return tFmt('知识引用 {p0}：URL 不能包含用户名或密码', { p0: id })
    } else {
      const p = r.path.trim().replace(/\\/g, '/')
      if (!p) return tFmt('知识引用 {p0}：请填写项目内相对路径', { p0: id })
      if (p.startsWith('/') || /^[A-Za-z]:/.test(p) || p.split('/').includes('..')) {
        return tFmt('知识引用 {p0}：路径必须是项目内相对路径（不能是绝对路径或包含 ..）', { p0: id })
      }
    }
  }
  return ''
}

export function addTaskSource(): void {
  const type = store.state?.task_source_types?.[0]?.type ?? 'azure_devops'
  const prefix = type === 'zentao' ? 'zt' : 'ado'
  const used = new Set(pDraft.task_sources.map(s => s.id))
  let i = 1
  while (used.has(`${prefix}-${i}`)) i++
  pDraft.task_sources.push({
    id: `${prefix}-${i}`, type, label: '', enabled: true, base_url: '',
    credential: '', credential_configured: false, saved: false,
    scope_object: 'task', scope_project: '',
    statuses_text: '', types_text: '', area_path: '', iteration_path: '',
    assigned_to: '', interval_min: 0, limit: 100, require_human_approval: false, api_version: '',
    testing: false, test_result: '', test_ok: null, loading_scopes: false, scopes: [], scope_error: '',
  })
}

// 草稿 → 后端清洗用的 payload（保存与测试/列项目共用；credential 单独传）
export function taskSourcePayload(s: TaskSourceDraft): Record<string, unknown> {
  const out: Record<string, unknown> = {
    id: s.id.trim(), type: s.type, label: s.label.trim() || s.id.trim(),
    enabled: s.enabled, base_url: s.base_url.trim(),
  }
  const filters: Record<string, unknown> = {}
  const statuses = _tsSplitList(s.statuses_text)
  if (statuses.length) filters.statuses = statuses
  if (s.type === 'zentao') {
    // 禅道：task 按执行（execution_id）拉取；story/bug 按产品（product_id）拉取
    const obj = s.scope_object || 'task'
    const scope: Record<string, unknown> = { object: obj }
    if (s.scope_project.trim()) {
      if (obj === 'task') scope.execution_id = s.scope_project.trim()
      else scope.product_id = s.scope_project.trim()
    }
    out.scope = scope
    if (s.assigned_to.trim()) filters.assigned_to = s.assigned_to.trim()
  } else {
    if (s.scope_project.trim()) out.scope = { project: s.scope_project.trim() }
    const types = _tsSplitList(s.types_text)
    if (types.length) filters.types = types
    if (s.area_path.trim()) filters.area_path = s.area_path.trim()
    if (s.iteration_path.trim()) filters.iteration_path = s.iteration_path.trim()
    if (s.assigned_to.trim()) filters.assigned_to = s.assigned_to.trim()
  }
  if (Object.keys(filters).length) out.filters = filters
  if (s.require_human_approval) out.mapping = { require_human_approval: true }
  if (s.type !== 'zentao' && s.api_version.trim()) out.options = { api_version: s.api_version.trim() }
  out.pull = {
    interval_seconds: Math.max(0, Math.round(Number(s.interval_min) || 0)) * 60,
    limit: Math.max(1, Math.min(200, Math.round(Number(s.limit) || 100))),
  }
  return out
}

export const taskSourceTypeOptions = computed(() =>
  (store.state?.task_source_types ?? []).map(x => ({ label: x.label || x.type, value: x.type })))

export const taskSourceObjectOptions = computed(() => [
  { label: t('任务'), value: 'task' },
  { label: t('需求'), value: 'story' },
  { label: t('缺陷'), value: 'bug' },
])

export function taskSourceBasePlaceholder(s: TaskSourceDraft): string {
  return s.type === 'zentao' ? 'https://zentao.example.com' : 'https://dev.azure.com/org'
}

export function taskSourceCredentialLabel(s: TaskSourceDraft): string {
  return s.type === 'zentao' ? t('凭据（API Token 或 账号:密码）') : t('凭据（Azure DevOps 为 PAT）')
}

export function taskSourceCredentialPlaceholder(s: TaskSourceDraft): string {
  if (s.credential_configured) return t('已配置（留空保持原值）')
  return s.type === 'zentao' ? t('API Token（at_ 开头）或 账号:密码') : t('个人访问令牌 PAT')
}

export function taskSourceScopeButton(s: TaskSourceDraft): string {
  if (s.type === 'zentao') {
    return (s.scope_object || 'task') === 'task' ? t('列出执行') : t('列出产品')
  }
  return t('列出项目')
}

export function taskSourceScopeLabel(s: TaskSourceDraft): string {
  if (s.type === 'zentao') {
    return (s.scope_object || 'task') === 'task' ? t('执行（scope）') : t('产品（scope）')
  }
  return t('面板 / 项目（scope）')
}

export function taskSourceScopePlaceholder(s: TaskSourceDraft): string {
  return tFmt('先点右侧「{p0}」再选择', { p0: taskSourceScopeButton(s) })
}

export function onTaskSourceObjectChange(s: TaskSourceDraft): void {
  // 禅道切换对象后，原先选中的执行 / 产品 id 不再适用
  s.scope_project = ''
  s.scopes = []
  s.scope_error = ''
}

export function taskSourceScopeOptions(s: TaskSourceDraft): { label: string; value: string }[] {
  const opts = s.scopes.map(x => ({
    label: x.parent ? `${x.parent} / ${x.name}` : x.name, value: x.id,
  }))
  if (s.scope_project && !opts.some(o => o.value === s.scope_project)) {
    opts.unshift({ label: s.scope_project, value: s.scope_project })
  }
  return opts
}

export function _taskSourceProjectName(): string {
  return pDraft.name.trim() || ui.projectDlg?.original || ''
}

export async function testTaskSource(s: TaskSourceDraft): Promise<void> {
  const project = _taskSourceProjectName()
  if (!project) { s.test_ok = false; s.test_result = t('请先填写项目名'); return }
  if (!s.base_url.trim()) { s.test_ok = false; s.test_result = t('请先填写面板地址（base_url）'); return }
  s.testing = true; s.test_result = ''; s.test_ok = null
  try {
    const r = await api.taskSourceTest(project, taskSourcePayload(s), s.credential.trim())
    s.test_ok = true
    s.test_result = String((r as any).message || t('连接成功'))
  } catch (e: any) { s.test_ok = false; s.test_result = e.message }
  finally { s.testing = false }
}

export async function loadTaskSourceScopes(s: TaskSourceDraft): Promise<void> {
  const project = _taskSourceProjectName()
  if (!project) { s.scope_error = t('请先填写项目名'); return }
  if (!s.base_url.trim()) { s.scope_error = t('请先填写面板地址（base_url）'); return }
  s.loading_scopes = true; s.scope_error = ''
  try {
    const r = await api.taskSourceScopes(project, taskSourcePayload(s), s.credential.trim())
    s.scopes = r.scopes || []
    if (!s.scopes.length) s.scope_error = t('没有可见的项目/面板')
  } catch (e: any) { s.scope_error = e.message; s.scopes = [] }
  finally { s.loading_scopes = false }
}

export function validateTaskSources(): string {
  const seen = new Set<string>()
  for (const s of pDraft.task_sources) {
    const id = s.id.trim()
    if (!id) return t('任务来源的「来源 ID」不能为空')
    if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$/.test(id)) {
      return tFmt('任务来源 ID 只能包含字母、数字、下划线和短横线（且以字母数字开头）：{p0}', { p0: id })
    }
    if (seen.has(id)) return tFmt('任务来源 ID 重复：{p0}', { p0: id })
    seen.add(id)
    if (!s.type) return tFmt('任务来源 {p0}：请选择类型', { p0: id })
    if (!/^https?:\/\//i.test(s.base_url.trim())) {
      return tFmt('任务来源 {p0}：面板地址必须是 http(s) 地址', { p0: id })
    }
    if (!s.scope_project.trim()) {
      return s.type === 'zentao'
        ? tFmt('任务来源 {p0}：请选择执行 / 产品（先点「列出」再选）', { p0: id })
        : tFmt('任务来源 {p0}：请选择面板 / 项目（先点「列出项目」再选）', { p0: id })
    }
  }
  return ''
}

// ---------- 第三方任务源：同步预览与勾选导入（项目卡片「同步任务」弹窗） ----------
export const syncVisible = computed({
  get: () => !!ui.syncDlg,
  set: (v: boolean) => { if (!v) ui.syncDlg = null },
})
export const syncItems = shallowRef<TaskSourcePreviewItemT[]>([])
export const syncSelected = reactive<Record<string, boolean>>({})
export const syncLoading = shallowRef(false)
export const syncImporting = shallowRef(false)
export const syncError = shallowRef('')
export const syncResult = shallowRef<TaskSourceSyncResultT | null>(null)
export const syncAllChecked = computed({
  get: () => syncItems.value.length > 0 && syncItems.value.every(i => syncSelected[i.external_id]),
  set: (v: boolean) => { for (const i of syncItems.value) syncSelected[i.external_id] = v },
})
export const syncSelectedCount = computed(() =>
  syncItems.value.filter(i => syncSelected[i.external_id]).length)

watch(() => ui.syncDlg, async (dlg) => {
  syncItems.value = []
  syncError.value = ''
  syncResult.value = null
  if (!dlg) return
  syncLoading.value = true
  try {
    const r = await api.taskSourceSync(dlg.project, dlg.sourceId, { preview: true })
    syncItems.value = r.items || []
    for (const i of syncItems.value) syncSelected[i.external_id] = !i.exists
  } catch (e: any) { syncError.value = e.message }
  finally { syncLoading.value = false }
})

export function tsFmtTime(v: string): string {
  if (!v) return ''
  const d = new Date(v)
  return Number.isNaN(d.getTime()) ? v : d.toLocaleString()
}

export async function importSyncSelected(): Promise<void> {
  const dlg = ui.syncDlg
  if (!dlg) return
  const ids = syncItems.value.filter(i => syncSelected[i.external_id]).map(i => i.external_id)
  if (!ids.length) { message(t('请先勾选要导入的工作项'), 'warning'); return }
  syncImporting.value = true
  syncError.value = ''
  try {
    const r = await api.taskSourceSync(dlg.project, dlg.sourceId, { item_ids: ids })
    syncResult.value = r
    message(tFmt('导入 {p0}，跳过 {p1}，失败 {p2}', {
      p0: r.imported ?? 0, p1: r.skipped ?? 0, p2: r.failed ?? 0,
    }), (r.failed || 0) > 0 ? 'warning' : 'success')
    void refresh(true)
  } catch (e: any) { syncError.value = e.message }
  finally { syncImporting.value = false }
}

export async function saveProject(): Promise<void> {
  if (!ui.projectDlg) return
  if (pDraft.use_repo && !pDraft.repo_url.trim()) {
    pDraft.err = '已启用仓库绑定，请填写仓库 URL'
    return
  }
  // 审查模型互斥（前端第一道，后端仍强制校验）：同名直接拦截
  if (reviewModelConflict.value) {
    pDraft.err = reviewModelConflict.value
    return
  }
  if (pDraft.premerge_test_command.trim() && !parsePremergeTestCommand()) {
    pDraft.err = t('合并前复测命令必须是非空字符串组成的 JSON argv 数组，例如 ["npm", "test"]')
    return
  }
  if (pDraft.premerge_test_enabled && !parsePremergeTestCommand()) {
    pDraft.err = t('已启用合并前复测，请填写有效的 JSON argv 数组，例如 ["npm", "test"]')
    return
  }
  const ciSteps = parseCiSteps()
  if (ciSteps === null) {
    pDraft.err = t('CI 门禁步骤格式不正确：名称需唯一，命令必须是 JSON argv 数组，超时 1~3600 秒')
    return
  }
  if (pDraft.ci_enabled && ciSteps.length === 0) {
    pDraft.err = t('启用 CI 门禁时至少需要一个步骤')
    return
  }
  if (pDraft.runner === 'external' && !pDraft.harness) {
    pDraft.err = t('选择外部 Harness 时必须选择一个已在 config.yaml 注册的 Harness')
    return
  }
  const tsErr = pDraft.task_sources.length ? validateTaskSources() : ''
  if (tsErr) { pDraft.err = tsErr; return }
  const krErr = pDraft.knowledge_refs.length ? validateKnowledgeRefs() : ''
  if (krErr) { pDraft.err = krErr; return }
  const badMemberRunner = pDraft.team.enabled
    ? pDraft.team.members.find(m => m.runner === 'external' && !m.harness.trim())
    : undefined
  if (badMemberRunner) {
    pDraft.err = tFmt('成员 {p0} 选择外部 Harness 时必须选择一个已注册的 Harness', {
      p0: badMemberRunner.name || badMemberRunner.id,
    })
    return
  }
  try {
    await api.projectSave({
      name: pDraft.name.trim(), path: pDraft.path.trim(),
      tasks_dir: pDraft.tasks_dir.trim() || 'tasks',
      guide_file: pDraft.guide_file.trim() || 'AGENT.md',
      max_tasks_per_cycle: pDraft.max_tasks,
      max_agent_turns: pDraft.max_turns,
      allowed_branch: pDraft.branch.trim() || undefined,
      allowed_commands: pDraft.cmds.split(/[,，]/).map(s => s.trim()).filter(Boolean) || undefined,
      enabled: pDraft.enabled,
      // 专属模型绑定：关=清除（null）；开=只提交非空字段（其余继承全局，后端清洗）。
      // api_key 三态：未触碰不带键（后端保持原值）；触碰过按输入上报，空串=清除回继承全局
      llm: pDraft.use_llm ? {
        ...(pDraft.ll_provider ? { provider: pDraft.ll_provider } : {}),
        ...(pDraft.ll_base.trim() ? { base_url: pDraft.ll_base.trim() } : {}),
        ...(pDraft.ll_protocol ? { tool_protocol: pDraft.ll_protocol } : {}),
        ...(validTierFor(projectTierCap.value, pDraft.ll_reasoning_effort)
          ? { reasoning_effort: validTierFor(projectTierCap.value, pDraft.ll_reasoning_effort) } : {}),
        ...(llKeyTouched.value ? { api_key: pDraft.ll_key.trim() } : {}),
        ...(pDraft.ll_model.trim() ? { model: pDraft.ll_model.trim() } : {}),
      } : null,
      // 远程仓库绑定：关或 URL 空=清除；平台显式选择优先，否则后端按 URL 识别；
      // 自动拉取间隔分钟换算为秒（0=仅手动）。token/password 同三态（H2 脱敏配套）
      repo: pDraft.use_repo && pDraft.repo_url.trim() ? {
        url: pDraft.repo_url.trim(),
        ...(pDraft.repo_provider ? { provider: pDraft.repo_provider } : {}),
        ...(repoTokenTouched.value ? { token: pDraft.repo_token.trim() } : {}),
        ...(pDraft.repo_user.trim() ? { username: pDraft.repo_user.trim() } : {}),
        ...(repoPassTouched.value ? { password: pDraft.repo_pass } : {}),
        ...(pDraft.repo_auto_pull > 0
          ? { auto_pull_interval: Math.max(1, Math.round(pDraft.repo_auto_pull)) * 60 } : {}),
      } : null,
      // 第三方任务源（第三方面板单向导入）：编辑已有项目时总是上报（[] = 清空）；
      // 新建项目没有来源时不带该键。凭据三态：仅新输入的明文随保存入库，留空沿用已存引用
      ...(pDraft.task_sources.length || ui.projectDlg.original
        ? {
            task_sources: pDraft.task_sources.map(s => {
              const out = taskSourcePayload(s)
              if (s.credential.trim()) out.credential = s.credential.trim()
              return out
            }),
          }
        : {}),
      // 工具开关覆盖：关=清除（null，跟随全局）；开=全量布尔 map（后端逐项覆盖全局）
      tools: pDraft.use_tools ? { ...pDraft.tools } : null,
      // 访问权限覆盖：'' = 跟随全局（null 清除覆盖）
      permission_mode: pDraft.perm_mode || null,
      // 审查 Agent：开关（关=跟随全局 null）；模型绑定部分覆盖全局 review.llm，
      // api_key 三态同 llm；返工次数 null=跟随全局
      review_enabled: pDraft.use_review ? true : null,
      review_llm: pDraft.use_review ? {
        ...(pDraft.review_ll_provider ? { provider: pDraft.review_ll_provider } : {}),
        ...(pDraft.review_ll_base.trim() ? { base_url: pDraft.review_ll_base.trim() } : {}),
        ...(pDraft.review_ll_protocol ? { tool_protocol: pDraft.review_ll_protocol } : {}),
        ...(validTierFor(reviewTierCap.value, pDraft.review_ll_reasoning_effort)
          ? { reasoning_effort: validTierFor(reviewTierCap.value, pDraft.review_ll_reasoning_effort) } : {}),
        ...(reviewKeyTouched.value ? { api_key: pDraft.review_ll_key.trim() } : {}),
        ...(pDraft.review_ll_model.trim() ? { model: pDraft.review_ll_model.trim() } : {}),
      } : null,
      review_max_rounds: pDraft.review_rounds,
      debug_allowed_hosts: pDraft.debug_hosts_text.trim()
        ? pDraft.debug_hosts_text.split(/[\n,;]+/).map(s => s.trim()).filter(Boolean)
        : null,
      commit_and_merge: pDraft.use_cam ? pDraft.cam_enabled : null,
      premerge_test_enabled: pDraft.premerge_test_enabled,
      premerge_test_command: parsePremergeTestCommand(),
      ci: pDraft.ci_enabled || ciSteps.length
        ? { enabled: pDraft.ci_enabled, steps: ciSteps }
        : null,
      quality_gate: pDraft.quality_enabled || qualityExcludeList().length || pDraft.quality_cve_mode !== 'off'
        ? { enabled: pDraft.quality_enabled, fail_on: pDraft.quality_fail_on,
            exclude: qualityExcludeList(), cve_mode: pDraft.quality_cve_mode,
            cve_snapshot: pDraft.quality_cve_snapshot.trim() }
        : null,
      code_graph: pDraft.code_graph_mode === 'inherit' ? null : {
        enabled: pDraft.code_graph_mode === 'on',
        ...(pDraft.code_graph_max_files ? { max_files: pDraft.code_graph_max_files } : {}),
      },
      replan: pDraft.replan_mode === 'inherit' ? null : {
        enabled: pDraft.replan_mode === 'on',
        ...(pDraft.replan_max_replans ? { max_replans: pDraft.replan_max_replans } : {}),
      },
      // 外部知识引用：编辑已有项目时总是上报（[] = 清空）；新建无条目时不带该键
      ...(pDraft.knowledge_refs.length || ui.projectDlg.original
        ? { knowledge_refs: pDraft.knowledge_refs.map(r => knowledgeRefPayload(r)) }
        : {}),
      runner: pDraft.runner,
      harness: pDraft.runner === 'external' ? pDraft.harness : '',
      git_author_name: pDraft.git_author_name?.trim() || null,
      git_author_email: pDraft.git_author_email?.trim() || null,
      team: pDraft.team.enabled ? {
        enabled: true,
        execution_mode: pDraft.team.execution_mode,
        max_qa_rounds: pDraft.team.max_qa_rounds,
        max_split_depth: pDraft.team.max_split_depth,
        chain_within_cycle: pDraft.team.chain_within_cycle,
        max_chain_steps_per_cycle: pDraft.team.max_chain_steps_per_cycle,
        fallback_role: pDraft.team.fallback_role.trim() || undefined,
        members: pDraft.team.members.map(m => {
          const mObj: any = {
            id: m.id.trim(),
            profile: m.profile.trim() || undefined,
            enabled: m.enabled !== false,
            name: m.name.trim() || undefined,
            role: m.role.trim() || undefined,
            description: m.description.trim() || undefined,
            allow_test_scripts: m.allow_test_scripts,
            extra_prompt: m.extra_prompt.trim() || undefined,
            produces_code: m.produces_code ?? undefined,
            // 成员级执行器：'' = 继承项目；显式空串会清除旧覆盖（后端按显式键处理）
            runner: m.runner,
            harness: m.runner === 'external' ? m.harness.trim() : '',
          }
          const memberTier = validTierFor(memberTierCap(m), m.ll_reasoning_effort)
          if (m.ll_model.trim() || m.ll_protocol || m.ll_base.trim() || memberTier || teamMemberKeyTouched[m.id]) {
            const mLlm: any = {}
            if (m.ll_model.trim()) mLlm.model = m.ll_model.trim()
            if (teamMemberKeyTouched[m.id]) mLlm.api_key = m.ll_key.trim()
            if (m.ll_protocol) mLlm.tool_protocol = m.ll_protocol
            if (memberTier) mLlm.reasoning_effort = memberTier
            if (m.ll_base.trim()) mLlm.base_url = m.ll_base.trim()
            mObj.llm = mLlm
          }
          return mObj
        }),
      } : null,
      original_name: ui.projectDlg.original ?? undefined,
      // 新建项目时把技术栈三项写进 AGENT.md；编辑项目不传（指引已存在不重写）
      ...(ui.projectDlg.original ? {} : {
        stack: pDraft.stack.trim(), run: pDraft.run.trim(), test: pDraft.test.trim(),
      }),
    })
    message.success(ui.projectDlg.original ? t('已修改项目') : t('已新建项目'))
    ui.projectDlg = null
    navigateTo('projects')
  } catch (e: any) { pDraft.err = e.message }
  void refresh(true)
}

// ---------- 任务对话框（open 可编辑；归档/非待办以只读模式查看） ----------
export const tVisible = computed({
  get: () => !!ui.taskDlg,
  set: (v: boolean) => { if (!v) ui.taskDlg = null },
})

// ---------- 任务源 M1：批量添加 ----------
export const batchVisible = computed({
  get: () => !!ui.batchDlg,
  set: (v: boolean) => { if (!v) ui.batchDlg = null },
})
export interface BatchRow {
  title: string
  priority: string
  description: string
  source: string
}
export const batchRows = ref<BatchRow[]>([])
export const batchOptions = reactive({ skip_duplicates: true, include_archived: false })
export const batchResult = ref<BatchCreateResultT | null>(null)
export const batchBusy = ref(false)
export const batchImportBusy = ref(false)
export const batchImportInput = ref<HTMLInputElement | null>(null)
export const batchImportInfo = ref('')
export const batchImportIssues = ref<BatchCreateItemT[]>([])
export const batchBodyOpen = ref<number | null>(null)
export const BATCH_IMPORT_MAX_FILES = 50
export const BATCH_IMPORT_MAX_BYTES = 400_000

export function _blankBatchRow(): BatchRow {
  return { title: '', priority: 'P2', description: '', source: '' }
}
export function resetBatchRows(): void {
  batchRows.value = [_blankBatchRow(), _blankBatchRow(), _blankBatchRow()]
}
export function addBatchRow(): void {
  if (batchRows.value.length < 200) batchRows.value.push(_blankBatchRow())
}
export function removeBatchRow(idx: number): void {
  if (batchRows.value.length <= 1) return
  batchRows.value.splice(idx, 1)
  if (batchBodyOpen.value === idx) batchBodyOpen.value = null
  else if (batchBodyOpen.value !== null && batchBodyOpen.value > idx) batchBodyOpen.value -= 1
}
export function toggleBatchBody(idx: number): void {
  batchBodyOpen.value = batchBodyOpen.value === idx ? null : idx
}

watch(() => ui.batchDlg, (v) => {
  if (!v) return
  resetBatchRows()
  batchOptions.skip_duplicates = true
  batchOptions.include_archived = false
  batchResult.value = null
  batchImportInfo.value = ''
  batchImportIssues.value = []
  batchBodyOpen.value = null
})

export const batchPriorityOptions = [
  { label: 'P0', value: 'P0' }, { label: 'P1', value: 'P1' },
  { label: 'P2', value: 'P2' }, { label: 'P3', value: 'P3' },
  { label: 'P4', value: 'P4' },
]

export function batchRowItem(line: number) {
  return batchResult.value?.items.find(item => item.line === line)
}

export function batchItemLabel(item: { status: string; reason?: string }): string {
  if (item.status === 'created') return t('已创建')
  if (item.status === 'error') return t('失败')
  if (item.reason === 'duplicate_in_batch') return t('批内重复')
  if (item.status === 'duplicate') return t('已存在')
  return t('待创建')
}

export function triggerBatchImport(): void {
  if (batchImportBusy.value) return
  batchImportInput.value?.click()
}

export async function onBatchFiles(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ''
  const dlg = ui.batchDlg
  if (!dlg || !files.length || batchImportBusy.value) return
  if (files.length > BATCH_IMPORT_MAX_FILES) {
    message(tFmt('一次最多导入 {p0} 个文档', { p0: BATCH_IMPORT_MAX_FILES }), 'warning')
    return
  }
  const bad = files.find(f => !/\.(md|markdown)$/i.test(f.name))
  if (bad) {
    message(tFmt('仅支持 .md / .markdown 文档（{p0}）', { p0: bad.name }), 'warning')
    return
  }
  const totalBytes = files.reduce((sum, f) => sum + f.size, 0)
  if (totalBytes > BATCH_IMPORT_MAX_BYTES) {
    message(t('文档总大小不能超过 400 KB，请分批导入'), 'warning')
    return
  }
  batchImportBusy.value = true
  batchImportInfo.value = ''
  batchImportIssues.value = []
  batchResult.value = null
  batchBodyOpen.value = null
  try {
    const payload = await Promise.all(files.map(async f => ({
      name: f.name,
      content: await f.text(),
    })))
    const res = await api.taskMarkdownImport({
      project: dlg.project,
      files: payload,
      dry_run: true,
      skip_duplicates: batchOptions.skip_duplicates,
      include_archived: batchOptions.include_archived,
    })
    const addable = res.items.filter(item => item.status === 'new')
    if (batchRows.value.every(row => !row.title.trim())) batchRows.value = []
    const room = Math.max(0, 200 - batchRows.value.length)
    const accepted = addable.slice(0, room)
    for (const item of accepted) {
      batchRows.value.push({
        title: item.title,
        priority: item.priority,
        description: item.description || '',
        source: item.source || '',
      })
    }
    if (addable.length > accepted.length) {
      message(tFmt('批量添加最多 200 行，本次仅加入前 {p0} 个文档', {
        p0: accepted.length,
      }), 'warning')
    }
    if (!batchRows.value.length) resetBatchRows()
    batchImportIssues.value = res.items.filter(item => item.status !== 'new')
    batchImportInfo.value = tFmt('已识别 {p0} 个文档：加入 {p1}，重复 {p2}，失败 {p3}', {
      p0: res.total,
      p1: accepted.length,
      p2: res.skipped_count,
      p3: res.error_count,
    })
    message(batchImportInfo.value, res.error_count ? 'warning' : 'success')
  } catch (e: any) {
    message(String(e?.message || e), 'error')
  } finally {
    batchImportBusy.value = false
  }
}

export async function runBatch(): Promise<void> {
  const dlg = ui.batchDlg
  if (!dlg || batchBusy.value) return
  if (!batchRows.value.some(row => row.title.trim())) {
    message(t('请先填写任务标题'), 'warning')
    return
  }
  batchBusy.value = true
  try {
    const res = await api.taskBatchCreate({
      project: dlg.project,
      items: batchRows.value.map(row => ({
        title: row.title.trim(),
        priority: row.priority,
        description: row.description || undefined,
        source: row.source || undefined,
      })),
      skip_duplicates: batchOptions.skip_duplicates,
      include_archived: batchOptions.include_archived,
    })
    batchResult.value = res
    batchImportInfo.value = ''
    batchImportIssues.value = []
    message(tFmt('已创建 {p0}，跳过 {p1}，失败 {p2}', {
      p0: res.created_count, p1: res.skipped_count, p2: res.error_count,
    }), res.error_count ? 'warning' : 'success')
    await refresh(true)
  } catch (e: any) {
    message(String(e?.message || e), 'error')
  } finally {
    batchBusy.value = false
  }
}
// 关闭时 ui.taskDlg 被置 null，computed 会立刻翻回非只读态，导致收起动画期间
// 按钮/提示/标题闪变——打开时快照到 ref，动画期间保持最后状态
export const tReadonly = shallowRef(false)
export const tTitle = shallowRef(t('任务'))
export const tDraft = reactive({
  id: '', idLocked: false, title: '', priority: 'P2',
  labels: '', assignee: '', description: '', err: '',
  depends_on: [] as string[],
  parent_id: '',
  qa_round: 0,
  dep_state: '',
  // 执行前人工审批三态：'' = 跟随全局（未标注）/ 'must' 必等 / 'no' 不等
  approval: '' as '' | 'must' | 'no',
  // 乐观锁基准（编辑已有任务时由 /api/task 下发；保存时回传 base_version）
  versionToken: '',
})
// 409 冲突后「保留我的修改」重试标记：下次 saveTask 带 force_overwrite=true
export const tForceOverwrite = shallowRef(false)
// Phase 1：前置依赖概览（状态 / 是否归档 / 成果摘要），数据来自 /api/task
export const depTasks = ref<TaskDepT[]>([])
// 任务当前状态：评论区组件审批后会改变它（挂起/恢复），弹窗的只读态与按钮据此更新
export const tStatus = shallowRef('open')
// 评论区只读 = 归档或已终态（已完成/已取消）。执行中/受阻/待审批的任务仍可评论——
// 待审批时审批操作就在评论区里，不能跟随正文一起只读
export const commentsReadonly = computed(() => {
  const st = tStatus.value
  return !!ui.taskDlg?.readonly && (st === 'done' || st === 'cancelled')
})
export const approvalOptions = computed(() => [
  { label: t('执行前人工审批：跟随全局设置'), value: '' },
  { label: t('执行前必须人工审批'), value: 'must' },
  { label: t('执行前不需要人工审批（豁免）'), value: 'no' },
])
export function onTaskStatusChange(status: string): void {
  tStatus.value = status
  void refresh(true)
}

// 只读详情里可直接重新入队：手动停止（cancelled）、受阻、已完成（归档回迁）。
// 执行中先强制停止；待审批需在评论区同意/拒绝，不能靠改回 open 绕过审批门。
export const canRequeueDialog = computed(() => {
  if (!ui.taskDlg?.readonly || !ui.taskDlg.id) return false
  return tStatus.value === 'cancelled' || tStatus.value === 'blocked'
    || tStatus.value === 'done'
})

export async function requeueFromDialog(): Promise<void> {
  const dlg = ui.taskDlg
  if (!dlg?.id) return
  try {
    await api.taskStatus(dlg.project, dlg.id, 'open')
    message(t('已重新入队'), 'success')
    ui.taskDlg = null
    await refresh(true)
  } catch (e: any) {
    message(String(e?.message || e), 'error')
  }
}

export type DepTagType = 'success' | 'warning' | 'default' | 'error' | 'info'
export function depTag(d: TaskDepT): { type: DepTagType; label: string } {
  if (d.missing) return { type: 'error', label: '已删除' }
  const map: Record<string, { type: DepTagType; label: string }> = {
    done: { type: 'success', label: t('已完成') },
    open: { type: 'info', label: t('待执行') },
    in_progress: { type: 'warning', label: t('执行中') },
    blocked: { type: 'error', label: t('受阻') },
    cancelled: { type: 'default', label: t('已取消') },
  }
  return map[d.status] || { type: 'default', label: d.status || '未知' }
}
export function depSummary(text: string): string {
  const s = (text || '').replace(/\s+/g, ' ').trim()
  return s.length > 180 ? s.slice(0, 180) + '…' : s
}
export function openDependency(id: string): void {
  const project = ui.taskDlg?.project
  if (project && id) openTaskView(project, id)
}

// ---- 运行台账（V1-R1）：任务详情内的运行记录与回放（只读） ----
export const runList = ref<RunSummaryT[]>([])
export const runLoading = ref(false)
export const runOpen = ref('')
export const runDetail = ref<RunDetailT | null>(null)
export const runDetailLoading = ref(false)
export const runArtifact = ref('')
export const runArtifactName = ref('')
export const runError = ref('')
// SEC-01：当前展开 run 的事务记录（人工回滚入口）
export const txInfo = ref<TaskTransactionInfoT | null>(null)
export const txLoading = ref(false)
export const txRollbacking = ref(false)
// 目录迁移期间锁定回放（迁移线程可能正移动当前 run 的目录）
export const runlogBusy = computed(() => store.state?.runlog_migration?.state === 'running')

export async function loadRuns(): Promise<void> {
  const dlg = ui.taskDlg
  if (!dlg?.id) { runList.value = []; return }
  runLoading.value = true
  try {
    const r = await api.runs({ project: dlg.project, task_id: dlg.id, limit: 20 })
    runList.value = r.runs || []
  } catch {
    runList.value = []
  } finally {
    runLoading.value = false
  }
}

export async function toggleRun(r: RunSummaryT): Promise<void> {
  if (runlogBusy.value) return
  if (runOpen.value === r.run_id) {
    runOpen.value = ''; runDetail.value = null; runArtifact.value = ''
    txInfo.value = null
    return
  }
  runOpen.value = r.run_id
  runArtifact.value = ''; runArtifactName.value = ''
  runDetail.value = null
  txInfo.value = null
  runError.value = ''
  runDetailLoading.value = true
  try {
    runDetail.value = await api.runDetail(r.project || ui.taskDlg?.project || '', r.run_id)
    const hasTx = (runDetail.value.artifacts || []).some(a => a.name === 'transaction.json')
    if (hasTx) await loadTransaction(r.run_id)
  } catch (e: any) {
    runError.value = String(e?.message || e)
  } finally {
    runDetailLoading.value = false
  }
}

export async function viewRunArtifact(r: RunSummaryT, name: string): Promise<void> {
  if (runlogBusy.value) return
  try {
    runArtifactName.value = name
    runArtifact.value = await api.runArtifact(r.project || ui.taskDlg?.project || '', r.run_id, name)
  } catch (e: any) {
    runArtifact.value = `读取失败：${e?.message || e}`
  }
}

export async function loadTransaction(runId: string): Promise<void> {
  const dlg = ui.taskDlg
  if (!dlg?.id) { txInfo.value = null; return }
  txLoading.value = true
  try {
    txInfo.value = await api.taskTransaction({ project: dlg.project, id: dlg.id, run_id: runId })
  } catch {
    txInfo.value = null
  } finally {
    txLoading.value = false
  }
}

export function txIsolationLabel(value?: string): string {
  if (value === 'runner') return t('Runner 容器')
  if (value === 'appcontainer') return t('AppContainer 沙箱')
  if (value === 'command_prefix') return t('命令前缀沙箱')
  return t('仅 worktree（无 OS 隔离）')
}

export function rollbackRunTx(r: RunSummaryT): void {
  const dlg = ui.taskDlg
  if (!dlg?.id || txRollbacking.value) return
  const base = String(txInfo.value?.transaction?.base_commit || '').slice(0, 8)
  window.$dialog?.warning({
    title: t('回滚任务事务'),
    content: tFmt('将把任务 worktree 恢复到事务基线 {p0}，并删除未跟踪文件；同时终止该事务记录的进程、释放端口。已合入主工作区的改动不受影响，操作不可撤销。保留 tasks/ 与 AGENT.md。',
      { p0: base || '-' }),
    positiveText: t('确认回滚'),
    negativeText: t('取消'),
    async onPositiveClick() {
      if (!dlg?.id) return
      txRollbacking.value = true
      try {
        const res = await api.taskRollback({ project: dlg.project, id: dlg.id, run_id: r.run_id })
        message(res.message || t('已回滚'), 'success')
        await loadRuns()
        await loadTransaction(r.run_id)
        void import('../../store').then(m => m.refresh(true))
      } catch (e: any) {
        message(String(e?.message || e), 'error')
      } finally {
        txRollbacking.value = false
      }
    },
  })
}

// ---- AI 审查意见逐条裁决（接受/驳回；驳回后可按指纹在下一轮过滤）----
export const reviewIssueActing = ref('')
export const reviewRejectId = ref('')
export const reviewRejectReason = ref('')
export const reviewRequeueing = ref(false)
export const reviewBlockingRemaining = computed(() => {
  const issues = runDetail.value?.review_issues || []
  return issues.filter(i =>
    (i.severity === 'blocker' || i.severity === 'major')
    && !i.pre_existing && i.verified !== false
    && i.disposition !== 'rejected' && i.disposition !== 'withdrawn').length
})
export const reviewAllBlockingRejected = computed(() => {
  const issues = runDetail.value?.review_issues || []
  const hasBlockingRejection = issues.some(i =>
    (i.severity === 'blocker' || i.severity === 'major')
    && i.disposition === 'rejected')
  return reviewBlockingRemaining.value === 0 && hasBlockingRejection
})

export async function reloadRunDetail(r: RunSummaryT): Promise<void> {
  const dlg = ui.taskDlg
  if (!dlg?.id) return
  runDetail.value = await api.runDetail(r.project || dlg.project, r.run_id)
}

export async function disposeReviewIssue(
  r: RunSummaryT, issue: { issue_id?: string }, action: 'accept' | 'reject',
  reason = '',
): Promise<void> {
  const dlg = ui.taskDlg
  if (!dlg?.id || !issue.issue_id || reviewIssueActing.value) return
  reviewIssueActing.value = issue.issue_id
  try {
    const res = await api.reviewDisposition({
      project: r.project || dlg.project, id: dlg.id, run_id: r.run_id,
      issue_id: issue.issue_id, action, reason,
    })
    message(action === 'reject' ? t('已驳回') : t('已接受'), 'success')
    await reloadRunDetail(r)
    await loadRuns()
    if (res.all_blocking_rejected) message(t('阻断项已全部驳回，可重新入队应用驳回'), 'info')
    void import('../../store').then(m => m.refresh(true))
  } catch (e: any) {
    message(String(e?.message || e), 'error')
  } finally {
    reviewIssueActing.value = ''
    reviewRejectId.value = ''
    reviewRejectReason.value = ''
  }
}

export function startRejectReviewIssue(issue: { issue_id?: string }): void {
  reviewRejectId.value = issue.issue_id || ''
  reviewRejectReason.value = ''
}

export async function confirmRejectReviewIssue(
  r: RunSummaryT, issue: { issue_id?: string },
): Promise<void> {
  if (!reviewRejectReason.value.trim()) {
    message(t('请填写驳回理由'), 'warning')
    return
  }
  await disposeReviewIssue(r, issue, 'reject', reviewRejectReason.value.trim())
}

export function requeueAfterReject(r: RunSummaryT): void {
  const dlg = ui.taskDlg
  if (!dlg?.id || reviewRequeueing.value) return
  window.$dialog?.warning({
    title: t('重新入队（应用驳回）'),
    content: t('将把任务重新排入执行队列；下一轮审查不会再把已驳回的问题作为阻断项。任务会重新执行/复审，可能消耗 token。'),
    positiveText: t('确认重新入队'),
    negativeText: t('取消'),
    async onPositiveClick() {
      if (!dlg?.id) return
      reviewRequeueing.value = true
      try {
        await api.taskStatus(dlg.project, dlg.id, 'open')
        message(t('已重新入队'), 'success')
        await loadRuns()
        void import('../../store').then(m => m.refresh(true))
      } catch (e: any) {
        message(String(e?.message || e), 'error')
      } finally {
        reviewRequeueing.value = false
      }
    },
  })
}

export function runEventLine(e: { type: string; data: Record<string, any> }): string {
  const d = e.data || {}
  switch (e.type) {
    case 'progress': return String(d.line || '')
    case 'tool_call': return `${d.name || '?'}${d.ok ? '' : '（失败）'}${d.intercepted ? '（拦截）' : ''} ${d.ms || 0}ms ${d.preview || ''}`
    case 'tool_result': {
      const r = String(d.result || '')
      return `\n${d.name || '?'} ${d.ok ? '✓' : '✗'}\n${r.length > 1200 ? r.slice(0, 1200) + '\n…（已截断，完整内容见运行目录）' : r}`
    }
    case 'chat': {
      const ls: string[] = [`第 ${d.turn || '?'} 轮模型消息`]
      const c = String(d.content || '')
      if (c) ls.push(c.length > 1600 ? c.slice(0, 1600) + '\n…（已截断）' : c)
      const rs = String(d.reasoning || '')
      if (rs) ls.push('💭 思考：' + (rs.length > 1600 ? rs.slice(0, 1600) + '\n…（已截断）' : rs))
      const tcs = Array.isArray(d.tool_calls) ? d.tool_calls : []
      for (const tc of tcs) ls.push(`→ 计划调用 ${tc.name || '?'} ${(tc.args || '').slice(0, 300)}`)
      return ls.join('\n')
    }
    case 'model_call': return `${d.model || ''} ${d.prompt_tokens || 0}+${d.completion_tokens || 0} tokens`
    case 'review_verdict': return `${d.verdict || ''} ${d.summary || ''}`
    case 'review_start': return `model=${d.model || ''} round=${d.round || 0}`
    case 'risk_assess': return `${d.level || ''} ${d.policy || ''} ${d.files || 0} files +${d.additions || 0}/-${d.deletions || 0} ${d.digest || ''}`.trim()
    case 'risk_approval_request': return `${d.level || ''} digest=${d.digest || ''} timeout=${d.timeout_minutes || 0}m`
    case 'risk_approval_decision': return `${d.verdict || ''} ${d.level || ''} ${d.by || ''}`.trim()
    case 'commit': return `${d.hash || ''} @ ${d.branch || ''}`
    case 'merge': return `${d.mode || ''} ${d.review_verdict || ''}`
    case 'run_end': return `${d.outcome || ''} / ${d.exit_reason || ''}`
    case 'run_start': return `${d.role || ''} ${d.model || ''}`
    default: return JSON.stringify(d).slice(0, 120)
  }
}
export const PRI_OPTIONS = ['P0', 'P1', 'P2', 'P3', 'P4']
export const priOptions = computed(() => {
  const opts = PRI_OPTIONS.map(v => ({ label: v, value: v }))
  if (tDraft.priority && !PRI_OPTIONS.includes(tDraft.priority))
    opts.push({ label: tDraft.priority, value: tDraft.priority })
  return opts
})

export const activeTaskProject = computed(() =>
  ui.taskDlg ? store.state?.projects.find(x => x.name === ui.taskDlg?.project) ?? null : null)

export const projectTaskOptions = computed(() => {
  if (!activeTaskProject.value) return []
  const currentId = tDraft.id
  return (activeTaskProject.value.tasks || [])
    .filter(tk => tk.id !== currentId)
    .map(tk => ({
      label: `[${tk.priority}] ${tk.title || tk.id} (${tk.status === 'done' ? t('已完成') : tk.status})`,
      value: tk.id,
    }))
})

export const projectAssigneeOptions = computed(() => {
  const p = activeTaskProject.value
  const opts: { label: string; value: string }[] = [
    { label: t('未指派（由 PM 拆解或自动认领）'), value: '' },
  ]
  if (p && p.team_members_effective && p.team_members_effective.length > 0) {
    for (const m of p.team_members_effective) {
      opts.push({
        label: `${m.name} (${m.role})`,
        value: m.id,
      })
    }
  } else {
    opts.push(
      { label: t('项目经理 (pm)'), value: 'pm' },
      { label: t('系统架构师 (architect)'), value: 'architect' },
      { label: t('后端开发 (backend)'), value: 'backend' },
      { label: t('前端开发 (frontend)'), value: 'frontend' },
      { label: t('测试工程师 (qa)'), value: 'qa' },
      { label: t('运维/DevOps (devops)'), value: 'devops' },
      { label: t('UI 视觉审查 (ui_critic)'), value: 'ui_critic' },
      { label: t('安全审计 (security)'), value: 'security' },
    )
  }
  return opts
})

// ---- 编辑草稿本地暂存（移动端远程编辑防丢）：输入防抖 300ms 落 localStorage，
// 异常中断（来电/切后台被杀）重开时提示恢复；保存成功即清除 ----
export const DRAFT_PREFIX = 'orcsy_draft_'
export const draftKey = computed(() => {
  if (!ui.taskDlg || tReadonly.value) return ''
  return `${DRAFT_PREFIX}${ui.taskDlg.project}_${ui.taskDlg.id || 'new'}`
})
export const draftAvailable = shallowRef(false)
export let draftTimer = 0

export function saveDraft(): void {
  if (!draftKey.value || !ui.taskDlg) return
  // project/id 供整页重载（如切语言）后启动扫描定位重开；id 统一用 'new' 表示新建
  localStorage.setItem(draftKey.value, JSON.stringify({
    project: ui.taskDlg.project, id: ui.taskDlg.id || 'new',
    title: tDraft.title, priority: tDraft.priority, labels: tDraft.labels,
    assignee: tDraft.assignee, description: tDraft.description,
    depends_on: tDraft.depends_on, at: Date.now(),
  }))
}
export function clearDraft(): void {
  if (draftKey.value) localStorage.removeItem(draftKey.value)
  draftAvailable.value = false
}
export function restoreDraft(): void {
  try {
    const raw = draftKey.value ? localStorage.getItem(draftKey.value) : null
    if (!raw) return
    const d = JSON.parse(raw) as Record<string, any>
    if (typeof d.title === 'string') tDraft.title = d.title
    if (typeof d.priority === 'string') tDraft.priority = d.priority
    if (typeof d.labels === 'string') tDraft.labels = d.labels
    if (typeof d.assignee === 'string') tDraft.assignee = d.assignee
    if (typeof d.description === 'string') tDraft.description = d.description
    if (Array.isArray(d.depends_on)) tDraft.depends_on = d.depends_on
    draftAvailable.value = false
    message.success(t('已恢复未保存的草稿'))
  } catch { /* 草稿损坏按无草稿处理 */ }
}
export function discardDraft(): void {
  clearDraft()
  message.success(t('已丢弃草稿'))
}
// 弹窗内容变化防抖落草稿；首次加载（watch 里填值）不触发——用 pending 标记
export let draftPaused = true
watch(tDraft, () => {
  if (draftPaused || !draftKey.value) return
  window.clearTimeout(draftTimer)
  draftTimer = window.setTimeout(saveDraft, 300)
})

// ---- 切语言整页重载 / 异常中断后的草稿找回 ----
// ① beforeunload 同步落盘：防抖窗口（300ms）内的最后输入在页面卸载瞬间不丢；
// ② 启动时扫描未恢复草稿（带重开上下文的最新一条），提示「继续编辑」——
//    点击后打开对应任务弹窗，弹窗内自动出现既有「恢复」条（打开时检查草稿）

// ---- 移动端 Markdown 快捷工具条：一键插入常用标记，光标定位插入点 ----
export const descInputRef = ref<any>(null)

export async function mdInsert(before: string, after = ''): Promise<void> {
  const el: HTMLTextAreaElement | undefined = descInputRef.value?.textareaElRef
    ?? descInputRef.value?.$el?.querySelector?.('textarea')
  if (!el) return
  const s = el.selectionStart ?? tDraft.description.length
  const e = el.selectionEnd ?? s
  const sel = tDraft.description.slice(s, e)
  const insert = `${before}${sel}${after}`
  tDraft.description = tDraft.description.slice(0, s) + insert + tDraft.description.slice(e)
  await nextTick()
  el.focus()
  const caret = s + before.length + sel.length
  el.setSelectionRange(caret, caret)
}

watch(() => ui.taskDlg, async (dlg) => {
  if (!dlg) return
  tReadonly.value = !!dlg.readonly
  tTitle.value = tReadonly.value
    ? `查看任务 · ${dlg.project}/${dlg.id}`
    : `任务 · ${dlg.project}/${dlg.id || '新建'}`
  tDraft.err = ''
  tDraft.id = dlg.id ?? ''
  tDraft.idLocked = dlg.id != null
  tDraft.title = ''; tDraft.priority = 'P2'; tDraft.labels = ''
  tDraft.assignee = ''; tDraft.description = ''
  tDraft.depends_on = []
  tDraft.parent_id = ''
  tDraft.qa_round = 0
  tDraft.dep_state = ''
  tDraft.versionToken = ''
  depTasks.value = []
  tForceOverwrite.value = false
  tDraft.approval = ''
  tStatus.value = 'open'
  // 运行记录：重开对话框时清空，避免看到上一个任务的 run
  runList.value = []; runOpen.value = ''; runDetail.value = null
  runArtifact.value = ''; runArtifactName.value = ''; runError.value = ''
  txInfo.value = null; txLoading.value = false; txRollbacking.value = false
  // 打开即暂停草稿落盘（watch 填值期间不当作用户输入），填完再恢复
  draftPaused = true
  draftAvailable.value = false
  if (dlg.id) {
    // 先用看板缓存填，再拉全文覆盖（/api/state 描述截断 2000 字）；
    // 归档任务不在 tasks 里，从 archived 缓存找，最终以 /api/task 的全文为准
    const p = store.state?.projects.find(x => x.name === dlg.project)
    const t = p?.tasks.find(x => x.id === dlg.id) || p?.archived.find(x => x.id === dlg.id)
    if (t) {
      tDraft.title = t.title; tDraft.priority = t.priority
      // 归档任务在 /api/state 里只有 id/title/priority/status，labels 等字段缺失——
      // 未兜底会在这里抛 TypeError 中断加载，正文/运行记录都拉不到
      tDraft.labels = (t.labels || []).join(', '); tDraft.assignee = t.assignee || ''
      tDraft.description = t.description || ''
      tDraft.depends_on = t.depends_on ? [...t.depends_on] : []
      tDraft.parent_id = t.parent_id || ''
      tDraft.qa_round = t.qa_round || 0
      tDraft.dep_state = t.dep_state || ''
      tDraft.approval = t.requires_human_approval === true ? 'must'
        : t.requires_human_approval === false ? 'no' : ''
      tStatus.value = t.status || 'open'
      // 首屏先用缓存拼出依赖概览（API 返回后覆盖为带成果摘要的完整数据）
      depTasks.value = (t.depends_on || []).map((id: string) => {
        const d = p?.tasks.find(x => x.id === id) || p?.archived.find(x => x.id === id)
        return {
          id, title: d?.title || '', status: d?.status || 'missing',
          assignee: d?.assignee || '', archived: !!p?.archived.find(x => x.id === id),
          missing: !d, summary: '', qa_round: d?.qa_round || 0,
          parent_id: d?.parent_id || '',
        }
      })
    }
    try {
      const r = await api.taskFull(dlg.project, dlg.id)
      // 归档任务可能不在 /api/state 的最近归档缓存里：标题/优先级/指派一并从全文补齐
      if (r.title) tDraft.title = r.title
      if (r.priority) tDraft.priority = r.priority
      if (r.assignee) tDraft.assignee = r.assignee
      if (r.labels) tDraft.labels = r.labels.join(', ')
      if (r.description) tDraft.description = r.description
      if (r.depends_on) tDraft.depends_on = [...r.depends_on]
      if (r.dep_tasks) depTasks.value = r.dep_tasks
      if (r.parent_id) tDraft.parent_id = r.parent_id
      if (r.qa_round) tDraft.qa_round = r.qa_round
      if (r.error) tDraft.err = `注意：任务文件解析有问题 —— ${r.error}`
      if (r.requires_human_approval === true) tDraft.approval = 'must'
      else if (r.requires_human_approval === false) tDraft.approval = 'no'
      else if (typeof r.requires_human_approval === 'boolean' || 'requires_human_approval' in r) tDraft.approval = ''
      if (r.status) tStatus.value = r.status
      // 版本快照：编辑保存时回传 base_version 触发乐观锁比对
      tDraft.versionToken = r.version_token || ''
    } catch { /* 拉不到就用缓存 */ }
  }
  // 有未保存草稿则提示恢复（防来电/切后台杀进程丢输入）
  try {
    const raw = draftKey.value ? localStorage.getItem(draftKey.value) : null
    draftAvailable.value = !!(raw && !tReadonly.value)
  } catch { draftAvailable.value = false }
  // 运行台账：已有任务才拉取（新建任务尚无 run）
  if (dlg.id) void loadRuns()
  await nextTick()
  draftPaused = false
})

export async function saveTask(force = false): Promise<void> {
  if (!ui.taskDlg || tReadonly.value) return
  if (force) tForceOverwrite.value = true
  try {
    // id 留空 = 后端自动生成「优先级-标题」；title 留空则报错
    await api.taskSave({
      project: ui.taskDlg.project, id: tDraft.id.trim(),
      title: tDraft.title.trim() || tDraft.id.trim(),
      priority: tDraft.priority, status: 'open',
      labels: tDraft.labels.split(/[,，]/).map(s => s.trim()).filter(Boolean),
      assignee: tDraft.assignee.trim(),
      depends_on: tDraft.depends_on,
      description: tDraft.description,
      // 执行前人工审批三态：'' 显式传 null = 清除标注（跟随全局）
      requires_human_approval: tDraft.approval === 'must' ? true
        : tDraft.approval === 'no' ? false : null,
      // 乐观锁：编辑已有任务带 base_version 比对；409 后明确选择覆盖才带 force
      ...(tDraft.versionToken && !force ? { base_version: tDraft.versionToken } : {}),
      ...(force ? { force_overwrite: true } : {}),
    })
    message.success(t('任务已保存'))
    clearDraft()
    ui.taskDlg = null
  } catch (e: any) {
    if (e instanceof ConflictError) {
      tDraft.err = ''
      const latest: Record<string, any> = e.latestTask || {}
      ;(window as any).$dialog?.warning({
        title: t('任务已被修改'),
        content: `${e.message}\n\n${t('当前最新状态：')}[${latest.priority || '?'}] ${latest.title || latest.id || ''}`
          + tFmt('（{p0}）。\n\n选择「保留我的修改」将覆盖最新内容；「采用最新状态」会放弃本页未保存的输入。', { p0: latest.status || '?' }),
        positiveText: t('保留我的修改'),
        negativeText: t('采用最新状态'),
        onPositiveClick() { void saveTask(true) },
        onNegativeClick() {
          // 载入最新内容：放弃本页输入，以服务端最新为准
          if (latest.title != null) tDraft.title = latest.title
          if (latest.priority != null) tDraft.priority = latest.priority
          if (latest.description != null) tDraft.description = latest.description
          if (Array.isArray(latest.depends_on)) tDraft.depends_on = [...latest.depends_on]
          if (latest.assignee != null) tDraft.assignee = latest.assignee
          if (latest.labels) {
            tDraft.labels = Array.isArray(latest.labels)
              ? latest.labels.join(', ') : String(latest.labels)
          }
          tDraft.versionToken = latest.version_token || ''
          tForceOverwrite.value = false
          tDraft.err = '已载入最新任务内容，请核对后再保存'
        },
      })
      return
    }
    tDraft.err = e.message
  }
  void refresh(true)
}

// ---------- 手机连接向导（移动端远程访问） ----------
// 枚举本机可达地址（局域网直连/公网域名/回环）+ 扫码二维码；后端 /api/system/endpoints
// 免登录，二维码 /api/system/qr 需登录（桌面端此刻必然已登录）。
// 仅监听 127.0.0.1 时：不渲染打不开的回环二维码，改为展示「开放手机访问」操作指引
export const cVisible = computed({
  get: () => ui.connectDlg,
  set: (v: boolean) => { ui.connectDlg = v },
})
export const cEndpoints = shallowRef<{ name: string; url: string; active?: boolean }[]>([])
export const cAuthRequired = shallowRef(false)
export const cAllLoopback = shallowRef(false)
export const cHint = shallowRef('')
export const cLoading = shallowRef(false)
export const cQrSvg = shallowRef('')
export const cSelected = shallowRef('')
export const cEnableChecked = shallowRef(false)

watch(() => ui.connectDlg, async (show) => {
  if (!show) return
  cLoading.value = true
  cQrSvg.value = ''
  cSelected.value = ''
  try {
    const r = await api.systemEndpoints()
    cEndpoints.value = r.endpoints || []
    cAuthRequired.value = r.auth_required
    cAllLoopback.value = r.all_loopback === true
    cHint.value = r.hint || ''
    cPasswordConfigured.value = r.password_configured === true
    // 二维码默认地址：公网域名 → 可达局域网地址；仅回环可达时不选（改出指引卡片）
    const actives = cEndpoints.value.filter(e => e.active !== false)
    const prefer = actives.find(e => e.url.startsWith('https://'))
      || actives.find(e => !e.url.includes('127.0.0.1'))
    await selectEndpoint(prefer?.url || '')
  } catch (e: any) { message.error(e.message) }
  finally { cLoading.value = false }
})

export async function selectEndpoint(url: string): Promise<void> {
  cSelected.value = url
  cQrSvg.value = ''
  if (!url) return
  try { cQrSvg.value = await api.systemQr(url) } catch { cQrSvg.value = '' }
}

export function clickEndpoint(e: { name: string; url: string; active?: boolean }): void {
  if (e.active === false) {
    message.warning(t('该地址未开放：可勾选上方「一键开放手机访问」自动改配置并重启。'))
    return
  }
  void selectEndpoint(e.url)
}

// ---- 一键开放手机访问：打勾 → 确认 → 改配置落盘（host=0.0.0.0 + 密码）→ 自动重启 ----
// 复用 /api/config（settings_service 落盘 + PBKDF2 密文存储）与 /api/app-restart +
// 自更新同款「重启等待」UI（遮罩 + 应用回归自动 reload）。生成的访问密码暂存
// sessionStorage：重启 reload 后登录页横幅再展示一次（配置里只存密文，不可找回）
export const cEnableBusy = shallowRef(false)
export const cEnabled = shallowRef(false)      // 配置已保存（等待重启生效）
export const cPasswordConfigured = shallowRef(false)
export const cEnableNote = shallowRef('')

export function genPassword(): string {
  // 无歧义字母表（去 0/O/1/l/I）：手机手抄也认得出的 12 位强密码（CSPRNG）
  const chars = '23456789abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ'
  const rnd = crypto.getRandomValues(new Uint32Array(12))
  return Array.from(rnd, n => chars[n % chars.length]).join('')
}

export function onEnableToggle(on: boolean): void {
  if (!on || cEnableBusy.value || cEnabled.value) return
  // 未配置登录密码时自动生成一个（沿用现有密码时留空 = 不改）
  const pwd = cPasswordConfigured.value ? '' : genPassword()
  // 两种分支都走翻译；未配置密码时把一次性密码作为参数注入，避免普通引号下的字面量 ${pwd}
  const body = cPasswordConfigured.value
    ? t('看板将监听所有网络接口（web.host: 0.0.0.0），并沿用现有登录密码。')
    : tFmt('看板将绑定全部网卡（web.host: 0.0.0.0），并设置访问密码：\n\n{p0}\n\n请先复制保存该密码（手机登录要用；配置里只存密文，此弹窗关闭后不可再查看，重启后登录页会再提示一次）。', { p0: pwd })
  window.$dialog?.warning({
    title: t('开放手机局域网访问？'),
    content: body
      + t('\n\n配置保存后应用会自动重启（数秒离线），重启后重新打开本向导即可看到可扫码的局域网地址。'),
    positiveText: t('开启并自动重启'),
    negativeText: t('取消'),
    onPositiveClick() { void doEnable(pwd) },
    onNegativeClick() { cEnableChecked.value = false },
    onClose() { cEnableChecked.value = false },
  })
}

export async function doEnable(pwd: string): Promise<void> {
  cEnableBusy.value = true
  try {
    // settings_service 分块保存：只带 web 键，其余配置项保持原值不动
    await api.config({ web: { host: '0.0.0.0', ...(pwd ? { auth_password: pwd } : {}) } })
    cEnabled.value = true
    cEnableNote.value = ''
    if (pwd) {
      // 新密码只此一次明文：暂存 sessionStorage，重启 reload 后登录页横幅再提示
      sessionStorage.setItem('orcsyMobilePwd', pwd)
    }
    try {
      await api.restartApp()
      beginRestartWait(undefined, 'restart')  // 遮罩 + 探测应用回归后自动 reload（登录页横幅提示密码）
    } catch (e: any) {
      // 源码/Docker 部署不支持程序内重启：配置已落盘，指引用户手动重启
      cEnableNote.value = '配置已保存，但程序内重启不可用（'
        + (e.message || '当前部署方式') + '）——请手动重启 Orcsy 后生效。'
    }
  } catch (e: any) {
    cEnableChecked.value = false
    message.error(e.message || t('开启失败'))
  } finally { cEnableBusy.value = false }
}

export async function copyEndpoint(url: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(url)
    message.success(t('已复制访问地址'))
  } catch { message.error('复制失败，请长按地址手动复制') }
}

// ---------- 人工把关提交 ----------
// 已改为独立「人工把关提交」页（views/CommitView.vue，路由 /#/commit?project=xxx）：
// 左侧改动文件清单 + 右侧 diff 对比。入口 openCommitDlg() 直接路由跳转，不在此弹窗。

// ---------- AGENT.md 编辑 ----------
export const gVisible = computed({
  get: () => !!ui.guideDlg,
  set: (v: boolean) => { if (!v) ui.guideDlg = null },
})
export const gDraft = reactive({ file: '', content: '', err: '' })
watch(() => ui.guideDlg, async (dlg) => {
  if (!dlg) return
  gDraft.err = ''; gDraft.content = ''; gDraft.file = ''
  try {
    const r = await api.guide(dlg.project)
    gDraft.file = r.file; gDraft.content = r.content
  } catch (e: any) { gDraft.err = e.message }
})

export async function saveGuide(): Promise<void> {
  if (!ui.guideDlg) return
  try {
    await api.guideSave(ui.guideDlg.project, gDraft.content)
    message.success(t('指引已保存'))
    ui.guideDlg = null
  } catch (e: any) { gDraft.err = e.message }
  void refresh(true)
}

// ---------- 技能 新建/编辑（内容存于技能库，不落项目目录） ----------
export const kVisible = computed({
  get: () => !!ui.skillDlg,
  set: (v: boolean) => { if (!v) ui.skillDlg = null },
})
export const kDraft = reactive({
  original: null as string | null,
  name: '', description: '', scope: 'global', enabled: true, body: '', err: '',
})
export const scopeOptions = computed(() => [
  { label: t('全局（所有项目生效）'), value: 'global' },
  ...(store.state?.projects || []).map(p => ({ label: tFmt('仅 {p0}', { p0: p.name }), value: p.name })),
])
watch(() => ui.skillDlg, async (dlg) => {
  if (!dlg) return
  kDraft.err = ''; kDraft.original = dlg.original
  kDraft.name = ''; kDraft.description = ''; kDraft.scope = 'global'
  kDraft.enabled = true; kDraft.body = ''
  if (dlg.original) {
    try {
      const r = await api.skillGet(dlg.original)
      kDraft.name = r.name; kDraft.description = r.description
      kDraft.scope = r.scope || 'global'; kDraft.enabled = r.enabled
      kDraft.body = r.body
      if (r.error) kDraft.err = `注意：SKILL.md 解析有问题 —— ${r.error}`
    } catch (e: any) { kDraft.err = e.message }
  }
})

export async function saveSkill(): Promise<void> {
  if (!ui.skillDlg) return
  try {
    await api.skillSave({
      original_name: kDraft.original ?? undefined,
      name: kDraft.name.trim(),
      description: kDraft.description.trim(),
      scope: kDraft.scope,
      enabled: kDraft.enabled,
      body: kDraft.body,
    })
    message.success(kDraft.original ? t('技能已保存') : t('技能已新建'))
    ui.skillDlg = null
  } catch (e: any) { kDraft.err = e.message }
  void refresh(true)
}

// ---------- 扫描 AI 工具技能（批量勾选导入） ----------
export interface ScanSkill { name: string; description: string; path: string; exists: boolean }
export interface ScanSource { tool: string; path: string; skills: ScanSkill[] }

export const scanVisible = computed({
  get: () => ui.skillScanDlg,
  set: (v: boolean) => { ui.skillScanDlg = v },
})
export const scanSources = ref<ScanSource[]>([])
export const scanChecked = ref<Record<string, boolean>>({})
export const scanning = shallowRef(false)
export const importing = shallowRef(false)
export const scanErr = shallowRef('')

export const allScanSkills = computed(() => scanSources.value.flatMap(s => s.skills))
export const checkedPaths = computed(() =>
  allScanSkills.value
    .filter(k => scanChecked.value[k.path]).map(k => k.path))

// 全选 / 反选：批量勾选多个工具目录下扫描到的技能（已导入的后端会跳过）
export function checkAll(): void {
  const checked: Record<string, boolean> = {}
  for (const k of allScanSkills.value) checked[k.path] = true
  scanChecked.value = checked
}
export function invertChecked(): void {
  const checked: Record<string, boolean> = {}
  for (const k of allScanSkills.value) checked[k.path] = !scanChecked.value[k.path]
  scanChecked.value = checked
}

watch(scanVisible, async (v) => {
  if (!v) return
  scanErr.value = ''
  scanning.value = true
  scanSources.value = []
  try {
    const r = await api.skillScan()
    scanSources.value = r.sources || []
    // 默认勾选尚未导入的技能
    const checked: Record<string, boolean> = {}
    for (const s of scanSources.value)
      for (const k of s.skills) checked[k.path] = !k.exists
    scanChecked.value = checked
  } catch (e: any) { scanErr.value = e.message }
  finally { scanning.value = false }
})

export async function importChecked(): Promise<void> {
  if (!checkedPaths.value.length) return
  importing.value = true
  try {
    const r = await api.skillImportBatch(checkedPaths.value)
    message.success(r.message || t('已导入'))
    ui.skillScanDlg = false
  } catch (e: any) { scanErr.value = e.message }
  finally { importing.value = false }
  void refresh(true)
}

// ---------- 目录选择器 ----------
export const bVisible = computed({
  get: () => ui.browserDlg,
  set: (v: boolean) => { ui.browserDlg = v },
})
export const bStack = ref<DirListing | null>(null)
export const bManual = shallowRef('')
export const bNewFolder = shallowRef('')
export const bErr = shallowRef('')

export async function browseTo(path: string): Promise<void> {
  try {
    bStack.value = await api.browse(path)
    bErr.value = ''
  } catch (e: any) { bErr.value = e.message }
}
watch(bVisible, (v) => {
  if (v) { bManual.value = ui.browserStart; bNewFolder.value = ''; void browseTo(ui.browserStart || '') }
})
export function pickPath(): void {
  const v = bManual.value.trim() || bStack.value?.path || ''
  if (v) ui.browserPick?.(v)
  ui.browserDlg = false
}
// 文件选择模式：点击列表里的文件即确认返回（目录仍可进入）
export function pickFile(f: string): void {
  ui.browserPick?.(f)
  ui.browserDlg = false
}

// 在当前浏览的目录下新建文件夹，成功后自动进入
export async function newFolder(): Promise<void> {
  const name = bNewFolder.value.trim()
  if (!name) { message.warning('请输入文件夹名称'); return }
  const base = bStack.value?.path || ''
  if (!base) { message.warning('请先进入一个盘符或目录'); return }
  const sep = base.endsWith('\\') || base.endsWith('/') ? '' : '\\'
  try {
    const r = await api.mkdir(base + sep + name)
    message.success(t('已创建 ') + r.path)
    bNewFolder.value = ''
    await browseTo(r.path)
  } catch (e: any) { message.error(e.message) }
}

export { api }
export { PRI_COLOR }
export { isMobile, viewportHeight }
export { miIcon }
export { beginRestartWait, navigateTo, openTaskView, refresh, ui, store }
export { t, tFmt }
export { lookupTierCapability, recordModelTierCaps, tierHintText, tierSelectOptions }
export { ProjectFormSection, ProviderHelp, TaskComments }


export function initDialogsState(): void {
  const messageApi = useMessage()
  const bridge = ((content: string, type: 'success' | 'warning' | 'error' | 'info' = 'info') => {
    (messageApi as any)[type]?.(content)
  }) as any
  Object.assign(bridge, messageApi)
  message = bridge
  ;(window as any).$message = message
  ;(window as any).$dialog = useDialog() as any
  onMounted(() => {
      window.addEventListener('beforeunload', () => {
        if (ui.taskDlg && !tReadonly.value && !draftPaused && draftKey.value) {
          window.clearTimeout(draftTimer)
          saveDraft()
        }
      })
      // 延后一拍再扫：避开首屏渲染与初始加载提示
      window.setTimeout(() => {
        try {
          let found: { project: string; id: string; at: number } | null = null
          for (let i = 0; i < localStorage.length; i++) {
            const k = localStorage.key(i)
            if (!k || !k.startsWith(DRAFT_PREFIX)) continue
            let d: Record<string, any>
            try { d = JSON.parse(localStorage.getItem(k) || '{}') } catch { continue }
            // 只提示带重开上下文的草稿（project/id 字段本次新增；旧草稿仍走弹窗内手动恢复）
            if (typeof d.project !== 'string' || !d.project) continue
            const at = typeof d.at === 'number' ? d.at : 0
            if (!found || at > found.at) found = { project: d.project, id: String(d.id ?? 'new'), at }
          }
          if (!found) return
          const target = found
          window.$dialog?.warning({
            title: t('检测到未完成的任务草稿'),
            content: tFmt('项目「{p0}」有一份未保存的任务草稿（{p1}），是否继续编辑？',
              { p0: target.project, p1: target.id === 'new' ? t('新建任务') : target.id }),
            positiveText: t('继续编辑'),
            negativeText: t('稍后再说'),
            onPositiveClick() {
              ui.taskDlg = target.id === 'new'
                ? { project: target.project, id: null }
                : { project: target.project, id: target.id }
            },
          })
        } catch { /* 扫描失败按无草稿处理 */ }
      }, 800)
  })
}
