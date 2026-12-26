<script setup lang="ts">
import { NAutoComplete, NButton, NCard, NCheckbox, NDynamicTags, NInput, NInputNumber, NModal, NProgress, NSelect, NSwitch, NTag, NTabs, NTabPane, NTooltip } from 'naive-ui'
import { computed, nextTick, onUnmounted, reactive, ref, shallowRef, watch } from 'vue'
import { api, type AppStateT, type AuditEntryT, type HarnessPresetT, type MirrorRowT, type ModelInfo } from '../api'
import { beginRestartWait, openDirBrowser, settingsSection, store } from '../store'
import { cmpVersion, fmtTokens, fmtVer } from '../utils'
import { miIcon } from '../mi'
import { tNow as it, tFmt } from '../lang'
import { lookupTierCapability, recordModelTierCaps, tierHintText, tierSelectOptions, type ReasoningEffort, type TierCapability } from '../modelTiers'
import ProviderHelp from '../components/ProviderHelp.vue'
import ProviderPermissionHelp from '../components/ProviderPermissionHelp.vue'

const message = () => window.$message
// 本会话内从厂商模型列表拿到的档位能力（按 provider|base_url|model 缓存）
const fetchedTierCaps = reactive<Record<string, TierCapability>>({})

const secretStore = computed(() => store.state?.secret_store)
const secretStoreLabel = computed(() => {
  const backend = secretStore.value?.backend
  if (backend === 'keyring') return it('OS 凭据库（Windows Credential Manager / macOS Keychain / Linux Secret Service）')
  if (backend === 'file') return it('0600 文件降级（headless/Docker）')
  if (backend === 'env') return it('环境变量注入（只读）')
  return it('未初始化')
})
const runnerHealth = computed(() => store.state?.runner_health)
const runnerHealthLabel = computed(() => {
  const h = runnerHealth.value
  if (!h || !h.configured) return it('本地模式（未配置独立 Runner）')
  if (h.available) return tFmt('可用（{p0}，{p1} ms）', { p0: h.label, p1: h.latency_ms })
  return tFmt('不可用：{p0}', { p0: h.error || it('连接失败') })
})
// Runner 模式下「项目代码留在 App 进程内执行」的策略：默认拒绝；显式放行等于绕过 Runner 隔离，标红提醒
const appSideExecLabel = computed(() => runnerHealth.value?.app_side_exec === 'allowed'
  ? it('已放行（项目命令可在 App 进程内运行，绕过 Runner 隔离）')
  : it('已拒绝（后台开发服务、外部 Harness、CI 门禁等尚未迁移到 Runner 的路径不会在 App 内执行）'))

// ---- 功能分区：左侧「一级分类 → 子项」菜单，右侧只渲染当前分区（懒加载） ----
// key 与 settingsSection 联动（跨视图跳转定位，如看板「设置」按钮直达对应分区）
interface SettingItem { key: string; label: string; icon: string; desc: string }
interface SettingGroup { key: string; label: string; icon: string; items: SettingItem[] }

const SETTING_GROUPS: SettingGroup[] = [
  {
    key: 'model', label: '模型与团队', icon: 'smart_toy',
    items: [
      { key: 'llm', label: '大模型接入', icon: 'smart_toy',
        desc: 'OpenAI 兼容协议覆盖 DeepSeek / GLM / Kimi / 通义 / Ollama 等；保存后立即生效。' },
      { key: 'profiles', label: '多模型项目小组 (Team)', icon: 'group',
        desc: '配置 PM / 系统架构师 / 后端 / 前端 / QA 等角色专属大模型与 API Key 预设池，供各项目 Team 引用。' },
      { key: 'review', label: '任务审查（Review Agent）', icon: 'rate_review',
        desc: '独立模型合并前审查任务成果；未配置审查模型时审查未启用。' },
      { key: 'comments', label: '任务评论与 @Agent', icon: 'forum',
        desc: '评论区 @成员征求只读意见的开关与并发/预算上限；超额自动排队或拒绝。' },
    ],
  },
  {
    key: 'runtime', label: '运行与成本', icon: 'schedule',
    items: [
      { key: 'sched', label: '调度与看板', icon: 'schedule',
        desc: '扫描间隔、并行数与日志保留（orcsy.log）保存后立即生效；看板端口下次启动生效；运行台账保留期在「数据与合规」。' },
      { key: 'budget', label: '预算与成本', icon: 'savings',
        desc: '任务级 token/成本上限与项目当日上限；超限停止执行，未配置单价时只算 token。' },
      { key: 'conc', label: '子代理并发预算', icon: 'bolt',
        desc: '限制真正打给厂商的在途请求数；撞 429 自动对半降并发，成功后逐步爬回。保存后立即生效。' },
      { key: 'resilience', label: '熔断与恢复', icon: 'health_and_safety',
        desc: '连续失败或窗口失败率超阈值时暂停项目领取新任务；默认人工在看板恢复。' },
      { key: 'providers', label: '审批 Provider', icon: 'key',
        desc: '可视化配置 GitLab / GitHub / 飞书 / 钉钉等外部审批 Provider；密钥只显示掩码。' },
      { key: 'risk', label: '风险审批', icon: 'verified_user',
        desc: '高风险合入前需看板人工批准；Phase 1 为单机单审批人，API Key 不可代批。' },
      { key: 'git', label: 'Git 自动化', icon: 'commit',
        desc: '任务完成后的自动提交与合并策略、Agent 提交作者身份；项目级可覆盖。' },
    ],
  },
  {
    key: 'data', label: '数据与合规', icon: 'security',
    items: [
      { key: 'masking', label: '数据脱敏', icon: 'security',
        desc: '启用后，在模型请求正文发送前本地替换识别到的敏感值；映射表仅保存在任务内存中，结束后清除。' },
      { key: 'runlog', label: '运行台账', icon: 'receipt_long',
        desc: '每个任务一轮执行留一份可回放证据（事件 / diff / 测试 / 审查 / 用量）；保存后立即生效。orcsy.log 的保留在「调度与看板」。' },
      { key: 'audit', label: '审计日志', icon: 'history',
        desc: '登录、任务/项目/设置变更、提交确认与 API Key 写调用留痕；只读，不记录密钥与正文。' },
      { key: 'backup', label: '备份与归档', icon: 'archive',
        desc: '配置备份与项目任务归档的存储目标（local / WebDAV / S3 兼容）；保存后立即生效。' },
    ],
  },
  {
    key: 'tools', label: '工具与网络', icon: 'handyman',
    items: [
      { key: 'tools', label: 'Agent 工具与访问权限', icon: 'handyman',
        desc: '全局工具开关、命令白名单与访问权限模式；项目未覆盖时按这里生效。' },
      { key: 'mirrors', label: '镜像源管理与测速选源', icon: 'sync_alt',
        desc: 'Agent 装环境/拉依赖前测速，哪个快用哪个。' },
      { key: 'egress', label: '出网白名单', icon: 'lan',
        desc: '应用自身的 HTTP 请求（模型/Issue/镜像/更新/网页抓取）只允许访问白名单主机；请求被拒绝时写入审计日志。' },
    ],
  },
  {
    key: 'app', label: '通知与应用', icon: 'notifications',
    items: [
      { key: 'notify', label: '提醒设置', icon: 'notifications',
        desc: '任务完成/受阻时提醒；手动停止不打扰。保存后立即生效。' },
      { key: 'alerts', label: '告警通知', icon: 'campaign',
        desc: '任务完成/受阻/审查退回、待审批、熔断与预算暂停时，通过邮件或 Webhook 推送给人；可设冷却与重复提醒间隔。' },
      { key: 'app', label: '应用', icon: 'settings',
        desc: '更新源、自更新检查、看板访问密码与开机自启动。' },
    ],
  },
]

const SECTION_GROUP: Record<string, string> = Object.fromEntries(
  SETTING_GROUPS.flatMap(g => g.items.map(it => [it.key, g.key])))
const SECTION_LABEL: Record<string, string> = Object.fromEntries(
  SETTING_GROUPS.flatMap(g => g.items.map(it => [it.key, it.label])))
const openGroups = reactive<Record<string, boolean>>({})

// ---- 设置页功能搜索：分区 + 常用开关/字段的统一索引 ----
// match 是页面里真实出现的 label/开关文案；跳转后按文案找 DOM 并高亮，
// 不依赖给每个控件手工加 id（设置项多且模板会调整）。
interface SettingSearchItem {
  id: string
  section: string
  label: string
  match?: string
  aliases?: string
  desc?: string
  tab?: 'tools' | 'commands' | 'debug' | 'perms'
}

const SETTING_SEARCH_OPTIONS: SettingSearchItem[] = [
  { id: 'llm-key', section: 'llm', label: 'API Key', match: 'API Key', aliases: 'key 密钥 凭据 鉴权' },
  { id: 'llm-model', section: 'llm', label: '模型 model', match: '模型 model', aliases: '模型名 大模型' },
  { id: 'llm-base', section: 'llm', label: 'API 地址 base_url', match: 'API 地址 base_url', aliases: '接口 地址 代理' },
  { id: 'llm-context', section: 'llm', label: '上下文窗口', match: '上下文窗口 max_context_tokens', aliases: 'context 上下文长度' },
  { id: 'llm-timeout', section: 'llm', label: '请求超时', match: '请求超时', aliases: 'timeout 超时' },
  { id: 'llm-retry', section: 'llm', label: '厂商故障重试', match: '厂商故障重试次数', aliases: '重试 冷却 429 5xx retry cooldown' },
  { id: 'llm-thinking', section: 'llm', label: '请求侧开启模型思考', match: '请求侧开启模型思考', aliases: 'thinking 思考 推理' },
  { id: 'llm-tier', section: 'llm', label: '模型推理档位', match: '模型推理档位', aliases: 'reasoning_effort effort tier 档位 推理强度' },
  { id: 'llm-protocol', section: 'llm', label: '工具调用协议', match: '工具调用协议', aliases: 'function calling tool_protocol' },
  { id: 'llm-extra', section: 'llm', label: '扩展请求体 extra_body', match: '扩展请求体 extra_body', aliases: 'extra_body 请求体' },
  { id: 'profiles-team', section: 'profiles', label: '多模型项目小组', match: '多模型项目小组', aliases: 'team profiles 角色预设 小组' },
  { id: 'profiles-prompt', section: 'profiles', label: '角色专属补充提示词', match: '角色专属补充提示词', aliases: 'prompt 提示词' },
  { id: 'review-enabled', section: 'review', label: '启用审查', match: '启用审查', aliases: 'review 审查开关' },
  { id: 'review-model', section: 'review', label: '审查模型', match: '审查模型 model', aliases: 'reviewer 审查大模型' },
  { id: 'review-security', section: 'review', label: '独立安全审查轮', match: '独立安全审查轮', aliases: '安全审查 密钥扫描 CVE' },
  { id: 'review-test', section: 'review', label: '审查可执行测试命令', match: '审查可执行测试命令', aliases: '测试命令 审查执行' },
  { id: 'review-squash', section: 'review', label: '返工通过后收敛提交', match: '返工通过后收敛提交', aliases: 'squash 合并提交' },
  { id: 'review-turns', section: 'review', label: '单次审查轮数上限', match: '单次审查轮数上限', aliases: 'max_turns 轮数' },
  { id: 'review-rounds', section: 'review', label: '返工审查轮数上限', match: '返工审查轮数上限', aliases: 'max_review_rounds 返工' },
  { id: 'comments-enabled', section: 'comments', label: '启用评论区 @Agent', match: '启用评论区', aliases: '评论 @成员 mention' },
  { id: 'comments-concurrency', section: 'comments', label: '评论 @Agent 并发上限', match: '全局在途 @Agent 运行数上限', aliases: '并发 评论 agent' },
  { id: 'sched-interval', section: 'sched', label: '扫描间隔', match: '扫描间隔', aliases: 'interval 调度 扫描' },
  { id: 'sched-parallel', section: 'sched', label: '并行 Agent 数', match: '并行 Agent 数', aliases: 'parallel 并行' },
  { id: 'sched-port', section: 'sched', label: '看板端口', match: '看板端口', aliases: 'port 端口 看板' },
  { id: 'sched-log-retention', section: 'sched', label: '日志保留', match: '日志保留', aliases: 'log 日志 归档' },
  { id: 'sched-log-size', section: 'sched', label: '日志总占用上限', match: '日志总占用上限', aliases: 'log 大小 上限' },
  { id: 'sched-log-level', section: 'sched', label: '日志级别', match: '日志级别', aliases: 'log level 调试' },
  { id: 'budget-enabled', section: 'budget', label: '启用预算硬闸', match: '启用预算硬闸', aliases: 'budget 预算 限额' },
  { id: 'budget-task-tokens', section: 'budget', label: '单任务 token 上限', match: '单任务 token 上限', aliases: 'token 预算 单任务' },
  { id: 'budget-project-tokens', section: 'budget', label: '项目当日 token 上限', match: '项目当日 token 上限', aliases: '每日 项目 预算' },
  { id: 'budget-cost', section: 'budget', label: '单任务成本上限', match: '单任务成本上限', aliases: '费用 成本 金额' },
  { id: 'budget-price', section: 'budget', label: '模型单价表', match: '模型单价表', aliases: '价格 单价 缓存价格' },
  { id: 'conc-max', section: 'conc', label: '最大并发请求数', match: '最大并发请求数', aliases: '并发 请求 429' },
  { id: 'conc-adaptive', section: 'conc', label: '自适应降速', match: '按 429 / Retry-After 自适应降速', aliases: '429 retry 限流' },
  { id: 'resilience-enabled', section: 'resilience', label: '启用失败熔断', match: '启用失败熔断', aliases: '熔断 失败 暂停' },
  { id: 'resilience-threshold', section: 'resilience', label: '连续失败阈值', match: '连续失败阈值', aliases: '失败率 阈值' },
  { id: 'resilience-recover', section: 'resilience', label: '窗口结束后自动恢复', match: '窗口结束后自动恢复', aliases: '恢复 自动 熔断' },
  { id: 'risk-enabled', section: 'risk', label: '启用合入前风险审批', match: '启用合入前风险审批', aliases: '风险审批 合入 审批' },
  { id: 'risk-policy', section: 'risk', label: '风险策略（低/中/高）', match: '低风险策略', aliases: '低风险 中风险 高风险 策略' },
  { id: 'risk-quorum', section: 'risk', label: '高风险会签人数', match: '高风险会签人数', aliases: 'quorum 会签 人数' },
  { id: 'risk-callback', section: 'risk', label: '回调地址 callback_url', match: '回调地址 callback_url', aliases: 'callback 回调 webhook' },
  { id: 'git-commit', section: 'git', label: '自动提交并合并', match: '任务完成后自动提交并合并回主分支', aliases: 'commit merge 自动提交' },
  { id: 'git-author', section: 'git', label: 'Agent 提交作者名', match: 'Agent 提交作者名', aliases: 'git author 提交身份' },
  { id: 'masking-enabled', section: 'masking', label: '启用脱敏', match: '启用脱敏', aliases: 'masking 脱敏 敏感信息' },
  { id: 'masking-rules', section: 'masking', label: '键值对增强规则', match: '键值对增强规则', aliases: '规则 脱敏 regex' },
  { id: 'masking-custom', section: 'masking', label: '自定义脱敏正则', match: '自定义脱敏正则', aliases: '正则 regex 脱敏' },
  { id: 'runlog-enabled', section: 'runlog', label: '启用运行台账', match: '启用运行台账', aliases: 'runlog 回放 台账' },
  { id: 'runlog-retention', section: 'runlog', label: '台账保留天数', match: '保留天数', aliases: 'runlog 清理 保留' },
  { id: 'runlog-dir', section: 'runlog', label: '台账目录', match: '台账目录', aliases: 'runlog 目录 存储' },
  { id: 'tools-tab', section: 'tools', label: 'Agent 工具能力', match: 'Agent 工具能力', aliases: 'tools 工具开关', tab: 'tools' },
  { id: 'commands-tab', section: 'tools', label: '终端命令白名单', match: '终端命令白名单', aliases: 'command 命令 白名单', tab: 'commands' },
  { id: 'debug-tab', section: 'tools', label: '本地调试与浏览器', match: '本地调试与浏览器', aliases: 'debug 浏览器 调试', tab: 'debug' },
  { id: 'perms-tab', section: 'tools', label: '权限模式与环境', match: '权限模式与环境', aliases: 'permission 权限 沙箱', tab: 'perms' },
  { id: 'tools-sandbox', section: 'tools', label: '最小权限执行层', match: '最小权限执行层', aliases: 'sandbox 沙箱 bwrap firejail', tab: 'perms' },
  { id: 'tools-codegraph', section: 'tools', label: '代码图谱', match: '代码图谱', aliases: 'code graph 索引', tab: 'perms' },
  { id: 'tools-replan', section: 'tools', label: '重规划', match: '重规划', aliases: 'replan 动态重规划', tab: 'perms' },
  { id: 'tools-harness', section: 'tools', label: '外部 Harness 注册表', match: '外部 Harness 注册表', aliases: 'harness 外部执行器 cli 编码执行器', tab: 'perms' },
  { id: 'mirrors-tab', section: 'mirrors', label: '镜像源管理与测速', match: '镜像源管理与测速选源', aliases: 'mirror 镜像 测速' },
  { id: 'egress-list', section: 'egress', label: '出网白名单', match: '出网白名单', aliases: 'egress 网络 白名单' },
  { id: 'notify-sound', section: 'notify', label: '提示音', match: '提示音', aliases: 'sound 声音 提醒' },
  { id: 'notify-system', section: 'notify', label: '系统通知', match: '系统通知', aliases: 'notification 通知 托盘' },
  { id: 'alerts-email', section: 'alerts', label: '邮件告警', match: '邮件告警', aliases: 'email smtp 邮箱 通知' },
  { id: 'alerts-webhook', section: 'alerts', label: 'Webhook 告警', match: 'Webhook 告警', aliases: 'webhook 回调 机器人 钉钉 飞书' },
  { id: 'alerts-rules', section: 'alerts', label: '告警规则', match: '告警规则', aliases: '规则 冷却 重复 间隔' },
  { id: 'app-channel', section: 'app', label: '更新通道', match: '更新通道', aliases: 'channel stable latest 更新' },
  { id: 'app-autocheck', section: 'app', label: '自动检查更新', match: '自动检查更新', aliases: 'update 更新 检查' },
  { id: 'app-password', section: 'app', label: '看板访问密码', match: '看板访问密码', aliases: 'password 登录密码 鉴权' },
  { id: 'app-autostart', section: 'app', label: '开机自启动', match: '开机自启动', aliases: 'autostart 启动 开机' },
]

const SETTING_SEARCH_INDEX: SettingSearchItem[] = [
  ...SETTING_GROUPS.flatMap(g => g.items.map(si => ({
    id: `section:${si.key}`, section: si.key, label: si.label, desc: si.desc,
  }))),
  ...SETTING_SEARCH_OPTIONS,
]
const settingsSearch = ref<string>('')
const settingsSearchOptions = computed(() => {
  const q = String(settingsSearch.value || '').trim().toLowerCase()
  if (!q) return []
  const hits = SETTING_SEARCH_INDEX.map(entry => {
    const label = it(entry.label)
    const section = it(SECTION_LABEL[entry.section] || entry.section)
    const hay = [entry.label, label, entry.match || '', entry.aliases || '',
      entry.desc || '', section].join(' ').toLowerCase()
    if (!hay.includes(q)) return null
    const l = label.toLowerCase()
    const score = l === q ? 0 : l.startsWith(q) ? 1 : l.includes(q) ? 2 : 4
    return { entry, label, section, score }
  }).filter((x): x is { entry: SettingSearchItem; label: string; section: string; score: number } => !!x)
  return hits.sort((a, b) => a.score - b.score).slice(0, 12).map(h => ({
    value: h.entry.id,
    label: h.entry.id.startsWith('section:')
      ? h.label
      : `${h.label} · ${h.section}`,
  }))
})

// 移动端：分类下拉 + 子项胶囊（窄屏不渲染整棵手风琴，避免菜单吃掉半屏）
const mobileGroup = ref(groupOfSection(settingsSection.value))
const groupOptions = computed(() => SETTING_GROUPS.map(g => ({ label: it(g.label), value: g.key })))
const mobileGroupItems = computed(() =>
  SETTING_GROUPS.find(g => g.key === mobileGroup.value)?.items || [])

watch(mobileGroup, (key) => {
  const group = SETTING_GROUPS.find(g => g.key === key)
  if (!group) return
  if (!group.items.some(it => it.key === settingsSection.value)) {
    settingsSection.value = group.items[0].key
  }
})

function groupOfSection(key: string): string {
  return SECTION_GROUP[key] || SETTING_GROUPS[0].key
}

function toggleGroup(key: string): void {
  const wasOpen = !!openGroups[key]
  for (const k of Object.keys(openGroups)) openGroups[k] = false
  if (!wasOpen) openGroups[key] = true
}

function selectSection(key: string): void {
  settingsSection.value = key
  const g = groupOfSection(key)
  if (!openGroups[g]) {
    for (const k of Object.keys(openGroups)) openGroups[k] = false
    openGroups[g] = true
  }
}

async function jumpToSetting(id: string): Promise<void> {
  const entry = SETTING_SEARCH_INDEX.find(e => e.id === id)
  if (!entry) return
  if (entry.tab) toolsTab.value = entry.tab
  selectSection(entry.section)
  settingsSearch.value = ''
  await nextTick()
  await new Promise<void>(resolve => requestAnimationFrame(() => resolve()))
  const content = document.querySelector<HTMLElement>('.settings .content')
  if (!content) return
  let target: HTMLElement | null = null
  if (entry.match) {
    const needle = it(entry.match).toLowerCase()
    const nodes = Array.from(content.querySelectorAll<HTMLElement>(
      'label, .checkline, .group-card, .scard, .hint, .n-tabs-tab'))
    const hit = nodes
      .filter(el => (el.textContent || '').toLowerCase().includes(needle))
      .sort((a, b) => (a.textContent || '').length - (b.textContent || '').length)[0]
    if (hit) target = hit.closest<HTMLElement>(
      '.checkline, .frow, .group-card, .scard, .n-tabs-tab') || hit
  }
  if (!target) target = content.querySelector<HTMLElement>('.scard') || content
  target.scrollIntoView({ behavior: 'smooth', block: 'center' })
  target.classList.remove('setting-search-hit')
  void target.offsetWidth
  target.classList.add('setting-search-hit')
  window.setTimeout(() => target?.classList.remove('setting-search-hit'), 2600)
}

// 跨视图定位 / 刷新后恢复：自动展开当前分区所属分类
watch(() => settingsSection.value, (key) => {
  const g = groupOfSection(key)
  mobileGroup.value = g
  for (const k of Object.keys(openGroups)) openGroups[k] = false
  openGroups[g] = true
}, { immediate: true })

// ---- 草稿模式：首份数据到后回填一次，之后轮询不覆盖未保存的输入 ----
const draft = reactive({
  provider: 'openai' as 'openai' | 'anthropic',
  model: '', base_url: '', api_key: '',
  temperature: 0.2, max_tokens: 8192, max_context_tokens: 131072,
  enable_thinking: false, reasoning_effort: '' as ReasoningEffort, timeout_seconds: 300,
  retry_count: 5, retry_cooldown_seconds: 0,
  // 扩展请求体（OpenAI 兼容）：textarea 里编辑 JSON 文本，保存时解析上报
  extra_body_json: '',
  tool_protocol: 'native' as 'native' | 'text',
  interval: 300, parallel: 1, port: 5116, retention: 7, max_total_mb: 200,
  // 运行台账（V1-R1）：开关 + 保留期 + 占用上限 + 自定义目录（留空 = 默认）
  runlog_enabled: true, runlog_retention: 30, runlog_max_mb: 500, runlog_dir: '',
  // 预算硬闸：0 = 不限制；单价表可视化编辑（模型名 → prompt/completion 元/百万 tokens）
  budget_enabled: false, budget_task_tokens: 0, budget_day_tokens: 0,
  budget_task_cost: 0, budget_usd_rate: 7.2,
  // 汇率来源：auto 自动获取（中国货币网中间价，备用 jsDelivr）/ manual 手动
  budget_rate_source: 'auto' as 'auto' | 'manual',
  // 单价行：currency 为该行单价的币种（cny 缺省 / usd 按 budget_usd_rate 折算成人民币）
  budget_prices: [] as Array<{ model: string, prompt: number, completion: number, cache: number, currency: 'cny' | 'usd' }>,
  // 任务评论 @Agent 上限（模型与团队 → 任务评论与 @Agent）
  comments_enabled: true, comments_max_concurrent: 2, comments_max_per_task: 1,
  comments_max_per_task_daily: 20, comments_max_turns: 8,
  // Git 自动化（全局默认，项目级可覆盖）
  git_commit_and_merge: false, git_author_name: '', git_author_email: '',
  // 网络与反代（应用分区）：CORS 来源 / 信任代理链 / 公网地址 / 启动打开浏览器
  web_cors: '', web_trusted: '', web_public_url: '', web_open_browser: true,
  // 日志级别与文件（调度与看板；级别立即生效，路径下次启动生效）
  log_level: 'INFO', log_file: 'logs/orcsy.log',
  // 熔断停机（V1-R4）：rate 用百分比展示，保存时 /100
  res_enabled: true, res_consec: 3, res_window: 120,
  res_rate_pct: 60, res_samples: 5, res_auto: false,
  // 统一出口白名单（V1-R6）：extra_hosts 只填主机名（可带端口 / *.通配）
  egress_mode: 'allowlist' as 'allowlist' | 'off',
  egress_extra: [] as string[],
  egress_audit: true,
})
// ---- 任务审查（Review Agent）草稿：模型绑定 + 返工次数 + 测试命令 + squash ----
const reviewDraft = reactive({
  enabled: true,
  provider: 'openai' as 'openai' | 'anthropic',
  tool_protocol: '' as '' | 'native' | 'text',
  enable_thinking: false, reasoning_effort: '' as ReasoningEffort,
  model: '', base_url: '', api_key: '',
  max_turns: 10, max_review_rounds: 2,
  allow_test_commands: true, squash_merge: true, security_enabled: true,
  security_fail_on: 'major' as 'major' | 'blocker', max_issues: 100,
  require_evidence: true, require_rework_verification: true, verify_repro: true,
})
const reviewKeyMasked = shallowRef('')
const reviewKeyConfigured = shallowRef(false)
const reviewKeyTouched = shallowRef(false)
const reviewSaving = shallowRef(false)
const reviewModelOptions = ref<ModelInfo[]>([])
const reviewFetching = shallowRef(false)
// ---- 密钥/令牌三态（H2）：后端只回掩码，不回填明文。未触碰的字段保存时不带
//      对应的键（后端保持原值）；触碰过（含又清空）才上报，空串 = 显式清除 ----
const apiKeyMasked = shallowRef('')
const apiKeyConfigured = shallowRef(false)
const apiKeyTouched = shallowRef(false)
const updTokenMasked = shallowRef('')
const updTokenConfigured = shallowRef(false)
const updTokenTouched = shallowRef(false)
// ---- 软件更新配置草稿 ----
const updDraft = reactive({ repo: '', token: '', auto_check: true,
                            channel: 'latest' as 'latest' | 'stable' })
// ---- 备份与归档草稿（S2 存储目标 + 配置备份 + 项目归档）----
const backupDraft = reactive({
  backup_enabled: false, backup_target: 'local', backup_keep: 10,
  backup_schedule_enabled: false, backup_schedule_interval: 1, backup_schedule_unit: 'days',
  archive_enabled: false, archive_target: 'local', archive_include_runs: false, archive_keep: 10,
})
const targetsDraft = ref<Array<Record<string, string>>>([])
// 掩码占位跟随轮询刷新（保存新密钥/令牌后不用刷新页面就能看到新掩码；
// 只动展示用的掩码，不碰用户正在输入的草稿）
watch(() => store.state?.llm.api_key_masked, (v) => {
  if (v !== undefined) apiKeyMasked.value = v
})
watch(() => store.state?.llm.key_configured, (v) => {
  if (v !== undefined) apiKeyConfigured.value = v
})
watch(() => store.state?.update_cfg?.token_masked, (v) => {
  if (v !== undefined) updTokenMasked.value = v
})
watch(() => store.state?.update_cfg?.token_configured, (v) => {
  if (v !== undefined) updTokenConfigured.value = v
})
// ---- Agent 工具开关草稿（全局默认；常规工具未列出 = 启用，本地调试工具未列出 = 关闭） ----
const toolsCatalog = ref<{ name: string; description: string; group?: string | null }[]>([])
const toolsDraft = reactive<Record<string, boolean>>({})

const browserTools = [
  'browser_navigate', 'browser_snapshot', 'browser_click',
  'browser_type', 'browser_wait', 'browser_screenshot',
  'browser_console', 'browser_network', 'browser_eval',
  'browser_close',
]
const devServerTools = [
  'dev_server_start', 'dev_server_logs', 'dev_server_stop',
]

const browserGroupEnabled = computed({
  get: () => browserTools.some(k => toolsDraft[k]),
  set: (val: boolean) => {
    for (const k of browserTools) toolsDraft[k] = val
  },
})

const devServerGroupEnabled = computed({
  get: () => devServerTools.some(k => toolsDraft[k]),
  set: (val: boolean) => {
    for (const k of devServerTools) toolsDraft[k] = val
  },
})

// ---- 三级页面导航与分组控制（Agent 工具与命令白名单） ----
const toolsTab = shallowRef<'tools' | 'commands' | 'debug' | 'perms'>('tools')
const cmdSearch = shallowRef('')
const toolSearch = shallowRef('')

// 选项标签随语言切换更新（it=tNow 一次性取值，须包 computed）
const defaultToolCategories = computed(() => [
  {
    key: 'file_ops',
    label: it('文件操作与编辑'),
    icon: 'folder',
    description: it('读取、创建、编辑、重命名及删除工作区代码和文本文件'),
    tools: ['read_file', 'write_file', 'edit_file', 'multi_edit', 'delete_file', 'move_file', 'list_dir'],
  },
  {
    key: 'code_search',
    label: it('代码搜索与定位'),
    icon: 'search',
    description: it('按通配符模式查找文件以及跨文件正则搜索内容'),
    tools: ['find_files', 'grep'],
  },
  {
    key: 'command_exec',
    label: it('终端命令执行'),
    icon: 'terminal',
    description: it('在项目根目录执行白名单内的构建、测试、检查与系统命令'),
    tools: ['run_command'],
  },
  {
    key: 'task_collab',
    label: it('任务管理与协议'),
    icon: 'task_alt',
    description: it('拆解多阶段子任务、发表任务评论并在任务完成或受阻时给出结构化答复'),
    tools: ['create_tasks', 'post_task_comment', 'finish'],
  },
  {
    key: 'session_bus',
    label: it('批次共享状态'),
    icon: 'share',
    description: it('同一需求批次内跨角色传递临时端口、测试账号、动态凭证等运行态信息'),
    tools: ['session_share', 'session_read'],
  },
  {
    key: 'project_memory',
    label: it('项目架构记忆'),
    icon: 'account_tree',
    description: it('维护 ARCHITECTURE.md 架构黑板报与 PROJECT_NOTES.md 项目经验记忆：PM 首次梳理、开发重大接口变更后追加、收尾前沉淀长期经验'),
    tools: ['update_architecture', 'update_project_notes'],
  },
  {
    key: 'subagent',
    label: it('子代理并发协同'),
    icon: 'group',
    description: it('派生只读子代理并行探索多个模块/目录，单轮拿到汇总结论'),
    tools: ['delegate_explore'],
  },
  {
    key: 'external_net',
    label: it('网络与外部知识'),
    icon: 'language',
    description: it('查阅专业技能库文档、抓取公网页面正文、读取项目外部知识引用与镜像源延迟测速'),
    tools: ['read_skill', 'read_knowledge', 'web_fetch', 'speedtest_mirrors'],
  },
])

// 选项标签随语言切换更新（it=tNow 一次性取值，须包 computed）
const defaultCommandCategories = computed(() => [
  {
    key: 'python',
    label: it('Python 生态'),
    icon: 'code',
    description: it('Python 解释器、包管理与测试/Lint 工具'),
    commands: ['python*', 'py', 'pip*', 'pytest', 'uv', 'uvx', 'poetry', 'tox', 'ruff', 'mypy', 'black', 'flake8'],
  },
  {
    key: 'node',
    label: it('Node / 前端'),
    icon: 'javascript',
    description: it('Node 运行时、包管理器与前端构建/测试工具'),
    commands: ['node', 'npm', 'npx', 'pnpm', 'yarn', 'bun', 'tsc', 'eslint', 'prettier', 'vitest', 'jest'],
  },
  {
    key: 'compiled',
    label: 'Rust / Go / .NET / Java',
    icon: 'build',
    description: it('系统级与强类型后端编译型语言工具链'),
    commands: ['cargo', 'go', 'dotnet', 'gradle*', 'mvn', 'java', 'javac'],
  },
  {
    key: 'cpp',
    label: it('C / C++ 构建'),
    icon: 'construction',
    description: it('C/C++ 编译器、构建工具与测试套件'),
    commands: ['make', 'cmake', 'ctest', 'ninja', 'gcc', 'g++', 'clang', 'clang++', 'msbuild'],
  },
  {
    key: 'vcs',
    label: it('版本控制'),
    icon: 'account_tree',
    description: it('Git 代码仓库与分支版本管理'),
    commands: ['git'],
  },
  {
    key: 'package_managers',
    label: it('包管理器'),
    icon: 'inventory_2',
    description: it('系统级包管理器（缺工具链时按需环境引导，受审批约束）'),
    commands: ['winget*', 'choco', 'scoop', 'brew', 'apt*', 'apt-get', 'dnf', 'nvm'],
  },
  {
    key: 'system_shell',
    label: it('系统 Shell / 实用工具'),
    icon: 'terminal',
    description: it('系统 Shell、网络下载与归档解压'),
    commands: ['powershell', 'pwsh', 'curl', 'tar', 'setx'],
  },
  {
    key: 'windows_probe',
    label: it('Windows 探测与排障'),
    icon: 'desktop_windows',
    description: it('Windows 环境排障、进程查看与文件探测（只读/信息性）'),
    commands: ['where', 'cmd', 'dir', 'type', 'echo', 'set', 'tasklist', 'systeminfo', 'findstr', 'more', 'ver', 'hostname', 'whoami'],
  },
  {
    key: 'posix_probe',
    label: it('POSIX 只读探测与统计'),
    icon: 'data_object',
    description: it('跨平台/Unix 常用只读与文本统计命令（只读无害）'),
    commands: ['ls', 'cat', 'wc', 'head', 'tail', 'grep', 'sort', 'uniq', 'cut', 'tr', 'diff', 'stat', 'du', 'df', 'pwd', 'printf', 'date', 'sleep', 'uname', 'which', 'id', 'basename', 'dirname', 'touch', 'md5sum', 'sha256sum', 'printenv'],
  },
])

const toolCategories = computed(() => {
  return store.state?.tool_categories?.filter(c => c.key !== 'local_debug' && c.key !== 'browser_auto') ?? defaultToolCategories.value
})

const commandCategories = computed(() => {
  return store.state?.command_categories ?? defaultCommandCategories.value
})

const mutatingToolsSet = new Set([
  'write_file', 'edit_file', 'multi_edit', 'delete_file', 'move_file', 'run_command',
  'create_tasks', 'dev_server_start', 'browser_click', 'browser_type', 'browser_eval',
])
const riskyToolsSet = new Set(['delete_file', 'move_file', 'run_command', 'dev_server_start'])

function getToolRiskTag(name: string): { label: string; type: 'success' | 'warning' | 'error' | 'info' } {
  if (name === 'finish') return { label: '核心协议·恒可用', type: 'info' }
  if (riskyToolsSet.has(name)) return { label: '高危·需审批', type: 'error' }
  if (mutatingToolsSet.has(name)) return { label: '变更·需审批', type: 'warning' }
  return { label: '只读安全', type: 'success' }
}

function getToolDesc(name: string): string {
  const found = toolsCatalog.value.find(t => t.name === name)
  return found ? found.description : ''
}

function toggleToolsGroup(tools: string[], enable: boolean): void {
  for (const name of tools) {
    if (name === 'finish') continue
    toolsDraft[name] = enable
  }
}

function toggleCommandsGroup(cmds: string[], enable: boolean): void {
  for (const name of cmds) {
    commandsDraft[name] = enable
  }
}

function toggleAllCommands(enable: boolean): void {
  for (const c of commandsCatalog.value) {
    commandsDraft[c] = enable
  }
}

function getGroupToolsCount(tools: string[]): { enabled: number; total: number } {
  let enabled = 0
  for (const t of tools) {
    if (t === 'finish' || toolsDraft[t]) enabled++
  }
  return { enabled, total: tools.length }
}

function getGroupCommandsCount(cmds: string[]): { enabled: number; total: number } {
  let enabled = 0
  for (const c of cmds) {
    if (commandsDraft[c] !== false) enabled++
  }
  return { enabled, total: cmds.length }
}

function getFilteredTools(toolNames: string[]) {
  const q = toolSearch.value.trim().toLowerCase()
  return toolsCatalog.value.filter(t => {
    if (!toolNames.includes(t.name)) return false
    if (!q) return true
    return t.name.toLowerCase().includes(q) || t.description.toLowerCase().includes(q)
  })
}

function getFilteredCommands(cmdNames: string[]) {
  const q = cmdSearch.value.trim().toLowerCase()
  if (!q) return cmdNames
  return cmdNames.filter(c => c.toLowerCase().includes(q))
}

const filteredToolCategories = computed(() => {
  const q = toolSearch.value.trim().toLowerCase()
  if (!q) return toolCategories.value
  return toolCategories.value.filter(cat => {
    if (cat.label.toLowerCase().includes(q) || cat.description.toLowerCase().includes(q)) return true
    return cat.tools.some(t => {
      const toolObj = toolsCatalog.value.find(item => item.name === t)
      return t.toLowerCase().includes(q) || (toolObj && toolObj.description.toLowerCase().includes(q))
    })
  })
})

const filteredCommandCategories = computed(() => {
  const q = cmdSearch.value.trim().toLowerCase()
  if (!q) return commandCategories.value
  return commandCategories.value.filter(cat => {
    if (cat.label.toLowerCase().includes(q) || cat.description.toLowerCase().includes(q)) return true
    return cat.commands.some(c => c.toLowerCase().includes(q))
  })
})

const toolsTotalCount = computed(() => toolsCatalog.value.filter(t => !t.group && t.name !== 'http_request').length)
const toolsEnabledCount = computed(() => toolsCatalog.value.filter(t => !t.group && t.name !== 'http_request' && (t.name === 'finish' || toolsDraft[t.name])).length)
const cmdsTotalCount = computed(() => commandsCatalog.value.length)
const cmdsEnabledCount = computed(() => commandsCatalog.value.filter(c => commandsDraft[c] !== false).length)
const debugActiveCount = computed(() => {
  let count = 0
  if (browserGroupEnabled.value) count += browserTools.filter(k => toolsDraft[k]).length
  if (devServerGroupEnabled.value) count += devServerTools.filter(k => toolsDraft[k]).length
  if (toolsDraft['http_request']) count += 1
  return count
})
// ---- 命令白名单开关草稿（全局默认；只上报禁用项，未列出 = 放行） ----
const commandsCatalog = ref<string[]>([])
const commandsDraft = reactive<Record<string, boolean>>({})
// ---- Agent 子进程环境变量草稿（多行 KEY=VALUE，代理/国内镜像） ----
const envDraft = shallowRef('')
// PATH 自动修复开关：任务启动时把扫描到的缺失工具目录持久写入用户 PATH
const pathAutofix = shallowRef(false)
const toolsSaving = shallowRef(false)
// ---- 本地调试工具与浏览器配置草稿 ----
const localDebugDraft = reactive({
  browser: 'auto' as 'auto' | 'chrome' | 'edge',
  browser_executable: '',
  headless: true,
  hosts_text: 'localhost\n127.0.0.1\n::1',
  navigation_timeout_seconds: 30,
  service_ready_timeout_seconds: 60,
  max_services: 3,
  artifacts_retention_days: 7,
})
// ---- 子代理并发预算草稿：厂商并发上限不公开，只能按 429 反馈自适应 ----
const subagentDraft = reactive({ max_parallel: 4, adaptive: true })
// 运行时实际生效值：自适应撞过 429 时可能低于配置值；多池取最小（瓶颈池）
const subagentLiveLimit = computed<number | null>(() => {
  const pools = store.state?.subagent_cfg?.pools ?? []
  if (!pools.length) return null
  return Math.min(...pools.map(p => p.limit))
})

// ---- 子代理并发预算保存：只带 subagent 键（后端分块保存，其余分区不受影响），
// 与工具/命令/权限等大包解耦；后端同步进程级配额池，无需重启 ----
async function cleanupWindowsSandbox(): Promise<void> {
  const dialog = (window as any).$dialog
  dialog?.warning({
    title: it('清理沙箱痕迹'),
    content: it('将回收项目/工具链目录上的沙箱授权 ACL、删除临时目录、AppContainer profile 与低权限本地用户账户。请确认当前没有任务正在执行（进行中的命令仍引用这些授权）。'),
    positiveText: it('清理'),
    negativeText: it('取消'),
    onPositiveClick: async () => {
      try {
        const res: any = await api.execSandboxCleanup()
        const r = res.report || {}
        if (r.errors && r.errors.length) {
          message()?.(tFmt('清理完成，但有 {p0} 项失败：{p1}', {
            p0: r.errors.length, p1: r.errors.slice(0, 3).join('；'),
          }), 'warning')
        } else {
          message()?.(tFmt('已清理：ACL {p0} 条、临时目录 {p1} 个、profile {p2}、本地用户 {p3}', {
            p0: r.acls_removed ?? 0, p1: r.work_dirs_removed ?? 0,
            p2: r.profile_deleted ? it('已删除') : it('未创建/未删除'),
            p3: r.localuser_deleted ? it('已删除') : it('未创建/未删除'),
          }), 'success')
        }
      } catch (e: any) { message()?.(e.message, 'error') }
    },
  })
}

async function saveConc(): Promise<void> {
  try {
    await api.config({ subagent: { max_parallel: subagentDraft.max_parallel, adaptive: subagentDraft.adaptive } })
    message()?.(it('已保存并生效'), 'success')
  } catch (e: any) { message()?.(e.message, 'error') }
  void import('../store').then(m => m.refresh(true))
}
async function saveRiskApproval(): Promise<void> {
  riskSaving.value = true
  try {
    const extra = riskDraft.extra_text
      .split(/\r?\n/).map(s => s.trim()).filter(Boolean)
    const allowed = riskDraft.allowed_text
      .split(/[\r\n,;]+/).map(s => s.trim().toLowerCase()).filter(Boolean)
    const approvers: Record<string, Record<string, string>> = {}
    for (const row of riskApprovers) {
      const email = row.email.trim().toLowerCase()
      if (!email) {
        message()?.(it('审批人 email 不能为空'), 'error')
        return
      }
      const ids: Record<string, string> = {}
      for (const provider of ['gitlab', 'github', 'feishu', 'dingtalk', 'fake'] as const) {
        const value = row[provider].trim()
        if (value) ids[provider] = value
      }
      if (!Object.keys(ids).length) {
        message()?.(tFmt('审批人 {p0} 至少填写一个 Provider 身份', { p0: email }), 'error')
        return
      }
      approvers[email] = ids
    }
    await api.config({
      approvers,
      risk_approval: {
        enabled: riskDraft.enabled,
        policy: { low: riskDraft.low, medium: riskDraft.medium, high: riskDraft.high },
        timeout_minutes: riskDraft.timeout_minutes,
        extra_high_risk_paths: extra,
        provider: riskDraft.provider,
        quorum: { high: riskDraft.quorum_high },
        allowed_approvers: { high: allowed },
        callback_url: riskDraft.callback_url.trim(),
        poll_interval_seconds: riskDraft.poll_interval,
      },
    })
    message()?.(it('已保存并生效'), 'success')
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { riskSaving.value = false }
  void import('../store').then(m => m.refresh(true))
}

const testingBrowser = shallowRef(false)
async function onTestBrowser(): Promise<void> {
  testingBrowser.value = true
  try {
    const res = await api.testBrowser({
      browser: localDebugDraft.browser,
      browser_executable: localDebugDraft.browser_executable.trim(),
    })
    if (res.ok) {
      message()?.(res.message, 'success')
    } else {
      message()?.(res.message || res.error || it('测试失败'), 'error')
    }
  } catch (e: any) {
    message()?.(e.message, 'error')
  } finally {
    testingBrowser.value = false
  }
}
// ---- 访问权限草稿（全局默认；项目可在对话框里逐个覆盖） ----
// 选项标签随语言切换更新（it=tNow 一次性取值，须包 computed）
const permOptions = computed(() => [
  { label: it('变更前询问（发生变更时询问：写/改/删/移文件、执行命令都挂起等批准）'), value: 'ask_on_change' },
  { label: it('自主模式（有风险时询问：仅 delete_file / move_file / run_command）'), value: 'autonomous' },
  { label: it('完全访问（减少确认次数：一律不询问，与历史行为一致）'), value: 'full_access' },
])
const permDraft = reactive({ mode: 'full_access' as string, timeout_minutes: 30 })
// ---- 操作级风险分级：六档风险 allow/ask/deny + deny glob ----
const opRiskDefaults: Record<string, string> = {
  read: 'allow', test: 'allow', local_write: 'allow',
  commit: 'ask', merge: 'ask', deploy: 'deny',
}
const opRiskDraft = reactive({
  enabled: false,
  rules: { ...opRiskDefaults } as Record<string, string>,
  deny_patterns: '',
})
const opRiskOptions = computed(() => [
  { label: it('允许（allow）'), value: 'allow' },
  { label: it('询问（ask）'), value: 'ask' },
  { label: it('拒绝（deny）'), value: 'deny' },
])
const opRiskLabels: { key: string; label: string }[] = [
  { key: 'read', label: '只读 read' },
  { key: 'test', label: '测试 test' },
  { key: 'local_write', label: '本地写入 local_write' },
  { key: 'commit', label: '提交 commit' },
  { key: 'merge', label: '合并 merge' },
  { key: 'deploy', label: '部署 deploy' },
]
// ---- 高级执行（SEC-03 / CTX-01 / ORC-01）：默认全部关闭 ----
const execSandboxDraft = reactive({
  enabled: false,
  scrub_env: true,
  env_allow: '',
  command_prefix: '',
  win_enabled: false,
  win_profile: 'OrcsySandbox',
  win_grant_acl: true,
  win_grant_paths: '',
  win_job_memory_mb: 0,
  win_job_process_limit: 0,
  win_mode: 'appcontainer',
  win_localuser_name: 'OrcsySandboxUser',
  win_network_mode: 'off',
  win_network_allow: '',
})
const txSandboxDraft = reactive({
  enabled: false,
  rollback_on: ['cancelled', 'execution_error'] as string[],
})
const harnessDraft = ref('{}')
const harnessSaving = shallowRef(false)
const harnessJsonMode = ref(false)
interface HarnessRow {
  id: number
  name: string
  executable: string
  argsText: string
  input: 'stdin' | 'prompt_file'
  output: 'jsonl' | 'text'
  timeout_seconds: number
  model_identity: string
  reports_usage: boolean
  expanded: boolean
}
let harnessRowSeq = 1
const harnessRows = ref<HarnessRow[]>([])
const harnessInputOptions = computed(() => [
  { label: it('stdin（标准输入）'), value: 'stdin' },
  { label: it('prompt_file（写入临时文件并传路径）'), value: 'prompt_file' },
])
const harnessOutputOptions = computed(() => [
  { label: it('jsonl（结构化终结事件，自动判成功）'), value: 'jsonl' },
  { label: it('text（仅诊断，不自动判成功）'), value: 'text' },
])
const harnessExample = computed(() => JSON.stringify({
  'local-coder': {
    executable: '/opt/coder/bin/coder',
    args: ['run', '--output', 'jsonl'],
    input: 'stdin', output: 'jsonl', timeout_seconds: 1800,
    model_identity: '', reports_usage: false,
  },
}, null, 2))

function rowsFromHarnessRegistry(registry: Record<string, any>): HarnessRow[] {
  return Object.entries(registry || {}).map(([name, spec]) => ({
    id: harnessRowSeq++,
    name,
    executable: String(spec?.executable || ''),
    argsText: Array.isArray(spec?.args) ? spec.args.join('\n') : '',
    input: spec?.input === 'prompt_file' ? 'prompt_file' : 'stdin',
    output: spec?.output === 'text' ? 'text' : 'jsonl',
    timeout_seconds: Number(spec?.timeout_seconds) || 1800,
    model_identity: String(spec?.model_identity || ''),
    reports_usage: !!spec?.reports_usage,
    expanded: false,
  }))
}

function harnessRegistryFromRows(): Record<string, any> {
  const out: Record<string, any> = {}
  for (const row of harnessRows.value) {
    const name = row.name.trim()
    if (!name) throw new Error(it('Harness 名称不能为空'))
    if (!/^[A-Za-z0-9_-]+$/.test(name)) {
      throw new Error(tFmt('Harness 名称不合法：{p0}（只允许字母/数字/下划线/连字符）', { p0: name }))
    }
    if (out[name]) throw new Error(tFmt('Harness 名称重复：{p0}', { p0: name }))
    const executable = row.executable.trim()
    if (!executable) throw new Error(tFmt('Harness {p0} 的可执行文件不能为空', { p0: name }))
    if (!/^([A-Za-z]:[\\/]|\/)/.test(executable)) {
      throw new Error(tFmt('Harness {p0} 的可执行文件必须是绝对路径', { p0: name }))
    }
    const timeout = Math.trunc(Number(row.timeout_seconds) || 0)
    out[name] = {
      executable,
      args: row.argsText.split('\n').map(s => s.replace(/\r$/, '')).filter(s => s.length > 0),
      input: row.input,
      output: row.output,
      timeout_seconds: timeout > 0 ? timeout : 1800,
      model_identity: row.model_identity.trim(),
      reports_usage: row.reports_usage,
    }
  }
  return out
}

function addHarnessRow(): void {
  harnessRows.value.push({
    id: harnessRowSeq++,
    name: '', executable: '', argsText: '',
    input: 'stdin', output: 'jsonl', timeout_seconds: 1800,
    model_identity: '', reports_usage: false,
    expanded: true,  // 手动新增时展开，方便直接填写
  })
}

const harnessDetecting = shallowRef(false)

const harnessPickVisible = ref(false)
const harnessPickRows = ref<{ preset: HarnessPresetT; selected: boolean }[]>([])

function addHarnessPresets(presets: HarnessPresetT[]): string[] {
  const added: string[] = []
  for (const p of presets) {
    if (harnessRows.value.some(r => r.name.trim() === p.name)) continue
    harnessRows.value.push({
      id: harnessRowSeq++,
      name: p.name,
      executable: p.spec.executable,
      argsText: p.spec.args.join('\n'),
      input: p.spec.input,
      output: p.spec.output,
      timeout_seconds: p.spec.timeout_seconds,
      model_identity: p.spec.model_identity,
      reports_usage: !!p.spec.reports_usage,
      expanded: false,  // 检测填入的预设默认折叠，避免拉高页面
    })
    added.push(p.version ? `${p.name}（${p.version}）` : p.name)
  }
  if (added.length) {
    harnessJsonMode.value = false
    harnessDraft.value = JSON.stringify(harnessRegistryFromRows(), null, 2)
  }
  return added
}

async function detectHarnessPresets(): Promise<void> {
  harnessDetecting.value = true
  try {
    const res = await api.harnessPresets()
    const candidates = (res.presets || []).filter(
      p => !harnessRows.value.some(r => r.name.trim() === p.name))
    if (!candidates.length) {
      message()?.((res.presets || []).length
        ? it('检测到的预设已存在于注册表，未重复添加')
        : (res.message || it('未检测到可用的外部 CLI（Claude Code / Codex）。请先安装，并确认 CLI 可在本机执行。')))
      return
    }
    if (candidates.length === 1) {
      const added = addHarnessPresets(candidates)
      message()?.(tFmt('已填入本机预设：{p0}；请检查参数后保存', { p0: added.join('、') }))
      return
    }
    harnessPickRows.value = candidates.map(p => ({ preset: p, selected: true }))
    harnessPickVisible.value = true
  } catch (e: any) {
    message()?.(e.message, 'error')
  } finally {
    harnessDetecting.value = false
  }
}

function confirmHarnessPick(): void {
  const selected = harnessPickRows.value.filter(r => r.selected).map(r => r.preset)
  if (!selected.length) {
    message()?.(it('请至少选择一个 CLI'))
    return
  }
  const added = addHarnessPresets(selected)
  harnessPickVisible.value = false
  if (added.length) {
    message()?.(tFmt('已填入本机预设：{p0}；请检查参数后保存', { p0: added.join('、') }))
  }
}

function toggleHarnessJsonMode(): void {
  try {
    if (harnessJsonMode.value) {
      // JSON → 可视化：先解析，非法时留在 JSON 模式并提示
      const parsed = JSON.parse(harnessDraft.value || '{}')
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error(it('Harness 注册表必须是 JSON 对象（名称 → 启动契约）'))
      }
      harnessRows.value = rowsFromHarnessRegistry(parsed)
      harnessJsonMode.value = false
    } else {
      harnessDraft.value = JSON.stringify(harnessRegistryFromRows(), null, 2)
      harnessJsonMode.value = true
    }
  } catch (e: any) {
    message()?.(e.message, 'error')
  }
}
const txRollbackOptions = computed(() => [
  { label: it('用户取消任务'), value: 'cancelled' },
  { label: it('执行异常（模型/进程错误）'), value: 'execution_error' },
  { label: it('安全违规'), value: 'security_violation' },
])
const codeGraphDraft = reactive({ enabled: false, max_files: 5000, max_file_kb: 512 })
const replanDraft = reactive({ enabled: false, max_replans: 2, time_multiplier: 2 })
const lspDraft = reactive({
  enabled: false, timeout_seconds: 20, max_results: 100,
  languages: ['python'] as string[],
})
const lspLanguageOptions = [
  'python', 'typescript', 'javascript', 'go', 'rust', 'java', 'csharp',
  'cpp', 'php', 'ruby', 'kotlin', 'dart', 'elixir',
].map(v => ({ label: v, value: v }))
// ---- 合入前风险审批（Phase 1 单机单审批人） ----
type RiskPolicy = 'off' | 'single' | 'quorum'
interface RiskApproverDraft {
  email: string
  gitlab: string
  github: string
  feishu: string
  dingtalk: string
  fake: string
}
const riskDraft = reactive({
  enabled: false,
  low: 'off' as RiskPolicy,
  medium: 'off' as RiskPolicy,
  high: 'single' as RiskPolicy,
  timeout_minutes: 60,
  extra_text: '',
  provider: '',
  quorum_high: 2,
  allowed_text: '',
  callback_url: '',
  poll_interval: 20,
})
const riskApprovers = reactive<RiskApproverDraft[]>([])
const riskSaving = shallowRef(false)
const riskPolicyOptions = computed(() => [
  { label: it('关闭（不加门）'), value: 'off' },
  { label: it('单人审批（看板批准后合入）'), value: 'single' },
])
const riskPolicyOptionsFull = computed(() => [
  ...riskPolicyOptions.value,
  { label: it('多人会签（外部 Provider）'), value: 'quorum' },
])
const riskProviderOptions = computed(() =>
  Object.keys(store.state?.approval_providers || {}).map(k => ({ label: k, value: k })))

// ---- 审批 Provider 可视化配置 ----
type ProviderType = 'gitlab' | 'github' | 'feishu' | 'dingtalk' | 'fake'
const providerModal = ref(false)
const providerSaving = shallowRef(false)
const providerEditing = ref('')          // 原名称；空 = 新增（名称编辑时禁用重命名）
const providerTypeOptions = computed(() => [
  { label: 'GitLab', value: 'gitlab' },
  { label: 'GitHub', value: 'github' },
  { label: it('飞书'), value: 'feishu' },
  { label: it('钉钉'), value: 'dingtalk' },
  { label: it('fake（测试用）'), value: 'fake' },
])
const providerDraft = reactive({
  name: '',
  type: 'gitlab' as ProviderType,
  base_url: '',
  project_id: '',
  repo: '',
  token: '',
  app_id: '',
  app_secret: '',
  approval_code: '',
  app_key: '',
  process_code: '',
  originator_user_id: '',
  dept_id: 1,
  form_widget_id: '',
  form_component_values: '[]',
  callback_secret: '',
  verify_tls: true,
  timeout_seconds: 10,
})
const providerRows = computed(() =>
  Object.entries(store.state?.approval_providers || {})
    .map(([name, p]) => ({ name, ...(p as any) })))
const providerBasePlaceholder = computed(() => {
  switch (providerDraft.type) {
    case 'gitlab': return 'https://gitlab.com 或自建地址'
    case 'github': return 'https://api.github.com'
    case 'feishu': return 'https://open.feishu.cn'
    case 'dingtalk': return 'https://oapi.dingtalk.com'
    default: return ''
  }
})

function providerSummary(p: any): string {
  const bits = [p.repo, p.project_id, p.app_id || p.app_key,
                p.approval_code || p.process_code].filter(Boolean)
  return bits.join(' · ')
}

function providerSecretPlaceholder(field: 'token' | 'app_secret' | 'callback_secret'): string {
  const p = store.state?.approval_providers?.[providerEditing.value] as any
  if (p?.[`${field}_configured`]) return it('已配置，留空保持不变')
  return field === 'callback_secret' ? it('可选') : it('必填')
}

function openProvider(name?: string): void {
  providerEditing.value = name || ''
  const p = name ? (store.state?.approval_providers?.[name] as any) : null
  providerDraft.name = name || ''
  providerDraft.type = (p?.type || 'gitlab') as ProviderType
  providerDraft.base_url = p?.base_url || ''
  providerDraft.project_id = p?.project_id || ''
  providerDraft.repo = p?.repo || ''
  providerDraft.app_id = p?.app_id || ''
  providerDraft.approval_code = p?.approval_code || ''
  providerDraft.app_key = p?.app_key || ''
  providerDraft.process_code = p?.process_code || ''
  providerDraft.originator_user_id = p?.originator_user_id || ''
  providerDraft.dept_id = typeof p?.dept_id === 'number' ? p.dept_id : 1
  providerDraft.form_widget_id = p?.form_widget_id || ''
  providerDraft.form_component_values = JSON.stringify(p?.form_component_values || [], null, 2)
  providerDraft.verify_tls = p?.verify_tls !== false
  providerDraft.timeout_seconds = p?.timeout_seconds || 10
  // 密钥不回显：留空 = 保持既有值
  providerDraft.token = ''
  providerDraft.app_secret = ''
  providerDraft.callback_secret = ''
  providerModal.value = true
}

/** 从 /api/state 的公开 Provider 还原可回写的配置（不含密钥，后端会保留原值）。 */
function providerConfigFromState(p: any): Record<string, unknown> {
  const out: Record<string, unknown> = {
    type: p.type,
    verify_tls: p.verify_tls !== false,
    timeout_seconds: p.timeout_seconds || 10,
  }
  for (const k of ['base_url', 'project_id', 'repo', 'app_id', 'approval_code',
                   'app_key', 'process_code', 'originator_user_id',
                   'form_widget_id']) {
    if (p[k]) out[k] = p[k]
  }
  if (typeof p.dept_id === 'number') out.dept_id = p.dept_id
  if (Array.isArray(p.form_component_values) && p.form_component_values.length) {
    out.form_component_values = p.form_component_values
  }
  return out
}

async function saveProvider(): Promise<void> {
  const name = providerDraft.name.trim()
  if (!name) {
    message()?.(it('Provider 名称不能为空'), 'error')
    return
  }
  if (!providerEditing.value && store.state?.approval_providers?.[name]) {
    message()?.(it('Provider 名称已存在'), 'error')
    return
  }
  const registry: Record<string, unknown> = {}
  for (const [n, p] of Object.entries(store.state?.approval_providers || {})) {
    if (n !== providerEditing.value) registry[n] = providerConfigFromState(p)
  }
  const cfg: Record<string, unknown> = {
    type: providerDraft.type,
    verify_tls: providerDraft.verify_tls,
    timeout_seconds: providerDraft.timeout_seconds,
  }
  const base = providerDraft.base_url.trim()
  if (base) cfg.base_url = base
  if (providerDraft.type === 'gitlab') {
    if (providerDraft.project_id.trim()) cfg.project_id = providerDraft.project_id.trim()
    if (providerDraft.token.trim()) cfg.token = providerDraft.token.trim()
  } else if (providerDraft.type === 'github') {
    if (providerDraft.repo.trim()) cfg.repo = providerDraft.repo.trim()
    if (providerDraft.token.trim()) cfg.token = providerDraft.token.trim()
  } else if (providerDraft.type === 'feishu') {
    for (const [k, v] of [['app_id', providerDraft.app_id],
                          ['approval_code', providerDraft.approval_code],
                          ['originator_user_id', providerDraft.originator_user_id],
                          ['form_widget_id', providerDraft.form_widget_id]] as const) {
      if (v.trim()) cfg[k] = v.trim()
    }
    if (providerDraft.app_secret.trim()) cfg.app_secret = providerDraft.app_secret.trim()
  } else if (providerDraft.type === 'dingtalk') {
    for (const [k, v] of [['app_key', providerDraft.app_key],
                          ['process_code', providerDraft.process_code],
                          ['originator_user_id', providerDraft.originator_user_id]] as const) {
      if (v.trim()) cfg[k] = v.trim()
    }
    cfg.dept_id = Number(providerDraft.dept_id) || 1
    if (providerDraft.app_secret.trim()) cfg.app_secret = providerDraft.app_secret.trim()
    try {
      const arr = JSON.parse(providerDraft.form_component_values || '[]')
      if (!Array.isArray(arr)) throw new Error('not array')
      cfg.form_component_values = arr.map((x: any) => ({
        name: String(x?.name || '').trim(),
        value: String(x?.value || ''),
      })).filter((x: any) => x.name)
    } catch {
      message()?.(it('钉钉表单值必须是 JSON 数组'), 'error')
      return
    }
  }
  if (providerDraft.callback_secret.trim()) {
    cfg.callback_secret = providerDraft.callback_secret.trim()
  }
  registry[name] = cfg
  providerSaving.value = true
  try {
    await api.config({ approval_providers: registry })
    message()?.(it('Provider 已保存'), 'success')
    providerModal.value = false
    await import('../store').then(m => m.refresh(true))
  } catch (e: any) {
    message()?.(e.message, 'error')
  } finally {
    providerSaving.value = false
  }
}

function deleteProvider(name: string): void {
  const doDelete = async (): Promise<void> => {
    const registry: Record<string, unknown> = {}
    for (const [n, p] of Object.entries(store.state?.approval_providers || {})) {
      if (n !== name) registry[n] = providerConfigFromState(p)
    }
    const payload: Record<string, unknown> = { approval_providers: registry }
    if (store.state?.risk_approval_cfg?.provider === name) {
      payload.risk_approval = { provider: '' }
      riskDraft.provider = ''
    }
    try {
      await api.config(payload)
      message()?.(it('Provider 已删除'), 'success')
      await import('../store').then(m => m.refresh(true))
    } catch (e: any) {
      message()?.(e.message, 'error')
    }
  }
  const dialog = (window as any).$dialog
  if (dialog) {
    dialog.warning({
      title: it('删除 Provider'),
      content: tFmt('确定删除 {p0}？', { p0: name }),
      positiveText: it('删除'),
      negativeText: it('取消'),
      onPositiveClick: doDelete,
    })
  } else {
    void doDelete()
  }
}


function useCurrentDomain(): void {
  const path = window.location.pathname.replace(/\/+$/, '')
  riskDraft.callback_url =
    `${window.location.origin}${path}/api/risk-approval/callback/{provider}`
}

function addRiskApprover(): void {
  riskApprovers.push({ email: '', gitlab: '', github: '', feishu: '',
                       dingtalk: '', fake: '' })
}

function removeRiskApprover(idx: number): void {
  riskApprovers.splice(idx, 1)
}
// ---- 任务结束提醒草稿（完成/受阻时提示音 + 系统通知；cancelled 不提醒） ----
const notifyDraft = reactive({ sound: true, system: true })
const notifySaving = shallowRef(false)

// ---- 外部告警草稿（邮件 / Webhook + 事件规则；默认关闭） ----
interface AlertRuleDraft {
  enabled: boolean
  channels: string[]
  cooldown_seconds: number
  repeat_interval_seconds: number
  max_repeats: number
}
const ALERT_RULE_META: { key: string; label: string; desc: string; repeatable: boolean }[] = [
  // repeatable=false：瞬时事件，发一次即结束，只用「冷却」去重，重复字段无意义
  { key: 'task_done', label: '任务完成', repeatable: false,
    desc: '任务正常完成并归档（含审查停用兜底放行）。' },
  { key: 'task_blocked', label: '任务受阻', repeatable: false,
    desc: '模型调用失败、QA 轮次超限、审查模型不可用等需要人工处理。' },
  { key: 'review_rejected', label: '审查退回', repeatable: false,
    desc: '审查不通过已自动返工；连续不通过转人工时也会发送。' },
  { key: 'review_pending', label: '审查异常', repeatable: false,
    desc: '审查执行失败，任务回到待办等待下轮补审。' },
  // repeatable=true：持续状态，未处理期间按「重复间隔/次数」再次提醒
  { key: 'approval_pending', label: '待审批', repeatable: true,
    desc: '工具/风险/合入/任务审批等待人工处理。' },
  { key: 'project_paused', label: '项目熔断', repeatable: true,
    desc: '项目连续失败触发熔断暂停。' },
  { key: 'budget_paused', label: '预算暂停', repeatable: true,
    desc: '项目或全局预算超限自动暂停。' },
]
const ALERT_CHANNEL_OPTIONS = computed(() => [
  { label: it('邮件'), value: 'email' },
  { label: it('Webhook'), value: 'webhook' },
])
const ALERT_SECURITY_OPTIONS = computed(() => [
  { label: 'SSL（465）', value: 'ssl' },
  { label: 'STARTTLS（587）', value: 'starttls' },
  { label: it('明文（不推荐）'), value: 'none' },
])
const alertsEnabled = ref(false)
const alertScanSeconds = ref(30)
const alertMaxPerMinute = ref(30)
const alertEmail = reactive({
  enabled: false, smtp_host: '', smtp_port: 465, security: 'ssl',
  username: '', from: '', to: '', subject_prefix: '[Orcsy]',
  verify_tls: true, timeout_seconds: 15,
  password: '', password_masked: '', password_configured: false,
})
const alertWebhook = reactive({
  enabled: false, url: '', secret: '', verify_tls: true, timeout_seconds: 10,
  url_masked: '', url_configured: false, secret_masked: '', secret_configured: false,
})
const alertRules = reactive<Record<string, AlertRuleDraft>>({})
for (const meta of ALERT_RULE_META) {
  alertRules[meta.key] = {
    enabled: true, channels: ['email', 'webhook'],
    cooldown_seconds: 300, repeat_interval_seconds: 0, max_repeats: 0,
  }
}
const alertsSaving = shallowRef(false)
const alertTesting = reactive<Record<string, boolean>>({})
const alertTestMsg = reactive<Record<string, string>>({})

function applyAlertsCfg(s: AppStateT): void {
  const cfg = s.alerts_cfg
  if (!cfg) return
  alertsEnabled.value = cfg.enabled
  alertScanSeconds.value = cfg.scan_seconds ?? 30
  alertMaxPerMinute.value = cfg.max_per_minute ?? 30
  alertEmail.enabled = cfg.email?.enabled ?? false
  alertEmail.smtp_host = cfg.email?.smtp_host ?? ''
  alertEmail.smtp_port = cfg.email?.smtp_port ?? 465
  alertEmail.security = cfg.email?.security ?? 'ssl'
  alertEmail.username = cfg.email?.username ?? ''
  alertEmail.from = cfg.email?.from ?? ''
  alertEmail.to = (cfg.email?.to ?? []).join(', ')
  alertEmail.subject_prefix = cfg.email?.subject_prefix ?? '[Orcsy]'
  alertEmail.verify_tls = cfg.email?.verify_tls ?? true
  alertEmail.timeout_seconds = cfg.email?.timeout_seconds ?? 15
  alertEmail.password = ''
  alertEmail.password_masked = cfg.email?.password_masked ?? ''
  alertEmail.password_configured = cfg.email?.password_configured ?? false
  alertWebhook.enabled = cfg.webhook?.enabled ?? false
  alertWebhook.url = ''
  alertWebhook.url_masked = cfg.webhook?.url_masked ?? ''
  alertWebhook.url_configured = cfg.webhook?.url_configured ?? false
  alertWebhook.secret = ''
  alertWebhook.secret_masked = cfg.webhook?.secret_masked ?? ''
  alertWebhook.secret_configured = cfg.webhook?.secret_configured ?? false
  alertWebhook.verify_tls = cfg.webhook?.verify_tls ?? true
  alertWebhook.timeout_seconds = cfg.webhook?.timeout_seconds ?? 10
  for (const meta of ALERT_RULE_META) {
    const rule = cfg.rules?.[meta.key]
    const dst = alertRules[meta.key]
    if (!dst || !rule) continue
    dst.enabled = rule.enabled
    dst.channels = [...rule.channels]
    dst.cooldown_seconds = rule.cooldown_seconds
    dst.repeat_interval_seconds = rule.repeat_interval_seconds
    dst.max_repeats = rule.max_repeats
  }
}

async function saveAlerts(): Promise<boolean> {
  alertsSaving.value = true
  try {
    const email: Record<string, unknown> = {
      enabled: alertEmail.enabled,
      smtp_host: alertEmail.smtp_host.trim(),
      smtp_port: alertEmail.smtp_port,
      security: alertEmail.security,
      username: alertEmail.username.trim(),
      from: alertEmail.from.trim(),
      to: alertEmail.to.split(/[,;\s]+/).map(x => x.trim()).filter(Boolean),
      subject_prefix: alertEmail.subject_prefix.trim() || '[Orcsy]',
      verify_tls: alertEmail.verify_tls,
      timeout_seconds: alertEmail.timeout_seconds,
    }
    // 三态：输入为空 = 保持已存密钥；输入新值 = 换新（后端写入 SecretStore）
    if (alertEmail.password.trim()) email.password = alertEmail.password.trim()
    const webhook: Record<string, unknown> = {
      enabled: alertWebhook.enabled,
      verify_tls: alertWebhook.verify_tls,
      timeout_seconds: alertWebhook.timeout_seconds,
    }
    if (alertWebhook.url.trim()) webhook.url = alertWebhook.url.trim()
    if (alertWebhook.secret.trim()) webhook.secret = alertWebhook.secret.trim()
    const rules: Record<string, unknown> = {}
    for (const meta of ALERT_RULE_META) {
      const r = alertRules[meta.key]
      rules[meta.key] = {
        enabled: r.enabled,
        channels: r.channels,
        cooldown_seconds: r.cooldown_seconds,
        repeat_interval_seconds: r.repeat_interval_seconds,
        max_repeats: r.max_repeats,
      }
    }
    await api.config({
      alerts: {
        enabled: alertsEnabled.value,
        scan_seconds: alertScanSeconds.value,
        max_per_minute: alertMaxPerMinute.value,
        email, webhook, rules,
      },
    })
    alertEmail.password = ''
    alertWebhook.secret = ''
    message()?.(it('告警设置已保存并生效'))
    return true
  } catch (e: any) {
    message()?.(e.message, 'error')
    return false
  } finally {
    alertsSaving.value = false
    void import('../store').then(m => m.refresh(true))
  }
}

async function testAlertChannel(channel: 'email' | 'webhook'): Promise<void> {
  alertTesting[channel] = true
  alertTestMsg[channel] = ''
  try {
    // 测试用「当前表单」而不是上次保存的旧配置：先保存，避免填了参数
    // 却提示 smtp_host/to 未配置。
    if (!await saveAlerts()) {
      alertTestMsg[channel] = it('保存失败，未发送测试')
      return
    }
    const r = await api.alertTest(channel)
    alertTestMsg[channel] = r.ok ? it('测试发送成功') : (r.error || it('测试发送失败'))
    message()?.(alertTestMsg[channel], r.ok ? 'success' : 'error')
  } catch (e: any) {
    alertTestMsg[channel] = e.message
    message()?.(e.message, 'error')
  } finally { alertTesting[channel] = false }
}

// ---- 任务审批门草稿（执行前人工审批，roadmap #12）：全局开关 + 超时策略 ----
// 分块保存：只带 task_approval 的请求不触碰其它配置
const approvalDraft = reactive({ enabled: false, timeout_minutes: 0, timeout_action: 'block' as 'block' | 'reject' | 'remind' })
const approvalSaving = shallowRef(false)
const timeoutActionOptions = computed(() => [
  { label: it('转受阻（等人工重新入队）'), value: 'block' },
  { label: it('视为拒绝'), value: 'reject' },
  { label: it('仅提醒一次，继续等待'), value: 'remind' },
])
async function saveTaskApproval(): Promise<void> {
  approvalSaving.value = true
  try {
    await api.config({ task_approval: {
      enabled: approvalDraft.enabled,
      timeout_minutes: approvalDraft.timeout_minutes,
      timeout_action: approvalDraft.timeout_action,
    } })
    message()?.(it('已保存并生效（下个调度周期起按新设置挂起待审批任务）'))
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { approvalSaving.value = false }
  void import('../store').then(m => m.refresh(true))
}
// ---- 数据脱敏草稿：开关两枚 + 自定义正则（每行一条） ----
const maskingDraft = reactive({ enabled: true, enhanced_rules: false, patternsText: '' })
const maskingSaving = shallowRef(false)
// ---- 镜像源管理与测速选源（草稿态：自定义源可增删、内置/自定义皆可禁用；
//      测速结果是服务端数据，随轮询即时刷新——Agent 自测后看板也能看到） ----
const mirrorTesting = shallowRef(false)
const mirrorTestingCat = shallowRef<string | null>(null)
const mirrorApplying = shallowRef(false)
const mirrorsSaving = shallowRef(false)
const mirrorCustom = ref<Record<string, string[]>>({})   // 草稿：类别 → 用户添加 URL
const mirrorDisabled = ref<string[]>([])                 // 草稿：禁用的源 URL
const mirrorSpeeds = ref<Record<string, number | null>>({})
const mirrorTestedAt = shallowRef('')
// 后端存 ISO 形态（2026-11-04T03:11:27），展示转成标准时间（T 换空格）
const mirrorTestedAtText = computed(() => mirrorTestedAt.value.replace('T', ' '))
const addCat = shallowRef('goproxy')
const addUrl = shallowRef('')
let inited = false
watch(() => store.state, (s) => {
  if (!s || inited) return
  inited = true
  updDraft.repo = s.update_cfg?.repo ?? ''
  updDraft.token = ''  // 不回填明文：只显示掩码占位，留空即保持原值
  updTokenMasked.value = s.update_cfg?.token_masked ?? ''
  updTokenConfigured.value = s.update_cfg?.token_configured ?? false
  updTokenTouched.value = false
  updDraft.auto_check = s.update_cfg?.auto_check ?? true
  updDraft.channel = (s.update_cfg?.channel as 'latest' | 'stable') ?? 'latest'
  toolsCatalog.value = s.tools_catalog ?? []
  const defaultOff = new Set(s.default_off_tools ?? [
    ...browserTools, ...devServerTools, 'http_request',
  ])
  // finish 只是展示行（常开且禁用），不进草稿、不参与保存
  for (const t of toolsCatalog.value) {
    if (t.name === 'finish') continue
    const defVal = !defaultOff.has(t.name)
    toolsDraft[t.name] = s.tools_cfg?.[t.name] ?? defVal
  }
  commandsCatalog.value = s.commands_catalog ?? []
  for (const c of commandsCatalog.value) commandsDraft[c] = s.commands_cfg?.[c] ?? true
  envDraft.value = Object.entries(s.env_cfg ?? {})
    .map(([k, v]) => `${k}=${v}`).join('\n')
  pathAutofix.value = s.env_path_autofix ?? false
  permDraft.mode = s.permissions_cfg?.mode ?? 'full_access'
  permDraft.timeout_minutes = s.permissions_cfg?.timeout_minutes ?? 30
  const opRisk = s.operation_policy_cfg
  opRiskDraft.enabled = opRisk?.enabled ?? false
  for (const key of Object.keys(opRiskDefaults)) {
    opRiskDraft.rules[key] = opRisk?.rules?.[key] ?? opRiskDefaults[key]
  }
  opRiskDraft.deny_patterns = (opRisk?.deny_patterns ?? []).join('\n')
  const sandbox = s.exec_sandbox_cfg
  execSandboxDraft.enabled = sandbox?.enabled ?? false
  execSandboxDraft.scrub_env = sandbox?.scrub_env ?? true
  execSandboxDraft.env_allow = (sandbox?.env_allow ?? []).join('\n')
  execSandboxDraft.command_prefix = (sandbox?.command_prefix ?? []).join(' ')
  execSandboxDraft.win_enabled = sandbox?.windows?.enabled ?? false
  execSandboxDraft.win_profile = sandbox?.windows?.profile ?? 'OrcsySandbox'
  execSandboxDraft.win_grant_acl = sandbox?.windows?.grant_project_acl ?? true
  execSandboxDraft.win_grant_paths = (sandbox?.windows?.grant_paths ?? []).join('\n')
  execSandboxDraft.win_job_memory_mb = sandbox?.windows?.job_memory_mb ?? 0
  execSandboxDraft.win_job_process_limit = sandbox?.windows?.job_process_limit ?? 0
  execSandboxDraft.win_mode = sandbox?.windows?.mode ?? 'appcontainer'
  execSandboxDraft.win_localuser_name = sandbox?.windows?.localuser_name ?? 'OrcsySandboxUser'
  execSandboxDraft.win_network_mode = sandbox?.windows?.network_mode ?? 'off'
  execSandboxDraft.win_network_allow = (sandbox?.windows?.network_allow ?? []).join('\n')
  const tx = s.transactional_sandbox_cfg
  txSandboxDraft.enabled = tx?.enabled ?? false
  txSandboxDraft.rollback_on = [...(tx?.rollback_on
    ?? ['cancelled', 'execution_error'])]
  const harnesses = s.harnesses ?? {}
  harnessDraft.value = JSON.stringify(harnesses, null, 2)
  harnessRows.value = rowsFromHarnessRegistry(harnesses)
  const cg = s.code_graph_cfg
  codeGraphDraft.enabled = cg?.enabled ?? false
  codeGraphDraft.max_files = cg?.max_files ?? 5000
  codeGraphDraft.max_file_kb = cg?.max_file_kb ?? 512
  const rp = s.replan_cfg
  replanDraft.enabled = rp?.enabled ?? false
  replanDraft.max_replans = rp?.max_replans ?? 2
  replanDraft.time_multiplier = rp?.time_multiplier ?? 2
  const lp = s.lsp_cfg
  lspDraft.enabled = lp?.enabled ?? false
  lspDraft.timeout_seconds = lp?.timeout_seconds ?? 20
  lspDraft.max_results = lp?.max_results ?? 100
  lspDraft.languages = [...(lp?.languages?.length ? lp.languages : ['python'])]
  const ra = s.risk_approval_cfg
  riskDraft.enabled = ra?.enabled ?? false
  riskDraft.low = (ra?.policy?.low ?? 'off') as RiskPolicy
  riskDraft.medium = (ra?.policy?.medium ?? 'off') as RiskPolicy
  riskDraft.high = (ra?.policy?.high ?? 'single') as RiskPolicy
  riskDraft.timeout_minutes = ra?.timeout_minutes ?? 60
  riskDraft.extra_text = (ra?.extra_high_risk_paths ?? []).join('\n')
  riskDraft.provider = ra?.provider ?? ''
  riskDraft.quorum_high = ra?.quorum?.high ?? 2
  riskDraft.allowed_text = (ra?.allowed_approvers?.high ?? []).join('\n')
  riskDraft.callback_url = ra?.callback_url ?? ''
  riskDraft.poll_interval = ra?.poll_interval_seconds ?? 20
  riskApprovers.splice(0, riskApprovers.length,
    ...Object.entries(s.approvers || {}).map(([email, ids]) => ({
      email,
      gitlab: String((ids as Record<string, string>).gitlab || ''),
      github: String((ids as Record<string, string>).github || ''),
      feishu: String((ids as Record<string, string>).feishu || ''),
      dingtalk: String((ids as Record<string, string>).dingtalk || ''),
      fake: String((ids as Record<string, string>).fake || ''),
    })))
  const dbg = s.local_debug_cfg
  if (dbg) {
    localDebugDraft.browser = dbg.browser ?? 'auto'
    localDebugDraft.browser_executable = dbg.browser_executable ?? ''
    localDebugDraft.headless = dbg.headless ?? true
    localDebugDraft.hosts_text = (dbg.allowed_hosts ?? ['localhost', '127.0.0.1', '::1']).join('\n')
    localDebugDraft.navigation_timeout_seconds = dbg.navigation_timeout_seconds ?? 30
    localDebugDraft.service_ready_timeout_seconds = dbg.service_ready_timeout_seconds ?? 60
    localDebugDraft.max_services = dbg.max_services ?? 3
    localDebugDraft.artifacts_retention_days = dbg.artifacts_retention_days ?? 7
  }
  subagentDraft.max_parallel = s.subagent_cfg?.max_parallel ?? 4
  subagentDraft.adaptive = s.subagent_cfg?.adaptive ?? true
  notifyDraft.sound = s.notify_cfg?.sound ?? true
  notifyDraft.system = s.notify_cfg?.system ?? true
  applyAlertsCfg(s)
  approvalDraft.enabled = s.task_approval_cfg?.enabled ?? false
  approvalDraft.timeout_minutes = s.task_approval_cfg?.timeout_minutes ?? 0
  approvalDraft.timeout_action = s.task_approval_cfg?.timeout_action ?? 'block'
  maskingDraft.enabled = s.masking_cfg?.enabled ?? true
  maskingDraft.enhanced_rules = s.masking_cfg?.enhanced_rules ?? false
  maskingDraft.patternsText = (s.masking_cfg?.custom_patterns ?? []).join('\n')
  syncMirrorDraft()
  mirrorSpeeds.value = s.mirror_speeds?.results ?? {}
  mirrorTestedAt.value = s.mirror_speeds?.tested_at ?? ''
  draft.provider = s.llm.provider
  // 清洗历史 bug 写入的模型名：下拉标注「（977K）」曾被当成 id 存进配置
  draft.model = s.llm.model.replace(/（\d+K）$/, '')
  draft.base_url = s.llm.base_url
  draft.api_key = ''  // 同上：后端只回掩码，明文密钥不再下发
  apiKeyMasked.value = s.llm.api_key_masked ?? ''
  apiKeyConfigured.value = s.llm.key_configured ?? false
  apiKeyTouched.value = false
  draft.temperature = s.llm.temperature
  draft.max_tokens = s.llm.max_tokens
  draft.max_context_tokens = s.llm.max_context_tokens
  draft.retry_count = s.llm.retry_count ?? 5
  draft.retry_cooldown_seconds = s.llm.retry_cooldown_seconds ?? 0
  draft.enable_thinking = s.llm.enable_thinking
  draft.reasoning_effort = (s.llm.reasoning_effort || '') as ReasoningEffort
  draft.timeout_seconds = s.llm.timeout_seconds
  draft.extra_body_json = s.llm.extra_body && Object.keys(s.llm.extra_body).length
    ? JSON.stringify(s.llm.extra_body, null, 2) : ''
  draft.tool_protocol = (s.llm.tool_protocol as 'native' | 'text') || 'native'
  // 审查 Agent 配置回填（api_key 只回掩码；模型未配置时字段留空）
  reviewDraft.enabled = s.review_cfg?.enabled ?? true
  reviewDraft.provider = (s.review_cfg?.provider as 'openai' | 'anthropic') ?? 'openai'
  reviewDraft.model = s.review_cfg?.model ?? ''
  reviewDraft.base_url = s.review_cfg?.base_url ?? ''
  reviewDraft.tool_protocol = (s.review_cfg?.tool_protocol as '' | 'native' | 'text') ?? ''
  reviewDraft.enable_thinking = s.review_cfg?.enable_thinking ?? false
  reviewDraft.reasoning_effort = (s.review_cfg?.reasoning_effort || '') as ReasoningEffort
  reviewDraft.api_key = ''
  reviewKeyMasked.value = s.review_cfg?.api_key_masked ?? ''
  reviewKeyConfigured.value = s.review_cfg?.model_configured ?? false
  reviewKeyTouched.value = false
  reviewDraft.max_turns = s.review_cfg?.max_turns ?? 10
  reviewDraft.max_review_rounds = s.review_cfg?.max_review_rounds ?? 2
  reviewDraft.allow_test_commands = s.review_cfg?.allow_test_commands ?? true
  reviewDraft.squash_merge = s.review_cfg?.squash_merge ?? true
  reviewDraft.security_enabled = s.review_cfg?.security_enabled ?? true
  reviewDraft.security_fail_on = s.review_cfg?.security_fail_on ?? 'major'
  reviewDraft.max_issues = s.review_cfg?.max_issues ?? 100
  reviewDraft.require_evidence = s.review_cfg?.require_evidence ?? true
  reviewDraft.require_rework_verification =
    s.review_cfg?.require_rework_verification ?? true
  reviewDraft.verify_repro = s.review_cfg?.verify_repro ?? true
  draft.interval = s.scheduler_cfg.interval_seconds
  draft.parallel = s.scheduler_cfg.max_parallel_agents
  draft.port = s.web_cfg.port
  draft.retention = s.logging?.retention_days ?? 7
  draft.max_total_mb = s.logging?.max_total_mb ?? 200
  draft.runlog_enabled = s.runlog?.enabled ?? true
  draft.runlog_retention = s.runlog?.retention_days ?? 30
  draft.runlog_max_mb = s.runlog?.max_total_mb ?? 500
  draft.runlog_dir = s.runlog?.dir ?? ''
  draft.budget_enabled = s.budget_cfg?.enabled ?? false
  draft.budget_task_tokens = s.budget_cfg?.max_tokens_per_task ?? 0
  draft.budget_day_tokens = s.budget_cfg?.max_tokens_per_project_per_day ?? 0
  draft.budget_task_cost = s.budget_cfg?.max_cost_per_task_cny ?? 0
  draft.budget_usd_rate = s.budget_cfg?.usd_to_cny ?? 7.2
  draft.budget_rate_source = s.budget_cfg?.usd_to_cny_source === 'manual' ? 'manual' : 'auto'
  // 单价表：state 的 prices 是「模型名 → {prompt, completion, cache, currency?}」对象，转成可编辑行；
  // currency 缺省（未落盘）即人民币
  draft.budget_prices = Object.entries(s.budget_cfg?.prices || {})
    .map(([model, p]: [string, any]) => ({
      model,
      prompt: Number(p?.prompt ?? 0),
      completion: Number(p?.completion ?? 0),
      cache: Number(p?.cache ?? p?.prompt ?? 0),
      currency: p?.currency === 'usd' ? 'usd' as const : 'cny' as const,
    }))
  draft.comments_enabled = s.task_comments_cfg?.enabled ?? true
  draft.comments_max_concurrent = s.task_comments_cfg?.max_concurrent ?? 2
  draft.comments_max_per_task = s.task_comments_cfg?.max_per_task ?? 1
  draft.comments_max_per_task_daily = s.task_comments_cfg?.max_per_task_daily ?? 20
  draft.comments_max_turns = s.task_comments_cfg?.max_turns ?? 8
  draft.git_commit_and_merge = s.git_cfg?.commit_and_merge ?? false
  draft.git_author_name = s.git_cfg?.author_name ?? ''
  draft.git_author_email = s.git_cfg?.author_email ?? ''
  draft.web_cors = (s.web_cfg?.cors_origins ?? ['*']).join(', ')
  draft.web_trusted = (s.web_cfg?.trusted_proxies ?? ['127.0.0.1', '::1']).join(', ')
  draft.web_public_url = s.web_cfg?.public_url ?? ''
  draft.web_open_browser = s.web_cfg?.open_browser ?? true
  draft.log_level = s.logging?.level ?? 'INFO'
  draft.log_file = s.logging?.file ?? 'logs/orcsy.log'
  draft.res_enabled = s.resilience_cfg?.enabled ?? true
  draft.res_consec = s.resilience_cfg?.max_consecutive_failures ?? 3
  draft.res_window = s.resilience_cfg?.window_minutes ?? 120
  draft.res_rate_pct = Math.round((s.resilience_cfg?.max_failure_rate ?? 0.6) * 100)
  draft.res_samples = s.resilience_cfg?.min_samples ?? 5
  draft.res_auto = s.resilience_cfg?.auto_resume ?? false
  draft.egress_mode = (s.egress_cfg?.mode as 'allowlist' | 'off') ?? 'allowlist'
  draft.egress_extra = [...(s.egress_cfg?.extra_hosts ?? [])]
  draft.egress_audit = s.egress_cfg?.audit ?? true
  // 存储目标 + 备份/归档回填（密钥只回掩码，留空 = 保持不变）
  backupDraft.backup_enabled = s.backup_cfg?.enabled ?? false
  backupDraft.backup_target = s.backup_cfg?.target ?? 'local'
  backupDraft.backup_keep = s.backup_cfg?.keep_last ?? 10
  backupDraft.backup_schedule_enabled = s.backup_cfg?.schedule_enabled ?? false
  backupDraft.backup_schedule_interval = s.backup_cfg?.schedule_interval ?? 1
  backupDraft.backup_schedule_unit = s.backup_cfg?.schedule_unit ?? 'days'
  backupDraft.archive_enabled = s.archive_cfg?.enabled ?? false
  backupDraft.archive_target = s.archive_cfg?.target ?? 'local'
  backupDraft.archive_include_runs = s.archive_cfg?.include_runs ?? false
  backupDraft.archive_keep = s.archive_cfg?.keep_last ?? 10
  const _st: Record<string, any> = (s as any).storage_targets || {}
  targetsDraft.value = Object.entries(_st).map(([name, t]: [string, any]) => ({
    name, type: t.type || 'local', dir: t.dir || '', url: t.url || '',
    username: t.username || '',
    // 密钥只回掩码：输入框留空 = 保持不变；掩码仅作「已配置」提示（与 api_key 同规则）
    password: '', password_masked: t.password_masked || '',
    endpoint: t.endpoint || '', bucket: t.bucket || '', region: t.region || '',
    access_key: '', access_key_masked: t.access_key_masked || '',
    secret_key: '', secret_key_masked: t.secret_key_masked || '',
    session_token: '', session_token_masked: t.session_token_masked || '',
  }))
  syncProfilesDraft(s.agent_profiles)
})

// ---- 全局 Agent 角色预设池草稿 ----
const profilesDraft = ref<Record<string, any>>({})
const profilesTouchedKeys = reactive<Record<string, boolean>>({})
const profilesSaving = shallowRef(false)
const editingProfileId = shallowRef<string | null>(null)
const profileTestingId = shallowRef<string | null>(null)

// 选项标签随语言切换更新（it=tNow 一次性取值，须包 computed）
const roleSelectOptions = computed(() => [
  { label: it('项目经理 (PM)'), value: 'pm' },
  { label: it('系统架构师'), value: 'architect' },
  { label: it('后端开发工程师'), value: 'backend' },
  { label: it('前端开发工程师'), value: 'frontend' },
  { label: it('测试工程师 (QA)'), value: 'qa' },
  { label: it('运维/DevOps 工程师'), value: 'devops' },
  { label: it('UI 视觉审查专家'), value: 'ui_critic' },
  { label: it('安全合规审计工程师'), value: 'security' },
  { label: it('自定义专职角色'), value: 'custom' },
])

function getRoleIcon(role: string): string {
  const map: Record<string, string> = {
    pm: 'manage_accounts', architect: 'architecture', backend: 'terminal',
    frontend: 'palette', qa: 'science', devops: 'dns',
    ui_critic: 'visibility', security: 'gpp_maybe', custom: 'extension',
  }
  return map[role] || 'smart_toy'
}

function getRoleTemplate(role: string): string {
  if (store.state?.role_prompt_templates?.[role]) {
    return store.state.role_prompt_templates[role]
  }
  const builtIn = store.state?.built_in_roles?.[role]
  if (builtIn?.default_prompt_template) {
    return builtIn.default_prompt_template
  }
  return ''
}

function loadRolePromptTemplate(prof: any): void {
  const tpl = getRoleTemplate(prof.role)
  if (!tpl) {
    message()?.(it('未找到该角色的内置模版'), 'warning')
    return
  }
  prof.extra_prompt = tpl
  message()?.(tFmt('已为「{p0}」载入内置职责规范模版', { p0: prof.name || prof.role }), 'success')
}

function syncProfilesDraft(profs: Record<string, any> | undefined): void {
  const defaults: Record<string, any> = {
    pm_default: {
      id: 'pm_default', name: it('项目经理 PM'), role: 'pm',
      description: it('负责需求分析、子任务拆分与前后端依赖编排'),
      max_turns: 20, produces_code: false, allow_test_scripts: false,
      extra_prompt: getRoleTemplate('pm'),
      llm: { provider: '', model: '', base_url: '', api_key: '', api_key_masked: '', api_key_configured: false, reasoning_effort: '' },
    },
    architect_default: {
      id: 'architect_default', name: it('系统架构师'), role: 'architect',
      description: it('负责从零项目的技术选型、系统架构设计与可运行示例骨架搭建，为后续开发建立统一规范'),
      max_turns: 40, produces_code: true, allow_test_scripts: false,
      extra_prompt: getRoleTemplate('architect'),
      llm: { provider: '', model: '', base_url: '', api_key: '', api_key_masked: '', api_key_configured: false, reasoning_effort: '' },
    },
    backend_default: {
      id: 'backend_default', name: it('后端开发'), role: 'backend',
      description: it('负责后端服务架构、接口路由与业务逻辑实现'),
      max_turns: 40, produces_code: true, allow_test_scripts: false,
      extra_prompt: getRoleTemplate('backend'),
      llm: { provider: '', model: '', base_url: '', api_key: '', api_key_masked: '', api_key_configured: false, reasoning_effort: '' },
    },
    frontend_default: {
      id: 'frontend_default', name: it('前端开发'), role: 'frontend',
      description: it('负责前端页面组件、状态管理与接口联调'),
      max_turns: 40, produces_code: true, allow_test_scripts: false,
      extra_prompt: getRoleTemplate('frontend'),
      llm: { provider: '', model: '', base_url: '', api_key: '', api_key_masked: '', api_key_configured: false, reasoning_effort: '' },
    },
    qa_default: {
      id: 'qa_default', name: it('测试工程师'), role: 'qa',
      description: it('负责前后端联调测试、新建 Bug 任务与回归验收'),
      max_turns: 35, produces_code: false, allow_test_scripts: false,
      extra_prompt: getRoleTemplate('qa'),
      llm: { provider: '', model: '', base_url: '', api_key: '', api_key_masked: '', api_key_configured: false, reasoning_effort: '' },
    },
  }
  const source = (profs && Object.keys(profs).length > 0) ? profs : defaults
  const nextDraft: Record<string, any> = {}
  for (const [k, v] of Object.entries(source)) {
    const vLlm = v.llm || {}
    nextDraft[k] = {
      id: k,
      name: v.name || k,
      role: v.role || (k in defaults ? defaults[k].role : 'custom'),
      description: v.description || '',
      max_turns: v.max_turns ?? null,
      produces_code: v.produces_code ?? null,
      allow_test_scripts: !!v.allow_test_scripts,
      extra_prompt: v.extra_prompt || '',
      llm: {
        provider: vLlm.provider || '',
        model: vLlm.model || '',
        base_url: vLlm.base_url || '',
        api_key: '',
        api_key_masked: vLlm.api_key_masked || '',
        api_key_configured: !!vLlm.api_key_configured,
        tool_protocol: vLlm.tool_protocol || '',
        reasoning_effort: vLlm.reasoning_effort || '',
      },
    }
  }
  profilesDraft.value = nextDraft
  if (!editingProfileId.value && Object.keys(nextDraft).length > 0) {
    editingProfileId.value = Object.keys(nextDraft)[0]
  }
}

function addProfile(): void {
  const base = 'custom_role'
  let id = base
  let n = 2
  while (profilesDraft.value[id]) {
    id = `${base}_${n}`
    n++
  }
  profilesDraft.value[id] = {
    id,
    name: it('新建专职 Agent'),
    role: 'custom',
    description: it('专职自定义能力 Agent'),
    max_turns: 40,
    produces_code: true,
    allow_test_scripts: false,
    extra_prompt: getRoleTemplate('custom'),
    llm: { provider: '', model: '', base_url: '', api_key: '', api_key_masked: '', api_key_configured: false, tool_protocol: '', reasoning_effort: '' },
  }
  editingProfileId.value = id
}

// 老版本升级补齐：0.31.0 新增的 devops / ui_critic / security 三个内置角色
// 在老配置的预设池里没有对应预设（默认只建 pm/backend/frontend/qa 四个）。
// 一键按内置角色元数据生成预设进草稿（带内置职责模板与默认轮数），确认保存生效；
// 已存在的预设跳过不覆盖。
function fillBuiltinProfiles(): void {
  // 八个内置角色预设缺哪补哪：id 命名（{role}_default）与后端 BUILT_IN_ROLES
  // （config.py）对齐；默认轮数统一 40（2026-12-03 起全部内置角色默认 40 轮上限），
  // produces_code 逐角色标注；描述沿用设置页既有文案（en/zhTW 已有翻译条目）
  const wanted: Array<{ id: string, role: string, nameKey: string, descKey: string, turns: number, code: boolean }> = [
    { id: 'pm_default', role: 'pm', nameKey: '项目经理 (PM)', descKey: '负责对用户下发的需求进行深度分析、子任务拆分与前后端依赖编排', turns: 40, code: false },
    { id: 'architect_default', role: 'architect', nameKey: '系统架构师', descKey: '负责从零项目的技术选型、系统架构设计与可运行示例骨架搭建，为后续开发建立统一规范', turns: 40, code: true },
    { id: 'backend_default', role: 'backend', nameKey: '后端开发工程师', descKey: '负责后端服务架构、接口路由、数据库与业务逻辑编码及单元测试', turns: 40, code: true },
    { id: 'frontend_default', role: 'frontend', nameKey: '前端开发工程师', descKey: '负责前端页面组件、状态管理、接口联调与构建校验', turns: 40, code: true },
    { id: 'qa_default', role: 'qa', nameKey: '测试工程师 (QA)', descKey: '负责项目前后端联调验证与 E2E 测试，拥有新建 Bug 任务至项目列表权限', turns: 40, code: false },
    { id: 'devops_default', role: 'devops', nameKey: '运维/DevOps 工程师', descKey: '负责容器化/CI/CD/K8s 声明与环境配置的编写维护', turns: 40, code: true },
    { id: 'ui_critic_default', role: 'ui_critic', nameKey: 'UI 视觉审查专家', descKey: '浏览器渲染页面的纯视觉把关，视觉缺陷逐条报 Bug', turns: 40, code: false },
    { id: 'security_default', role: 'security', nameKey: '安全合规审计工程师', descKey: '变更范围静态扫描 + 依赖 CVE 检索 + 数据流风险识别', turns: 40, code: false },
  ]
  let added = 0
  for (const w of wanted) {
    if (profilesDraft.value[w.id]) continue
    profilesDraft.value[w.id] = {
      id: w.id,
      name: it(w.nameKey),
      role: w.role,
      description: it(w.descKey),
      max_turns: w.turns,
      produces_code: w.code,
      allow_test_scripts: false,
      extra_prompt: getRoleTemplate(w.role),
      llm: { provider: '', model: '', base_url: '', api_key: '', api_key_masked: '', api_key_configured: false, tool_protocol: '', reasoning_effort: '' },
    }
    added++
  }
  if (added) {
    editingProfileId.value = added < wanted.length ? Object.keys(profilesDraft.value)[0] : wanted[0].id
    message()?.(tFmt('已补齐 {p0} 个内置角色预设进草稿（模型默认继承全局，检查后点「保存角色预设池」生效）', { p0: added }), 'success')
  } else {
    message()?.(it('八个内置角色预设均已存在，无需补齐'), 'info')
  }
}

function removeProfile(id: string): void {
  delete profilesDraft.value[id]
  delete profilesTouchedKeys[id]
  if (editingProfileId.value === id) {
    editingProfileId.value = Object.keys(profilesDraft.value)[0] || null
  }
}

const profileFetchingId = shallowRef<string | null>(null)

async function fetchProfileModelList(pid: string): Promise<void> {
  const prof = profilesDraft.value[pid]
  if (!prof) return
  const eff = {
    provider: prof.llm.provider || draft.provider || store.state?.llm.provider || 'openai',
    base_url: (prof.llm.base_url || '').trim() || draft.base_url.trim() || store.state?.llm.base_url || '',
    api_key: (prof.llm.api_key || '').trim() || draft.api_key.trim(),
    model: (prof.llm.model || '').trim() || draft.model.trim() || store.state?.llm.model || '',
  }
  profileFetchingId.value = pid
  try {
    const r = await api.models(eff)
    recordModelTierCaps(fetchedTierCaps, eff.provider, eff.base_url, r.models)
    for (const m of r.models) {
      if (m.id && !modelSpecs.value.some(existing => existing.id === m.id)) {
        modelSpecs.value.push(m)
      }
    }
    message()?.(tFmt('[{p0}] 已获取 {p1} 个模型，可在下拉框中选择', { p0: prof.name, p1: r.models.length }), 'success')
  } catch (e: any) {
    message()?.(tFmt('[{p0}] 获取模型列表失败：{p1}', { p0: prof.name, p1: e.message }), 'error')
  } finally {
    profileFetchingId.value = null
  }
}

async function testProfileModel(pid: string): Promise<void> {
  const prof = profilesDraft.value[pid]
  if (!prof) return
  const eff = {
    provider: prof.llm.provider || store.state?.llm.provider || 'openai',
    base_url: prof.llm.base_url || store.state?.llm.base_url || '',
    api_key: prof.llm.api_key || '',
    model: prof.llm.model || store.state?.llm.model || '',
  }
  if (!eff.model) {
    message()?.(it('该预设未指定模型名（将继承全局模型）'), 'warning')
  }
  profileTestingId.value = pid
  try {
    const res = await api.testModel(eff)
    message()?.(`[${prof.name}] ${res.message || it('连接成功')}`, 'success')
  } catch (e: any) {
    message()?.(tFmt('[{p0}] 连接测试失败：{p1}', { p0: prof.name, p1: e.message }), 'error')
  } finally {
    profileTestingId.value = null
  }
}

async function saveProfiles(): Promise<void> {
  profilesSaving.value = true
  try {
    const payload: Record<string, any> = {}
    for (const [pid, p] of Object.entries(profilesDraft.value)) {
      const pData: any = {
        name: p.name.trim() || pid,
        role: p.role,
        description: p.description.trim(),
        max_turns: p.max_turns ? Number(p.max_turns) : null,
        produces_code: p.produces_code,
        allow_test_scripts: !!p.allow_test_scripts,
        extra_prompt: p.extra_prompt.trim(),
      }
      const profCap = profileTierCap(p)
      const profTier = validTierFor(profCap, p.llm?.reasoning_effort || '')
      if (p.llm && (p.llm.model.trim() || p.llm.provider || p.llm.base_url.trim()
          || profTier || profilesTouchedKeys[pid])) {
        const mObj: any = {}
        if (p.llm.provider) mObj.provider = p.llm.provider
        if (p.llm.model.trim()) mObj.model = p.llm.model.trim()
        if (p.llm.base_url.trim()) mObj.base_url = p.llm.base_url.trim()
        if (profilesTouchedKeys[pid]) mObj.api_key = p.llm.api_key || ''
        if (p.llm.tool_protocol) mObj.tool_protocol = p.llm.tool_protocol
        if (profTier) mObj.reasoning_effort = profTier
        pData.llm = mObj
      }
      payload[pid] = pData
    }
    await api.config({ agent_profiles: payload })
    await import('../store').then(m => m.refresh(true))
    message()?.(it('Agent 角色预设池已保存并生效'))
    for (const k of Object.keys(profilesTouchedKeys)) delete profilesTouchedKeys[k]
  } catch (e: any) {
    message()?.(e.message, 'error')
  } finally {
    profilesSaving.value = false
  }
}

async function saveLlm(): Promise<void> {
  // 扩展请求体：留空 = 清空；非法 JSON 拦截在本地，不上报后端
  let extraBody: Record<string, unknown> = {}
  const raw = draft.extra_body_json.trim()
  if (raw) {
    try { extraBody = JSON.parse(raw) } catch { message()?.(it('扩展请求体不是合法 JSON，请修正后再保存'), 'error'); return }
    if (!extraBody || typeof extraBody !== 'object' || Array.isArray(extraBody)) {
      message()?.(it('扩展请求体必须是 JSON 对象（键值对）'), 'error'); return
    }
  }
  try {
    const llm: Record<string, unknown> = {
      provider: draft.provider, model: draft.model, base_url: draft.base_url,
      temperature: draft.temperature,
      max_tokens: draft.max_tokens, max_context_tokens: draft.max_context_tokens,
      enable_thinking: draft.enable_thinking,
      reasoning_effort: validTierFor(llmTierCap.value, draft.reasoning_effort),
      timeout_seconds: draft.timeout_seconds,
      retry_count: draft.retry_count,
      retry_cooldown_seconds: draft.retry_cooldown_seconds,
      extra_body: extraBody,
      tool_protocol: draft.tool_protocol,
    }
    // 三态：未触碰不带键（后端保留已存密钥）；触碰过按输入上报，空串 = 清除
    if (apiKeyTouched.value) llm.api_key = draft.api_key.trim()
    await api.config({ llm })
    message()?.(it('已保存并生效'))
    draft.api_key = ''
    apiKeyTouched.value = false
  } catch (e: any) { message()?.(e.message, 'error') }
  void import('../store').then(m => m.refresh(true))
}

async function saveNotify(): Promise<void> {
  notifySaving.value = true
  try {
    await api.config({ notify: { sound: notifyDraft.sound, system: notifyDraft.system } })
    message()?.(it('已保存并生效（下个任务结束即按新开关提醒）'))
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { notifySaving.value = false }
  void import('../store').then(m => m.refresh(true))
}

// ---- 数据脱敏保存：正则按行拆分、去空行；后端校验（≤20 条/可编译）失败 400 透传 ----
async function saveMasking(): Promise<void> {
  maskingSaving.value = true
  try {
    const custom_patterns = maskingDraft.patternsText
      .split('\n').map(l => l.trim()).filter(Boolean)
    await api.config({ masking: {
      enabled: maskingDraft.enabled,
      enhanced_rules: maskingDraft.enhanced_rules,
      custom_patterns,
    } })
    message()?.(it('已保存并生效（进行中任务的已脱敏内容保持原映射）'))
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { maskingSaving.value = false }
  void import('../store').then(m => m.refresh(true))
}

// ---- 审查 Agent 保存：模型三态 + 未配置模型时清除绑定（后端 null=审查未启用） ----
async function saveReview(): Promise<void> {
  reviewSaving.value = true
  try {
    const hasModel = reviewDraft.model.trim().length > 0
    if (hasModel && effTaskModel().value && reviewDraft.model.trim().toLowerCase() === effTaskModel().value.trim().toLowerCase()) {
      message()?.(it('审查模型不能与任务模型相同（') + effTaskModel().value + it('）——请换一个独立模型'), 'error')
      return
    }
    const llm = hasModel ? {
      provider: reviewDraft.provider,
      base_url: reviewDraft.base_url.trim(),
      model: reviewDraft.model.trim(),
      enable_thinking: reviewDraft.enable_thinking,
      reasoning_effort: validTierFor(reviewTierCap.value, reviewDraft.reasoning_effort),
      ...(reviewKeyTouched.value ? { api_key: reviewDraft.api_key.trim() } : {}),
      ...(reviewDraft.tool_protocol ? { tool_protocol: reviewDraft.tool_protocol } : {}),
    } : null
    await api.config({
      review: {
        enabled: reviewDraft.enabled,
        llm,
        max_turns: reviewDraft.max_turns,
        max_review_rounds: reviewDraft.max_review_rounds,
        allow_test_commands: reviewDraft.allow_test_commands,
        squash_merge: reviewDraft.squash_merge,
        security_enabled: reviewDraft.security_enabled,
        security_fail_on: reviewDraft.security_fail_on,
        max_issues: reviewDraft.max_issues,
        require_evidence: reviewDraft.require_evidence,
        require_rework_verification: reviewDraft.require_rework_verification,
        verify_repro: reviewDraft.verify_repro,
      },
    })
    if (!hasModel) message()?.(it('已保存：审查未启用（未配置审查模型）'))
    else message()?.(it('已保存：审查门已对全部项目默认生效（项目级可单独关闭）'))
    reviewDraft.api_key = ''
    reviewKeyTouched.value = false
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { reviewSaving.value = false }
  void import('../store').then(m => m.refresh(true))
}

async function fetchReviewModelList(): Promise<void> {
  reviewFetching.value = true
  try {
    const r = await api.models({
      provider: reviewDraft.provider,
      base_url: reviewDraft.base_url.trim(),
      api_key: reviewDraft.api_key.trim(),
      model: reviewDraft.model.trim(),
    })
    reviewModelOptions.value = r.models
    recordModelTierCaps(fetchedTierCaps, reviewDraft.provider,
      reviewDraft.base_url.trim() || store.state?.llm?.base_url || '', r.models)
    message()?.(tFmt('已获取 {p0} 个模型', { p0: r.models.length }))
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { reviewFetching.value = false }
}

/** 当前生效任务模型（全局 llm 配置）：审查模型互斥校验基准 */
function effTaskModel(): { value: string } {
  return { value: store.state?.llm.model || '' }
}

// ---- 任务评论与 @Agent：保存后立即生效 ----
const commentsSaving = shallowRef(false)
async function saveComments(): Promise<void> {
  commentsSaving.value = true
  try {
    await api.config({ task_comments: {
      enabled: draft.comments_enabled,
      max_concurrent: draft.comments_max_concurrent,
      max_per_task: draft.comments_max_per_task,
      max_per_task_daily: draft.comments_max_per_task_daily,
      max_turns: draft.comments_max_turns,
    } })
    message()?.(it('任务评论与 @Agent 设置已保存并立即生效'))
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { commentsSaving.value = false }
  void import('../store').then(m => m.refresh(true))
}

// ---- Git 自动化（全局默认）：保存后立即生效 ----
const gitSaving = shallowRef(false)
async function saveGit(): Promise<void> {
  gitSaving.value = true
  try {
    await api.config({ git: {
      commit_and_merge: draft.git_commit_and_merge,
      author_name: draft.git_author_name.trim(),
      author_email: draft.git_author_email.trim(),
    } })
    message()?.(it('Git 自动化设置已保存并立即生效'))
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { gitSaving.value = false }
  void import('../store').then(m => m.refresh(true))
}

// ---- 网络与反向代理：CORS / 信任代理链 / 公网地址 / 启动打开浏览器 ----
const webSaving = shallowRef(false)
async function saveWebSettings(): Promise<void> {
  webSaving.value = true
  try {
    await api.config({ web: {
      cors_origins: draft.web_cors.split(',').map(s => s.trim()).filter(Boolean),
      trusted_proxies: draft.web_trusted.split(',').map(s => s.trim()).filter(Boolean),
      public_url: draft.web_public_url.trim(),
      open_browser: draft.web_open_browser,
    } })
    message()?.(it('网络与反向代理设置已保存并立即生效'))
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { webSaving.value = false }
  void import('../store').then(m => m.refresh(true))
}

async function saveSched(): Promise<void> {
  try {
    await api.config({
      scheduler: { interval_seconds: draft.interval, max_parallel_agents: draft.parallel },
      web: { port: draft.port },
      logging: {
        level: draft.log_level,
        file: draft.log_file.trim() || 'logs/orcsy.log',
        retention_days: draft.retention, max_total_mb: draft.max_total_mb,
      },
    })
    message()?.(it('已保存（端口下次启动生效；日志文件路径、日志级别与归档清理立即生效）'))
  } catch (e: any) { message()?.(e.message, 'error') }
  void import('../store').then(m => m.refresh(true))
}

// ---- 看板访问密码保存：只带 auth_password 键（后端 web 其余字段键缺失=保持现
// 值），与调度/端口/日志保留解耦——改密码不再顺带提交半编辑的其它草稿值 ----
async function saveAuthPwd(): Promise<void> {
  if (!authPwdTouched.value && !authPwdClear.value) {
    message()?.(it('密码未修改，无需保存'), 'info')
    return
  }
  try {
    const r = await api.config({ web: { auth_password: authPwdClear.value ? '' : authPwd.value } })
    // 后端可能在清除密码时自动收回非回环绑定（关闭手机远程连接），返回消息里带说明
    const note = (r as { message?: string })?.message || ''
    if (authPwdClear.value) {
      message()?.(note || it('已保存：看板密码保护已关闭'), 'success')
    } else {
      message()?.(note || it('已保存：登录密码已更新，旧会话已失效，请重新登录'), 'success')
    }
    authPwd.value = ''
    authPwdTouched.value = false
    authPwdClear.value = false
  } catch (e: any) { message()?.(e.message, 'error') }
  void import('../store').then(m => m.refresh(true))
}

// ---- 运行台账（V1-R1）：保存即重建台账单例（开关/保留期热生效，无需重启） ----
const runlogSaving = shallowRef(false)
async function saveRunlog(): Promise<void> {
  if (runlogBusy.value) {
    message()?.(it('运行台账正在迁移，请等待完成后再修改'), 'warning')
    return
  }
  runlogSaving.value = true
  try {
    await api.config({ runlog: {
      enabled: draft.runlog_enabled,
      retention_days: draft.runlog_retention,
      max_total_mb: draft.runlog_max_mb,
      dir: draft.runlog_dir.trim(),
    } })
    message()?.(it('运行台账设置已保存并立即生效'))
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { runlogSaving.value = false }
  void import('../store').then(m => m.refresh(true))
}

function pickRunlogDir(): void {
  openDirBrowser(draft.runlog_dir || '', (p) => { draft.runlog_dir = p }, 'dir')
}

// ---- 预算硬闸：保存后立即生效 ----
const budgetSaving = shallowRef(false)
// 币种选项：符号通用，无需翻译
const budgetCurrencyOptions = [
  { label: '¥ CNY', value: 'cny' },
  { label: '$ USD', value: 'usd' },
]
// 汇率来源下拉（文案走翻译，故用 computed）
const budgetRateSourceOptions = computed(() => [
  { label: it('自动获取'), value: 'auto' },
  { label: it('手动填写'), value: 'manual' },
])
// 当前生效汇率：来自 /api/state 的只读缓存（后端不在这条请求里触网）
const budgetRateLive = computed(() => store.state?.budget_cfg?.usd_to_cny_live || null)
// 来源 key → 文案；后端 label 是中文原文，这里按 key 取翻译
const budgetRateSourceLabel = computed(() => {
  const key = budgetRateLive.value?.source || ''
  return { chinamoney: it('中国货币网中间价'), jsdelivr: it('jsDelivr 汇率数据'),
           manual: it('手动填写'), fallback: it('手动值（自动获取尚未成功）') }[key] || ''
})
function fmtRateTime(ts: number): string {
  return new Date(ts * 1000).toLocaleString()
}
const budgetRateRefreshing = shallowRef(false)
async function refreshExchangeRate(): Promise<void> {
  budgetRateRefreshing.value = true
  try {
    const r = await api.budgetRefreshExchangeRate()
    if (r.message) message()?.(r.message)
    else message()?.(r.refreshed ? it('汇率已更新') : it('汇率更新失败，继续使用现有汇率'),
                      r.refreshed ? 'success' : 'warning')
    await import('../store').then(m => m.refresh(true))
    // auto 模式下后端会把回退值同步为最近一次成功汇率，刷新后同步到草稿，避免界面仍显示旧默认值
    if (r.refreshed && draft.budget_rate_source === 'auto' && r.rate_info?.rate) {
      draft.budget_usd_rate = Number(Number(r.rate_info.rate).toFixed(4))
    }
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { budgetRateRefreshing.value = false }
}
async function saveBudget(): Promise<void> {
  // 单价表行 → 「模型名 → {prompt, completion, cache, currency?}」对象；空行忽略，重复模型名拦截。
  // 人民币行不带 currency（后端缺省即人民币、不落盘），美元行显式标 usd
  const prices: Record<string, { prompt: number, completion: number, cache: number, currency?: 'usd' }> = {}
  for (const row of draft.budget_prices) {
    const model = (row.model || '').trim()
    if (!model) continue
    if (prices[model]) { message()?.(tFmt('单价表模型名重复：{p0}', { p0: model }), 'error'); return }
    prices[model] = {
      prompt: Number(row.prompt) || 0,
      completion: Number(row.completion) || 0,
      cache: Number(row.cache) || 0,
      ...(row.currency === 'usd' ? { currency: 'usd' as const } : {}),
    }
  }
  budgetSaving.value = true
  try {
    await api.config({ budget: {
      enabled: draft.budget_enabled,
      max_tokens_per_task: draft.budget_task_tokens,
      max_tokens_per_project_per_day: draft.budget_day_tokens,
      max_cost_per_task_cny: draft.budget_task_cost,
      usd_to_cny: draft.budget_usd_rate,
      usd_to_cny_source: draft.budget_rate_source,
      prices,
    } })
    message()?.(it('预算设置已保存并立即生效'))
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { budgetSaving.value = false }
  void import('../store').then(m => m.refresh(true))
}

// ---- 熔断停机（V1-R4）：保存后立即生效；触发后需人工恢复 ----
const resilienceSaving = shallowRef(false)
async function saveResilience(): Promise<void> {
  resilienceSaving.value = true
  try {
    await api.config({ resilience: {
      enabled: draft.res_enabled,
      max_consecutive_failures: draft.res_consec,
      window_minutes: draft.res_window,
      max_failure_rate: (draft.res_rate_pct || 0) / 100,
      min_samples: draft.res_samples,
      auto_resume: draft.res_auto,
    } })
    message()?.(it('熔断设置已保存并立即生效'))
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { resilienceSaving.value = false }
  void import('../store').then(m => m.refresh(true))
}

// ---- 出网白名单（V1-R6）：保存后立即生效；off 仅用于排障 ----
const egressSaving = shallowRef(false)
async function saveEgress(): Promise<void> {
  egressSaving.value = true
  try {
    await api.config({ egress: {
      mode: draft.egress_mode,
      extra_hosts: draft.egress_extra,
      audit: draft.egress_audit,
    } })
    message()?.(it('出网白名单已保存并立即生效'))
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { egressSaving.value = false }
  void import('../store').then(m => m.refresh(true))
}
const egressStatus = computed(() => store.state?.egress_status)

// ---- 备份与归档：存储目标 + 配置备份/项目归档 ----
const backupSaving = shallowRef(false)
function newTarget(): Record<string, string> {
  return { name: '', type: 'webdav', dir: '', url: '', username: '', password: '',
           endpoint: '', bucket: '', region: '', access_key: '', secret_key: '', session_token: '' }
}
function addTarget(): void { targetsDraft.value.push(newTarget()) }
function removeTarget(i: number): void { targetsDraft.value.splice(i, 1) }
const targetOptions = computed(() => [
  { label: it('local — 配置目录 backups/'), value: 'local' },
  ...targetsDraft.value.filter(t => (t.name || '').trim())
    .map(t => ({ label: (t.name || '').trim(), value: (t.name || '').trim() })),
])
async function saveBackup(): Promise<void> {
  backupSaving.value = true
  try {
    const storage_targets: Record<string, any> = {}
    for (const t of targetsDraft.value) {
      const name = (t.name || '').trim()
      if (!name) continue
      const entry: any = { type: t.type }
      if (t.type === 'local') {
        if (t.dir) entry.dir = t.dir
      } else if (t.type === 'webdav') {
        entry.url = (t.url || '').trim()
        entry.username = t.username || ''
        if (t.password) entry.password = t.password  // 非空才上报（三态）
      } else {
        entry.endpoint = (t.endpoint || '').trim()
        entry.bucket = (t.bucket || '').trim()
        entry.region = t.region || ''
        if (t.access_key) entry.access_key = t.access_key
        if (t.secret_key) entry.secret_key = t.secret_key
        if (t.session_token) entry.session_token = t.session_token
      }
      storage_targets[name] = entry
    }
    await api.config({
      storage_targets,
      backup: { enabled: backupDraft.backup_enabled, target: backupDraft.backup_target,
                keep_last: backupDraft.backup_keep,
                schedule_enabled: backupDraft.backup_schedule_enabled,
                schedule_interval: backupDraft.backup_schedule_interval,
                schedule_unit: backupDraft.backup_schedule_unit },
      archive: { enabled: backupDraft.archive_enabled, target: backupDraft.archive_target,
                 include_runs: backupDraft.archive_include_runs, keep_last: backupDraft.archive_keep },
    })
    message()?.(it('备份与归档设置已保存并立即生效'))
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { backupSaving.value = false }
  void import('../store').then(m => m.refresh(true))
}
// ---- 手动触发：立即备份 / 立即归档 ----
const backupNowSaving = shallowRef(false)
async function backupNow(): Promise<void> {
  backupNowSaving.value = true
  try {
    const r = await api.backup()
    if (r.kind === 'local') {
      message()?.(it('配置备份完成：') + (r.path || ''))
    } else {
      message()?.(it('配置备份完成并推送到 ') + r.kind + '：' + (r.handle || ''))
    }
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { backupNowSaving.value = false }
}
const archiveNowSaving = shallowRef(false)
const archiveProject = ref('')
const archiveProjectOptions = computed(() =>
  (store.state?.projects || []).map((p: any) => ({ label: p.name, value: p.name })))
async function archiveNow(): Promise<void> {
  const name = archiveProject.value
  if (!name) { message()?.(it('请先选择要归档的项目'), 'error'); return }
  archiveNowSaving.value = true
  try {
    const r = await api.archive(name)
    if (r.kind === 'local') {
      message()?.(it('项目归档完成：') + (r.path || ''))
    } else {
      message()?.(it('项目归档完成并推送到 ') + r.kind + '：' + (r.handle || ''))
    }
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { archiveNowSaving.value = false }
}
const probeSaving = shallowRef(false)
async function testTarget(i: number): Promise<void> {
  const t = targetsDraft.value[i]
  if (!t) return
  probeSaving.value = true
  try {
    const r = await api.storageProbe({
      type: t.type, dir: t.dir, url: t.url, username: t.username,
      password: t.password, endpoint: t.endpoint, bucket: t.bucket,
      region: t.region, access_key: t.access_key, secret_key: t.secret_key,
      session_token: t.session_token,
    })
    if (r.ok) {
      const kids = (r.children || []).join('、')
      message()?.((kids ? it('目标可访问，子目录/文件：') + kids : it('目标可访问')), 'success')
    } else {
      message()?.(r.message || it('测试失败'), 'error')
    }
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { probeSaving.value = false }
}

const pausedProjects = computed(() =>
  (store.state?.projects || []).filter(p => p.health?.paused))

async function resumeProject(name: string): Promise<void> {
  try {
    await api.resumeProject(name)
    message()?.(tFmt('项目 {p0} 已恢复', { p0: name }), 'success')
  } catch (e: any) { message()?.(e.message, 'error') }
  void import('../store').then(m => m.refresh(true))
}

// ---- 写操作审计（V1-R5）：只读最近记录 ----
const auditEntries = ref<AuditEntryT[]>([])
const auditLoading = shallowRef(false)
const auditAction = shallowRef('')
const auditActor = shallowRef('')

async function loadAudit(): Promise<void> {
  auditLoading.value = true
  try {
    const r = await api.audit({
      limit: 300, action: auditAction.value.trim(), actor: auditActor.value.trim(),
    })
    auditEntries.value = r.entries || []
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { auditLoading.value = false }
}

watch(() => settingsSection.value, (s) => {
  if (s === 'audit') void loadAudit()
}, { immediate: true })

// ---- 目录迁移：迁移中锁定台账设置与回放，每秒轮询进度 ----
const mig = computed(() => store.state?.runlog_migration)
const runlogBusy = computed(() => mig.value?.state === 'running')
const migPercent = computed(() => Math.min(100, Math.max(0, mig.value?.percent || 0)))
let migTimer: ReturnType<typeof setInterval> | null = null

function fmtMB(n?: number): string {
  return `${((n || 0) / 1048576).toFixed(1)} MB`
}

async function pollMigration(): Promise<void> {
  try {
    const r = await api.runlogMigration()
    if (store.state) store.state.runlog_migration = r.migration
  } catch { /* 轮询失败静默，下一轮再试 */ }
}

watch(() => mig.value?.state, (s, prev) => {
  if (s === 'running') {
    if (!migTimer) migTimer = setInterval(pollMigration, 1000)
  } else if (migTimer) {
    clearInterval(migTimer); migTimer = null
  }
  if (s === 'done' && prev === 'running') {
    message()?.(it('运行台账目录迁移完成'), 'success')
    draft.runlog_dir = store.state?.runlog?.dir ?? ''
    void import('../store').then(m => m.refresh(true))
  }
  if (s === 'failed' && prev === 'running') {
    message()?.(it('运行台账目录迁移失败，请查看错误后重试或改回原目录'), 'error')
  }
}, { immediate: true })

async function retryRunlogMigration(): Promise<void> {
  try {
    const r = await api.retryRunlogMigration()
    if (store.state) store.state.runlog_migration = r.migration
    message()?.(it('已重新开始迁移'))
  } catch (e: any) { message()?.(e.message, 'error') }
}

onUnmounted(() => { if (migTimer) { clearInterval(migTimer); migTimer = null } })

// ---- 看板登录密码（web.auth_password）：留空保持不变 / 输入即改 / 清除即关鉴权 ----
const authPwd = shallowRef('')
const authPwdTouched = shallowRef(false)
const authPwdClear = shallowRef(false)
function onPwdInput(v: string): void {
  authPwd.value = v
  authPwdTouched.value = v.length > 0
  if (v) authPwdClear.value = false  // 重新输入视为放弃「清除」
}
function clearAuthPwd(): void {
  authPwd.value = ''
  authPwdTouched.value = false
  authPwdClear.value = true
}

const autostartSupported = computed(() => store.state?.app_autostart?.supported !== false)

async function toggleAutostart(enabled: boolean): Promise<void> {
  if (!autostartSupported.value) {
    message()?.(it('当前系统不支持开机自启动（仅 Windows 安装版支持）'), 'warning')
    return
  }
  try {
    const r = await api.autostart(enabled)
    message()?.(r?.message || (it('开机自启动已') + (enabled ? it('开启') : it('关闭'))))
  } catch (e: any) { message()?.(e.message, 'error') }
  void import('../store').then(m => m.refresh(true))
}

async function saveHarnessRegistry(): Promise<void> {
  harnessSaving.value = true
  try {
    let parsed: Record<string, any>
    if (harnessJsonMode.value) {
      parsed = JSON.parse(harnessDraft.value || '{}')
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error(it('Harness 注册表必须是 JSON 对象（名称 → 启动契约）'))
      }
      harnessRows.value = rowsFromHarnessRegistry(parsed)
    } else {
      parsed = harnessRegistryFromRows()
      harnessDraft.value = JSON.stringify(parsed, null, 2)
    }
    await api.config({ harnesses: parsed })
    message()?.(it('Harness 注册表已保存并生效'))
    void import('../store').then(m => m.refresh(true))
  } catch (e: any) {
    message()?.(e.message, 'error')
  } finally {
    harnessSaving.value = false
  }
}

async function saveTools(): Promise<void> {
  toolsSaving.value = true
  try {
    const defaultOff = new Set(store.state?.default_off_tools ?? [
      ...browserTools, ...devServerTools, 'http_request',
    ])
    // 常规工具未列出=启用（仅上报 false）；调试类工具未列出=关闭（仅上报 true）
    const toolsPayload: Record<string, boolean> = {}
    for (const [k, v] of Object.entries(toolsDraft)) {
      if (defaultOff.has(k)) {
        if (v) toolsPayload[k] = true
      } else {
        if (!v) toolsPayload[k] = false
      }
    }
    // 命令白名单同理：只上报禁用的命令
    const cmdsOff = Object.fromEntries(
      Object.entries(commandsDraft).filter(([, v]) => !v))
    // 环境变量：多行 KEY=VALUE → 字典。兼容 YAML 冒号写法（README/配置示例就是
    // 冒号形式，复制粘贴进来不能静默丢）；无法解析的行收集起来明确告知，不吞
    const envVars: Record<string, string> = {}
    const skipped: string[] = []
    for (const line of envDraft.value.split('\n')) {
      const s = line.trim()
      if (!s || s.startsWith('#')) continue
      const eq = s.indexOf('=')
      const co = s.indexOf(':')
      const cut = eq > 0 ? eq : co > 0 ? co : -1
      if (cut <= 0) { skipped.push(s); continue }
      const k = s.slice(0, cut).trim()
      const v = s.slice(cut + 1).trim()
      if (!k || !v) { skipped.push(s); continue }
      envVars[k] = v
    }
    if (skipped.length) {
      message()?.(tFmt('以下行无法解析为 KEY=VALUE，已跳过：{p0}', { p0: skipped.join('；') }), 'warning')
    }
    await api.config({
      tools: toolsPayload,
      commands: cmdsOff,
      env: { vars: envVars, path_autofix: pathAutofix.value },
      permissions: { mode: permDraft.mode, timeout_minutes: permDraft.timeout_minutes },
      operation_policy: {
        enabled: opRiskDraft.enabled,
        rules: { ...opRiskDraft.rules },
        deny_patterns: opRiskDraft.deny_patterns
          .split(/[\n,;]+/).map(s => s.trim()).filter(Boolean),
      },
      transactional_sandbox: {
        enabled: txSandboxDraft.enabled,
        mode: 'worktree',
        rollback_on: [...txSandboxDraft.rollback_on],
      },
      exec_sandbox: {
        enabled: execSandboxDraft.enabled,
        scrub_env: execSandboxDraft.scrub_env,
        env_allow: execSandboxDraft.env_allow
          .split(/[\n,;]+/).map(s => s.trim()).filter(Boolean),
        command_prefix: execSandboxDraft.command_prefix
          .split(/\s+/).map(s => s.trim()).filter(Boolean),
        windows: {
          enabled: execSandboxDraft.win_enabled,
          profile: execSandboxDraft.win_profile.trim() || 'OrcsySandbox',
          grant_project_acl: execSandboxDraft.win_grant_acl,
          grant_paths: execSandboxDraft.win_grant_paths
            .split(/[\n,;]+/).map(s => s.trim()).filter(Boolean),
          job_memory_mb: execSandboxDraft.win_job_memory_mb ?? 0,
          job_process_limit: execSandboxDraft.win_job_process_limit ?? 0,
          mode: execSandboxDraft.win_mode,
          localuser_name: execSandboxDraft.win_localuser_name.trim() || 'OrcsySandboxUser',
          network_mode: execSandboxDraft.win_network_mode,
          network_allow: execSandboxDraft.win_network_allow
            .split(/[\n,;]+/).map(s => s.trim()).filter(Boolean),
        },
      },
      code_graph: {
        enabled: codeGraphDraft.enabled,
        max_files: codeGraphDraft.max_files,
        max_file_kb: codeGraphDraft.max_file_kb,
      },
      lsp: {
        enabled: lspDraft.enabled,
        timeout_seconds: lspDraft.timeout_seconds,
        max_results: lspDraft.max_results,
        languages: lspDraft.languages,
      },
      replan: {
        enabled: replanDraft.enabled,
        max_replans: replanDraft.max_replans,
        time_multiplier: replanDraft.time_multiplier,
      },
      local_debug: {
        browser: localDebugDraft.browser,
        browser_executable: localDebugDraft.browser_executable.trim(),
        headless: localDebugDraft.headless,
        allowed_hosts: localDebugDraft.hosts_text.split(/[\n,;]+/).map(s => s.trim()).filter(Boolean),
        navigation_timeout_seconds: localDebugDraft.navigation_timeout_seconds,
        service_ready_timeout_seconds: localDebugDraft.service_ready_timeout_seconds,
        max_services: localDebugDraft.max_services,
        artifacts_retention_days: localDebugDraft.artifacts_retention_days,
      },
    })
    message()?.(it('工具 / 命令白名单 / 访问权限已保存并生效'))
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { toolsSaving.value = false }
  void import('../store').then(m => m.refresh(true))
}

// ---- 镜像源管理与测速选源 ----

const mirrorCategories = computed(() => store.state?.mirror_categories ?? [])
const catOptions = computed(() =>
  mirrorCategories.value.map(c => ({ label: c.label, value: c.key })))

/** 某类别的行 = 服务端内置清单 + 本地草稿新增的自定义源（与内置重复的不再显示） */
function mirrorRows(cat: string): MirrorRowT[] {
  const builtin = store.state?.mirrors_catalog?.[cat] ?? []
  const builtinUrls = new Set(builtin.map(r => r.url))
  const customs: MirrorRowT[] = (mirrorCustom.value[cat] ?? [])
    .filter(u => !builtinUrls.has(u))
    .map(u => ({ url: u, label: it('用户添加'), builtin: false, enabled: true, test_url: u }))
  return [...builtin, ...customs]
}

function mirrorEnabled(url: string): boolean {
  return !mirrorDisabled.value.includes(url)
}

function toggleMirror(url: string, on: boolean): void {
  mirrorDisabled.value = on
    ? mirrorDisabled.value.filter(u => u !== url)
    : [...new Set([...mirrorDisabled.value, url])]
}

function removeCustom(cat: string, url: string): void {
  mirrorCustom.value = {
    ...mirrorCustom.value,
    [cat]: (mirrorCustom.value[cat] ?? []).filter(u => u !== url),
  }
  mirrorDisabled.value = mirrorDisabled.value.filter(u => u !== url)
}

function addCustom(): void {
  const url = addUrl.value.trim()
  if (!/^https?:\/\/\S+$/.test(url)) {
    message()?.(it('请填写 http(s):// 开头、可直接访问的镜像 URL'), 'error')
    return
  }
  const list = mirrorCustom.value[addCat.value] ?? []
  if (list.includes(url)) { message()?.('该源已添加过', 'warning'); return }
  mirrorCustom.value = { ...mirrorCustom.value, [addCat.value]: [...list, url] }
  addUrl.value = ''
  message()?.(it('已添加，点「保存镜像源配置」后生效（Agent 测速时会一并探测）'))
}

/** 延迟徽标：≤800ms 绿 / ≤2500ms 黄 / 更慢或不可达红 / 未测灰 */
function latencyTag(url: string): { type: 'success' | 'warning' | 'error' | 'default'; text: string } {
  if (!(url in mirrorSpeeds.value)) return { type: 'default', text: '未测' }
  const ms = mirrorSpeeds.value[url]
  if (ms == null) return { type: 'error', text: '不可达' }
  if (ms <= 800) return { type: 'success', text: `${Math.round(ms)}ms` }
  if (ms <= 2500) return { type: 'warning', text: `${Math.round(ms)}ms` }
  return { type: 'error', text: `${Math.round(ms)}ms 慢` }
}

const mirrorsDirty = computed(() => {
  const cfg = store.state?.mirrors_cfg
  if (!cfg) return false
  const norm = (c: Record<string, string[]>, d: string[]) =>
    JSON.stringify({ c, d: [...d].sort() })
  return norm(mirrorCustom.value, mirrorDisabled.value)
      !== norm(cfg.custom ?? {}, cfg.disabled ?? [])
})

function syncMirrorDraft(): void {
  const s = store.state
  if (!s) return
  mirrorCustom.value = JSON.parse(JSON.stringify(s.mirrors_cfg?.custom ?? {}))
  mirrorDisabled.value = [...(s.mirrors_cfg?.disabled ?? [])]
}

async function saveMirrors(): Promise<void> {
  mirrorsSaving.value = true
  try {
    const custom = Object.fromEntries(
      Object.entries(mirrorCustom.value).filter(([, v]) => v.length))
    await api.config({ mirrors: { custom, disabled: mirrorDisabled.value } })
    message()?.(it('镜像源配置已保存并生效'))
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { mirrorsSaving.value = false }
  const m = await import('../store')
  await m.refresh(true)
  syncMirrorDraft()  // 以后端清洗结果为准（去重/校验后的落盘值）
}

async function testMirrors(category?: string): Promise<void> {
  if (category) mirrorTestingCat.value = category
  else mirrorTesting.value = true
  try {
    const r = await api.mirrorTest(category)
    mirrorSpeeds.value = r.speeds?.results ?? {}
    mirrorTestedAt.value = r.speeds?.tested_at ?? ''
    message()?.(r.message || it('测速完成'), 'success')
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { mirrorTesting.value = false; mirrorTestingCat.value = null }
}

async function applyMirrors(): Promise<void> {
  mirrorApplying.value = true
  try {
    const r = await api.mirrorApply()
    message()?.(r.message || it('已应用最快源'), 'success')
    const m = await import('../store')
    await m.refresh(true)
    // env.vars 被后端覆盖：同步刷新环境变量草稿，
    // 防止之后点「保存工具与权限」用旧文本框内容覆盖掉刚应用的最快源
    const s = store.state
    if (s) envDraft.value = Object.entries(s.env_cfg ?? {})
      .map(([k, v]) => `${k}=${v}`).join('\n')
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { mirrorApplying.value = false }
}

// 测速结果跟随轮询刷新（Agent 端 speedtest_mirrors 自测后看板即时可见；
// 只覆盖展示数据，不碰 custom/disabled 草稿——编辑中不被冲掉）
watch(() => store.state?.mirror_speeds, (sp) => {
  if (!sp) return
  mirrorSpeeds.value = sp.results ?? {}
  mirrorTestedAt.value = sp.tested_at ?? ''
})

// ---- 软件更新：保存更新源 / 手动检查 / 手动导入本地安装包 ----
const updSaving = shallowRef(false)
async function saveUpdate(): Promise<void> {
  updSaving.value = true
  try {
    const update: Record<string, unknown> = {
      repo: updDraft.repo.trim(), auto_check: updDraft.auto_check,
      channel: updDraft.channel,
    }
    // 三态：未触碰不带键（后端保留已存令牌）；触碰过按输入上报，空串 = 清除
    if (updTokenTouched.value) update.token = updDraft.token.trim()
    await api.config({ update })
    message()?.(it('更新配置已保存'))
    updDraft.token = ''
    updTokenTouched.value = false
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { updSaving.value = false }
}

const updChecking = shallowRef(false)
async function checkUpdateNow(): Promise<void> {
  updChecking.value = true
  try {
    const r = await api.updateCheck()
    if (r.phase === 'available') message()?.(tFmt('发现新版本 v{p0}，可点顶部「更新到 {p1}」安装', { p0: fmtVer(r.latest), p1: fmtVer(r.latest) }), 'success')
    else message()?.(tFmt('已是最新版本（v{p0}）', { p0: r.current }), 'success')
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { updChecking.value = false }
}

// ---- 手动导入本地安装包：选 zip → 版本对照（同/异版本均允许） → 零 UAC 静默安装 ----
const localPkg = shallowRef('')
const pkgInstalling = shallowRef(false)
function pickPackage(): void {
  openDirBrowser('', (p) => { localPkg.value = p }, 'file')
}
const pkgName = computed(() => localPkg.value.split(/[\\/]/).pop() || '')
const pkgVersion = computed(() => {
  const m = pkgName.value.match(/(\d+\.\d+(?:\.\d+){0,2})/)
  return m ? m[1] : ''
})
const pkgTag = computed(() => {
  const cur = store.state?.version || ''
  if (!pkgVersion.value)
    return { type: 'warning' as const, text: '版本未知（文件名未识别到版本号，仍可安装）' }
  const c = cmpVersion(pkgVersion.value, cur)
  if (c === 0) return { type: 'default' as const, text: `同版本 v${pkgVersion.value}（覆盖重装）` }
  return c > 0
    ? { type: 'success' as const, text: `升级 v${cur} → v${pkgVersion.value}` }
    : { type: 'warning' as const, text: `降级 v${cur} → v${pkgVersion.value}` }
})
function installPackage(): void {
  if (!localPkg.value) return
  const target = pkgVersion.value
  window.$dialog?.warning({
    title: target ? tFmt('安装更新包 v{p0}', { p0: target }) : it('安装更新包（版本未知）'),
    content: tFmt('目标文件：{p0}\n\n注意：若正在执行任务会被中断。安装在后台静默进行', { p0: localPkg.value })
      + it('（全程无 UAC 弹窗，装回程序当前目录），完成后应用自动重启，本页面自动刷新。')
      + it('升级过程中出错会写安装日志并自动打开日志文档；全程无错误则不打开日志。'),
    positiveText: it('安装更新包'),
    negativeText: it('取消'),
    onPositiveClick() {
      pkgInstalling.value = true
      api.updateInstall(localPkg.value)
        .then(() => {
          // 挂目标版本（未知按当前版本核对）；遮罩立即出现，应用回归后自动刷新
          beginRestartWait(target || store.state?.version || '', 'update')
          message()?.(it('正在静默升级，应用将短暂离线并自动重启'), 'success')
        })
        .catch((e: any) => { message()?.(e.message, 'error') })
        .finally(() => { pkgInstalling.value = false })
    },
  })
}


// ---- 模型列表与规格自动填充 ----
const fetching = shallowRef(false)
const testing = shallowRef(false)
const modelSpecs = ref<ModelInfo[]>([])
// label 必须与 value 一致：naive 选中后按 label 回填输入框，带标注的 label
// 会被当成模型名存进配置（曾导致「step-5-preview（977K）」404）
const modelOptions = computed(() =>
  modelSpecs.value.map(m => ({ label: m.id, value: m.id })))

// 全局预设池各角色可用模型选项（仅动态聚合实际配置与在线拉取的真实模型，不硬编码任何预设）
const profileModelOptions = computed(() => {
  const set = new Set<string>()
  if (draft.model?.trim()) set.add(draft.model.trim())
  if (store.state?.llm?.model) set.add(store.state.llm.model)
  for (const m of modelSpecs.value) {
    if (m.id) set.add(m.id)
  }
  if (reviewDraft.model?.trim()) set.add(reviewDraft.model.trim())
  for (const m of reviewModelOptions.value) {
    if (m.id) set.add(m.id)
  }
  for (const p of Object.values(profilesDraft.value || {})) {
    if (p.llm?.model?.trim()) set.add(p.llm.model.trim())
  }
  return Array.from(set).map(id => ({ label: id, value: id }))
})
// 预算单价表的模型名选项：聚合同样来源（当前配置用到的模型 + 在线拉取列表）；
// 选择器另配 filterable + tag，不在列表里的模型名仍可直接手填
const budgetPriceModelOptions = computed(() => {
  const set = new Set<string>()
  if (store.state?.llm?.model) set.add(store.state.llm.model)
  for (const m of modelSpecs.value) if (m.id) set.add(m.id)
  if (reviewDraft.model?.trim()) set.add(reviewDraft.model.trim())
  for (const p of Object.values(profilesDraft.value || {})) {
    if (p.llm?.model?.trim()) set.add(p.llm.model.trim())
  }
  for (const row of draft.budget_prices) if (row.model?.trim()) set.add(row.model.trim())
  return Array.from(set).map(id => ({ label: id, value: id }))
})
// 选中模型的规格摘要（厂商风格单位显示，如「上下文 1M · 最大输出 32K」）
const selectedSpec = computed(() =>
  modelSpecs.value.find(m => m.id.toLowerCase() === draft.model.trim().toLowerCase()))

async function fetchModels(): Promise<void> {
  fetching.value = true
  try {
    const r = await api.models({
      provider: draft.provider, base_url: draft.base_url.trim(), api_key: draft.api_key.trim(),
    })
    modelSpecs.value = r.models
    recordModelTierCaps(fetchedTierCaps, draft.provider,
      draft.base_url.trim() || store.state?.llm?.base_url || '', r.models)
    message()?.(tFmt('已获取 {p0} 个模型：在「模型」框下拉选择，规格自动填充', { p0: r.models.length }))
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { fetching.value = false }
}

// 测试模型连通性：优先用表单草稿值（未保存也能测），缺省字段由后端回退已存配置
async function testModel(): Promise<void> {
  testing.value = true
  try {
    const r = await api.testModel({
      provider: draft.provider, base_url: draft.base_url.trim(),
      api_key: draft.api_key.trim(), model: draft.model.trim(),
    })
    message()?.(r.message || it('连接成功'), 'success')
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { testing.value = false }
}

function onModelPick(v: string | null): void {
  draft.model = (v || '').trim()
  const cap = lookupTierCapability(
    draft.provider, draft.base_url.trim() || store.state?.llm?.base_url || '', draft.model,
    fetchedTierCaps, savedTierCaps.value)
  if (!cap.supported || !cap.values.includes(String(draft.reasoning_effort || '').toLowerCase())) {
    draft.reasoning_effort = ''
  }
  if (!draft.model) return
  const m = modelSpecs.value.find(x => x.id.toLowerCase() === draft.model.toLowerCase())
  if (!m) return
  if (m.context_window) draft.max_context_tokens = m.context_window
  if (m.max_output_tokens) draft.max_tokens = m.max_output_tokens
  if (m.context_window || m.max_output_tokens)
    message()?.(it('已按该模型的规格自动填充上下文窗口与最大输出（可手改）'))
}

const providerOptions = computed(() => [
  { label: it('openai（兼容协议）'), value: 'openai' },
  { label: 'anthropic', value: 'anthropic' },
])

const protocolOptions = computed(() => [
  { label: it('native — 原生 function calling（默认）'), value: 'native' },
  { label: it('text — 文本协议兜底（解析器互斥的中转用）'), value: 'text' },
])

// ---- 模型推理档位（仅厂商模型列表回报能力的模型显示） ----
const mainThinkingEnabled = computed(() => !!store.state?.llm?.enable_thinking)
const savedTierCaps = computed(() => store.state?.model_capabilities || {})
const llmTierCap = computed(() => lookupTierCapability(
  draft.provider, draft.base_url.trim() || store.state?.llm?.base_url || '', draft.model,
  fetchedTierCaps, savedTierCaps.value))
const reviewTierCap = computed(() => lookupTierCapability(
  reviewDraft.provider, reviewDraft.base_url.trim() || store.state?.llm?.base_url || '',
  reviewDraft.model.trim(),
  fetchedTierCaps, savedTierCaps.value))
const tierOptions = computed(() => tierSelectOptions(llmTierCap.value))
const reviewTierOptions = computed(() => tierSelectOptions(reviewTierCap.value))
function profileTierCap(prof: any): TierCapability {
  const provider = prof?.llm?.provider || store.state?.llm?.provider || 'openai'
  const model = prof?.llm?.model || store.state?.llm?.model || draft.model || ''
  const baseUrl = (prof?.llm?.base_url || '').trim()
    || draft.base_url.trim() || store.state?.llm?.base_url || ''
  return lookupTierCapability(provider, baseUrl, model, fetchedTierCaps, savedTierCaps.value)
}
function profileTierOptions(prof: any) {
  return tierSelectOptions(profileTierCap(prof), it('继承上级（留空）'))
}
function validTierFor(cap: TierCapability, value: string): string {
  const v = String(value || '').trim().toLowerCase()
  return cap.supported && cap.values.includes(v) ? v : ''
}
</script>

<template>
  <div class="settings" v-if="store.state">
    <div class="settings-search">
      <NAutoComplete v-model:value="settingsSearch" :options="settingsSearchOptions"
                     :clear-after-select="true"
                     :placeholder="it('搜索设置项，例如 API Key、预算、日志、沙箱...')"
                     @select="(v: string) => jumpToSetting(v)">
        <template #prefix><i class="ms">search</i></template>
      </NAutoComplete>
      <span class="hint">{{ it('输入关键词，跳转到对应设置并高亮；也可直接搜索开关名称') }}</span>
    </div>
    <div class="layout">
      <!-- 移动端：分类下拉 + 子项胶囊（窄屏隐藏左侧手风琴，省出纵向空间） -->
      <div class="mobile-menu">
        <NSelect v-model:value="mobileGroup" :options="groupOptions" size="small" />
        <div class="mchips">
          <button v-for="si in mobileGroupItems" :key="si.key" type="button"
                  class="mchip" :class="{ active: settingsSection === si.key }"
                  @click="selectSection(si.key)">{{ it(si.label) }}</button>
        </div>
      </div>
      <!-- 左：功能分区手风琴（单开；key 与 settingsSection 联动支持跨页定位） -->
      <aside class="menu">
        <div v-for="g in SETTING_GROUPS" :key="g.key" class="mgroup">
          <button type="button" class="mgroup-head" :class="{ open: openGroups[g.key] }"
                  @click="toggleGroup(g.key)">
            <i class="ms">{{ g.icon }}</i>
            <span class="mgroup-label">{{ it(g.label) }}</span>
            <i class="ms mchev">{{ openGroups[g.key] ? 'expand_less' : 'expand_more' }}</i>
          </button>
          <div v-show="openGroups[g.key]" class="mchildren">
            <button v-for="si in g.items" :key="si.key" type="button"
                    class="mchild" :class="{ active: settingsSection === si.key }"
                    :title="it(si.desc)" @click="selectSection(si.key)">
              <i class="ms">{{ si.icon }}</i><span>{{ it(si.label) }}</span>
            </button>
          </div>
        </div>
      </aside>
      <!-- 右：当前分区内容（v-if 懒加载，未选中不挂载不轮询开销） -->
      <section class="content">
        <div v-if="settingsSection === 'llm'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">smart_toy</i> {{ it('大模型接入') }}</template>
      <div class="frow">
        <div class="f1"><label>{{ it('协议 provider') }}</label>
          <NSelect v-model:value="draft.provider" :options="providerOptions" /></div>
        <div class="f2"><label>{{ it('模型 model（下拉选择或输入过滤，支持自定义 id）') }}</label>
          <NSelect v-model:value="draft.model" :options="modelOptions" filterable tag
                   :placeholder="it('deepseek-chat 或获取列表后选择')" @update:value="onModelPick" /></div>
        <div class="f0"><label>&nbsp;</label>
          <div class="btnrow">
            <NButton :loading="fetching" @click="fetchModels">{{ it('获取列表') }}</NButton>
            <NButton :loading="testing" :title="it('发送一条极短对话，验证网络/密钥/模型名是否可用')" @click="testModel">{{ it('测试连接') }}</NButton>
          </div></div>
      </div>
      <div class="modelspec" v-if="selectedSpec && (selectedSpec.context_window || selectedSpec.max_output_tokens)">
        {{ it('该模型规格：上下文') }} {{ fmtTokens(selectedSpec.context_window) || it('未知') }} ·
        {{ it('最大输出') }} {{ fmtTokens(selectedSpec.max_output_tokens) || it('未知') }}（{{ it('已自动填充到下方，可手改') }}）
      </div>
      <div class="frow">
        <div class="f2"><label>{{ it('API 地址 base_url') }}</label><NInput v-model:value="draft.base_url" :placeholder="draft.provider === 'anthropic' ? 'https://api.anthropic.com（自动补 /v1）' : 'https://api.deepseek.com/v1'" /></div>
        <div class="f14"><label>API Key</label>
          <NInput v-model:value="draft.api_key" type="password"
                  :show-password-on="draft.api_key ? 'click' : undefined"
                  :placeholder="apiKeyConfigured
                    ? tFmt('已配置：{p0}（留空保持不变）', { p0: apiKeyMasked }) : 'sk-...'"
                  @update:value="apiKeyTouched = true" /></div>
      </div>
      <div class="hint" v-if="secretStore">
        {{ tFmt('凭据存储：{p0}', { p0: secretStoreLabel }) }}
        <span v-if="secretStore.backend === 'file'"> · {{ it('0600 文件降级仅避免 Key 写入 config.yaml/备份，不防同一 OS 用户读取；Docker/Linux headless 可用 ORCSY_SECRET_BACKEND=env 注入。') }}</span>
      </div>
      <div class="hint" v-if="draft.provider === 'anthropic'">
        {{ it('Anthropic 协议：直接填官方/兼容服务公布的根地址即可，程序自动补 /v1（已含 /v1 则不重复）；多数兼容服务不提供 /models 列表端点，拉取 404 时直接手填模型名即可。') }}
      </div>
      <div class="frow">
        <div class="f1"><label>{{ it('采样温度 temperature') }}</label><NInputNumber v-model:value="draft.temperature" :step="0.1" :min="0" :max="2" /></div>
        <div class="f1"><label>{{ it('最大输出 max_tokens（拉取过模型列表时，上限跟随模型上报值）') }}</label><NInputNumber v-model:value="draft.max_tokens" :step="256" :min="256" :max="selectedSpec?.max_output_tokens || 200000" /></div>
      </div>
      <div class="frow">
        <div class="f1"><label>{{ it('上下文窗口 max_context_tokens（上限同样跟随模型上报值）') }}</label><NInputNumber v-model:value="draft.max_context_tokens" :step="1024" :min="4096" :max="selectedSpec?.context_window || 2000000" /></div>
        <div class="f1"><label>{{ it('请求超时（秒，-1 = 不超时，挂起时可用看板「强制停止」打断）') }}</label><NInputNumber v-model:value="draft.timeout_seconds" :min="-1" :max="3600" /></div>
      </div>
      <div class="frow">
        <div class="f1"><label>{{ it('厂商故障重试次数（429/5xx/超时/网络错误，不含首次）') }}</label><NInputNumber v-model:value="draft.retry_count" :min="0" :max="19" /></div>
        <div class="f1"><label>{{ it('重试冷却时间（秒，0 = 内置指数退避；每次重试前至少等待）') }}</label><NInputNumber v-model:value="draft.retry_cooldown_seconds" :min="0" :max="3600" /></div>
      </div>
      <p class="hint" style="margin: -4px 0 10px">{{ it('厂商故障时任务保持在执行中等待重试，不会立刻标受阻；达到次数上限才按原逻辑阻断。') }}</p>
      <p class="hint" style="margin: -4px 0 10px">{{ it('请求超时设为 -1 表示不自动超时：厂商/中转卡死会一直等待，请在任务卡片点「强制停止」；建议设为 600~1800 秒并配合上面的重试。') }}</p>
      <label class="checkline" style="margin-bottom: 10px">
        <NSwitch v-model:value="draft.enable_thinking" />
        {{ it('请求侧开启模型思考') }}
        <span class="hint">{{ it('默认关闭：DeepSeek-R1 等推理模型会自动返回思考内容，无需开启。anthropic 需此项才会返回 thinking 块（默认预留一半 max_tokens，可在下方选择档位调整）；OpenAI 兼容服务按 Qwen（enable_thinking）/ GLM（thinking）约定传参，不支持的服务请勿开启。') }}</span>
      </label>
      <div class="frow" v-if="llmTierCap.supported" style="margin-bottom: 10px">
        <div class="f1">
          <label>{{ it('模型推理档位 reasoning_effort（仅支持的厂商模型显示）') }}</label>
          <NSelect v-model:value="draft.reasoning_effort" :options="tierOptions"
                   :disabled="llmTierCap.needsThinking && !draft.enable_thinking" />
          <div class="hint">{{ tierHintText(llmTierCap) }}</div>
        </div>
      </div>
      <div class="frow" style="margin-bottom: 10px">
        <div class="f1">
          <label>{{ it('工具调用协议（OpenAI 兼容协议）') }}</label>
          <NSelect v-model:value="draft.tool_protocol" :options="protocolOptions" />
          <div class="hint">{{ it('native = 原生 function calling（默认，官方/主流服务用这个）。text = 文本协议兜底：请求不带 tools，工具清单注入 system，模型在正文输出 <<TOOL_CALLS>> 标记块由程序解析执行——用于服务端工具解析器与推理输出互斥的中转（think 混入正文导致解析 400）。') }}</div>
        </div>
      </div>
      <div class="f1" style="margin-bottom: 10px">
        <label>{{ it('扩展请求体 extra_body（JSON 对象，可选；逐键合并进 chat/completions 请求，同名键覆盖内置字段）') }}</label>
        <NInput v-model:value="draft.extra_body_json" type="textarea" :autosize="{ minRows: 2, maxRows: 8 }"
                placeholder='{"tool_choice": "required", "enable_thinking": false}' />
        <div class="hint">{{ it('中转/自建服务兼容开关。例：部分 vLLM 系中转 auto 工具选择下不返回结构化 tool_calls（或 <think> 混入正文导致解析 400），需 {"tool_choice": "required", "enable_thinking": false}。留空 = 不透传。') }}</div>
      </div>
      <div class="sfoot">
        <NButton type="primary" @click="saveLlm">{{ it('保存模型配置') }}</NButton>
      </div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'profiles'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">group</i> {{ it('多模型项目小组 (Team Profiles)') }}</template>
            <div class="team-banner" style="background: rgba(91, 140, 255, 0.08); border: 1px solid rgba(91, 140, 255, 0.25); border-radius: 8px; padding: 10px 14px; margin-bottom: 14px; font-size: 12.5px; line-height: 1.6; color: var(--text);">
              <div style="font-weight: 600; color: #5b8cff; margin-bottom: 4px;"><i class="ms sm">lightbulb</i> {{ it('多模型 Agent 项目小组模式 (Team) 配置说明') }}</div>
              <div>
                {{ it('系统采用') }}<b>{{ it('「全局角色预设池 + 项目小队自由进驻」') }}</b>{{ it('的双层架构：') }}
                <ul style="margin: 4px 0 0 16px; padding: 0;">
                  <li><b>{{ it('全局层（此处）') }}</b>{{ it('：统一配置') }} <b>{{ it('项目经理 (PM)') }}</b>、<b>{{ it('系统架构师') }}</b>、<b>{{ it('后端工程师') }}</b>、<b>{{ it('前端工程师') }}</b>、<b>{{ it('测试工程师 (QA)') }}</b> {{ it('各自绑定的专属大模型（如 DeepSeek-R1、Claude 3.7、GPT-4o）与独立 API 密钥，一次配置后全系统共享；') }}</li>
                  <li><b>{{ it('项目层进驻') }}</b>{{ it('：每个项目可独立决定是否启用小组模式。在「项目」页或「看板」卡片点击') }}<b>{{ it('「设置」→「多模型 Agent 项目小组模式 (Team)」') }}</b>{{ it('即可一键勾选启用小队进驻并自由调整成员名单。') }}</li>
                </ul>
              </div>
            </div>
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px; gap:8px; flex-wrap:wrap;">
              <span class="hint">{{ it('配置不同专业职能角色的专属大模型与能力边界，进驻任意项目时可自由选用或局部微调。') }}</span>
              <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin-left:auto;">
                <NButton size="small" secondary @click="fillBuiltinProfiles">{{ it('补齐全部内置角色预设') }}</NButton>
                <NButton size="small" type="primary" secondary @click="addProfile">{{ it('+ 新建角色预设') }}</NButton>
              </div>
            </div>

            <div class="profiles-container">
              <div v-for="(prof, pid) in profilesDraft" :key="pid" class="group-card profile-card" :class="{ 'active-card': editingProfileId === pid }">
                <div class="group-header" style="cursor: pointer" @click="editingProfileId = editingProfileId === pid ? null : pid">
                  <div class="group-title-wrap" style="display:flex; align-items:center; gap:6px;">
                    <span class="group-icon"><i class="ms">{{ getRoleIcon(prof.role) }}</i></span>
                    <span class="group-title">{{ prof.name }}</span>
                    <NTag size="tiny" round type="info">{{ prof.role.toUpperCase() }}</NTag>
                    <NTag size="tiny" round :bordered="false" style="font-family:Consolas, monospace; font-size:10.5px; background:rgba(128,128,160,0.12); color:var(--dim);">ID: {{ pid }}</NTag>
                    <span class="hint" v-if="prof.llm?.model" style="display:inline-flex; align-items:center;">· {{ it('模型') }}: {{ prof.llm.model }}</span>
                    <span class="hint" v-else style="display:inline-flex; align-items:center;">{{ it('· 继承全局模型') }}</span>
                  </div>
                  <div class="group-ops" @click.stop>
                    <NButton size="tiny" secondary :loading="profileFetchingId === pid" @click="fetchProfileModelList(pid)">{{ it('获取模型列表') }}</NButton>
                    <NButton size="tiny" secondary :loading="profileTestingId === pid" @click="testProfileModel(pid)">{{ it('测试连接') }}</NButton>
                    <NButton size="tiny" quaternary type="error" @click="removeProfile(pid)">{{ it('删除') }}</NButton>
                    <span style="font-size: 12px; color: var(--dim)"><i class="ms sm">{{ editingProfileId === pid ? 'expand_less' : 'edit' }}</i> {{ editingProfileId === pid ? it('收起') : it('编辑') }}</span>
                  </div>
                </div>

                <div v-if="editingProfileId === pid" style="padding: 12px; border-top: 1px solid var(--line); background: var(--card);">
                  <div class="frow">
                    <div class="f1">
                      <label>{{ it('预设名称') }}</label>
                      <NInput v-model:value="prof.name" :placeholder="it('如 资深后端开发')" />
                    </div>
                    <div class="f1">
                      <label>{{ it('职能角色') }}</label>
                      <NSelect v-model:value="prof.role" :options="roleSelectOptions" />
                    </div>
                    <div class="f14">
                      <label>{{ it('职责简介（将展示在团队名册）') }}</label>
                      <NInput v-model:value="prof.description" :placeholder="it('负责接口与业务逻辑实现')" />
                    </div>
                  </div>

                  <div class="frow" style="margin-top: 8px">
                    <div class="f1">
                      <label>{{ it('协议 provider（留空继承全局）') }}</label>
                      <NSelect v-model:value="prof.llm.provider" :options="[
                        { label: it('继承全局'), value: '' },
                        { label: it('openai（兼容协议）'), value: 'openai' },
                        { label: 'anthropic', value: 'anthropic' },
                      ]" />
                    </div>
                    <div class="f1">
                      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:4px;">
                        <label style="margin:0">{{ it('模型名 model（留空继承全局）') }}</label>
                        <NButton size="tiny" quaternary type="primary" :loading="profileFetchingId === pid" @click="fetchProfileModelList(pid)" style="font-size:11px; padding:0 4px">{{ it('获取模型列表') }}</NButton>
                      </div>
                      <NSelect
                        v-model:value="prof.llm.model"
                        :options="profileModelOptions"
                        filterable
                        tag
                        clearable
                        :placeholder="it('留空继承全局（当前 ') + (draft.model || store.state?.llm?.model || '-') + it('）')"
                        @update:value="(v: string | null) => { prof.llm.model = v || '' }"
                      />
                    </div>
                    <div class="f14">
                      <label>{{ it('接口 base_url（留空继承全局）') }}</label>
                      <NInput v-model:value="prof.llm.base_url" placeholder="https://api.deepseek.com/v1" />
                    </div>
                  </div>

                  <div class="frow" v-if="profileTierCap(prof).supported" style="margin-top: 8px">
                    <div class="f1">
                      <label>{{ it('模型推理档位（留空继承上级）') }}</label>
                      <NSelect v-model:value="prof.llm.reasoning_effort" :options="profileTierOptions(prof)"
                               :disabled="profileTierCap(prof).needsThinking && !mainThinkingEnabled" />
                      <div class="hint">{{ tierHintText(profileTierCap(prof)) }}</div>
                    </div>
                  </div>

                  <div class="frow" style="margin-top: 8px">
                    <div class="f2">
                      <label>{{ it('API Key（留空继承全局或保持已配置密钥）') }}</label>
                      <NInput v-model:value="prof.llm.api_key" type="password"
                              :show-password-on="prof.llm.api_key ? 'click' : undefined"
                              :placeholder="prof.llm.api_key_configured ? tFmt('已配置（{p0}），留空保持', { p0: prof.llm.api_key_masked }) : 'sk-...'"
                              @update:value="profilesTouchedKeys[pid] = true" />
                    </div>
                    <div class="f1">
                      <label>{{ it('单任务轮数上限（留空用默认）') }}</label>
                      <NInputNumber v-model:value="prof.max_turns" :min="-1" :max="200" :placeholder="it('默认')" />
                    </div>
                  </div>

                  <div v-if="prof.role === 'qa'" style="margin-top: 6px;">
                    <label class="checkline">
                      <NSwitch size="small" v-model:value="prof.allow_test_scripts" />
                      <span>{{ it('允许测试工程师编写/补充自动化测试脚本（开启后允许 QA 新增测试目录脚本并纳入提交）') }}</span>
                    </label>
                  </div>

                  <div style="margin-top: 8px;">
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px;">
                      <label style="font-size: 12px; color: var(--dim); margin: 0;">{{ it('角色专属补充提示词（注入该角色系统提示词）') }}</label>
                      <NButton size="tiny" quaternary type="primary" @click="loadRolePromptTemplate(prof)" style="font-size: 11.5px; padding: 0 4px;"><i class="ms sm">description</i> {{ it('载入内置角色模版（类似 AGENT.md）') }}</NButton>
                    </div>
                    <NInput v-model:value="prof.extra_prompt" type="textarea" :rows="4" :autosize="{ minRows: 3, maxRows: 14 }"
                            :placeholder="it('如：工作流与协作规范、测试要求、编码风格与交付验收标准...')" />
                  </div>
                </div>
              </div>
            </div>

            <div class="sfoot" style="margin-top: 14px;">
              <NButton type="primary" :loading="profilesSaving" @click="saveProfiles">{{ it('保存角色预设池') }}</NButton>
            </div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'sched'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">schedule</i> {{ it('调度与看板') }}</template>
      <div class="frow">
        <div class="f1"><label>{{ it('扫描间隔（秒，30~86400）') }}</label><NInputNumber v-model:value="draft.interval" :min="30" :max="86400" /></div>
        <div class="f1"><label>{{ it('并行 Agent 数（1~16）') }}</label><NInputNumber v-model:value="draft.parallel" :min="1" :max="16" /></div>
        <div class="f1"><label>{{ it('看板端口（下次启动生效）') }}</label><NInputNumber v-model:value="draft.port" :min="1" :max="65535" /></div>
      </div>
      <div class="frow">
        <div class="f1"><label>{{ it('日志保留（天，0 为关闭自动归档清理，保存后立即执行）') }}</label>
          <NInputNumber v-model:value="draft.retention" :min="0" :max="365" /></div>
        <div class="f1"><label>{{ it('日志总占用上限（MB，超出从最旧删起，0 为不限制）') }}</label>
          <NInputNumber v-model:value="draft.max_total_mb" :min="0" :max="100000" /></div>
      </div>
      <div class="frow">
        <div class="f1"><label>{{ it('日志级别（立即生效；文件日志恒记 DEBUG）') }}</label>
          <NSelect v-model:value="draft.log_level" size="small"
                   :options="['DEBUG', 'INFO', 'WARNING', 'ERROR'].map(v => ({ label: v, value: v }))" /></div>
        <div class="f1"><label>{{ it('日志文件路径（保存后立即生效，留空 = logs/orcsy.log）') }}</label>
          <NInput v-model:value="draft.log_file" size="small" placeholder="logs/orcsy.log" /></div>
      </div>
      <div class="sfoot"><NButton type="primary" @click="saveSched">{{ it('保存调度配置') }}</NButton></div>
          </NCard>
          <!-- 任务级人类审批门：任务执行前挂起等人同意。默认关闭，行为与从前完全一致 -->
          <NCard size="small" class="scard" style="margin-top:14px">
            <template #header><i class="ms">rule</i> {{ it('任务审批门') }}</template>
      <label class="checkline">
        <NSwitch v-model:value="approvalDraft.enabled" />
        {{ it('未标注的任务执行前也需要人工审批') }}
        <span class="hint">{{ it('任务文件里标注了 requires_human_approval 的以任务为准：true 必等、false 不等；只有未标注的任务才跟随这个开关。') }}</span>
      </label>
      <div class="frow">
        <div class="f1"><label>{{ it('审批超时（分钟，0 为一直等待）') }}</label>
          <NInputNumber v-model:value="approvalDraft.timeout_minutes" :min="0" :max="10080" /></div>
        <div class="f1"><label>{{ it('超时后') }}</label>
          <NSelect v-model:value="approvalDraft.timeout_action" :options="timeoutActionOptions" /></div>
      </div>
      <div class="hint">
        {{ it('等待审批的任务不建 worktree、不消耗 token；同意后放行一次执行，拒绝转受阻。重新入队（返工/受阻重开）会再次触发审批。与合入前风险审批相互独立。') }}
      </div>
      <div class="sfoot"><NButton type="primary" :loading="approvalSaving" @click="saveTaskApproval">{{ it('保存审批门设置') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'notify'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">notifications</i> {{ it('提醒设置') }}</template>
      <div class="frow">
        <div class="f1"><label class="checkline">
          <NSwitch v-model:value="notifyDraft.sound" />
          {{ it('提示音') }}
          <span class="hint">{{ it('完成/受阻时播程序内置提示音（完成「叮咚」，受阻警示音；随程序分发，不跟随系统声音方案），音频缺失时回退 Windows 系统音。') }}</span>
        </label></div>
        <div class="f1"><label class="checkline">
          <NSwitch v-model:value="notifyDraft.system" />
          {{ it('系统通知') }}
          <span class="hint">{{ it('完成/受阻时弹托盘气泡，看板没开也能收到；--no-tray 启动时无渠道。') }}</span>
        </label></div>
      </div>
      <div class="sfoot"><NButton type="primary" :loading="notifySaving" @click="saveNotify">{{ it('保存提醒设置') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'alerts'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">campaign</i> {{ it('告警通知') }}</template>
            <template #header-extra>
              <NButton size="small" type="primary" :loading="alertsSaving" @click="saveAlerts">{{ it('保存') }}</NButton>
            </template>
            <p class="hint">{{ it('任务完成/受阻、审查退回、待审批、项目熔断与预算暂停时，通过邮件或 Webhook 推送给人。默认关闭；告警失败不影响任务执行。') }}</p>
            <div class="frow">
              <div class="f1"><label class="checkline">
                <NSwitch v-model:value="alertsEnabled" />
                {{ it('启用外部告警') }}
                <span class="hint">{{ it('总开关；关闭后所有规则与通道都不发送。') }}</span>
              </label></div>
              <div class="f2">
                <div class="flabel">{{ it('状态扫描间隔（秒）') }}</div>
                <NInputNumber v-model:value="alertScanSeconds" :min="10" :max="300" size="small" />
              </div>
              <div class="f2">
                <div class="flabel">{{ it('每分钟最多发送') }}</div>
                <NInputNumber v-model:value="alertMaxPerMinute" :min="1" :max="600" size="small" />
              </div>
            </div>

            <div class="fsep" />
            <div class="frow">
              <div class="f1"><strong>{{ it('邮件告警') }}</strong></div>
              <div class="f0"><NSwitch v-model:value="alertEmail.enabled" /></div>
            </div>
            <div class="frow">
              <div class="f1"><div class="flabel">{{ it('SMTP 服务器') }}</div>
                <NInput v-model:value="alertEmail.smtp_host" size="small" placeholder="smtp.example.com" /></div>
              <div class="f2"><div class="flabel">{{ it('端口') }}</div>
                <NInputNumber v-model:value="alertEmail.smtp_port" :min="1" :max="65535" size="small" /></div>
              <div class="f2"><div class="flabel">{{ it('加密方式') }}</div>
                <NSelect v-model:value="alertEmail.security" :options="ALERT_SECURITY_OPTIONS" size="small" /></div>
              <div class="f2"><div class="flabel">{{ it('超时（秒）') }}</div>
                <NInputNumber v-model:value="alertEmail.timeout_seconds" :min="1" :max="120" size="small" /></div>
            </div>
            <div class="frow">
              <div class="f1"><div class="flabel">{{ it('用户名') }}</div>
                <NInput v-model:value="alertEmail.username" size="small" /></div>
              <div class="f1"><div class="flabel">{{ it('密码 / 授权码') }}</div>
                <NInput v-model:value="alertEmail.password" type="password" show-password-on="click" size="small"
                        :placeholder="alertEmail.password_configured ? it('已配置（留空保持）') : it('未配置')" /></div>
              <div class="f1"><div class="flabel">{{ it('发件人') }}</div>
                <NInput v-model:value="alertEmail.from" size="small" :placeholder="it('邮箱或 名称 <邮箱>；留空 = 用户名')" /></div>
            </div>
            <div class="frow">
              <div class="f1"><div class="flabel">{{ it('收件人（逗号分隔）') }}</div>
                <NInput v-model:value="alertEmail.to" size="small" placeholder="ops@example.com" /></div>
              <div class="f2"><div class="flabel">{{ it('主题前缀') }}</div>
                <NInput v-model:value="alertEmail.subject_prefix" size="small" /></div>
              <div class="f2"><label class="checkline">
                <NSwitch v-model:value="alertEmail.verify_tls" /> {{ it('校验 TLS 证书') }}</label></div>
              <div class="f0"><NButton size="small" :loading="!!alertTesting.email" :title="it('先保存当前配置，再发送测试')" @click="testAlertChannel('email')">{{ it('发送测试') }}</NButton></div>
            </div>
            <div v-if="alertTestMsg.email" class="hint">{{ alertTestMsg.email }}</div>

            <div class="fsep" />
            <div class="frow">
              <div class="f1"><strong>{{ it('Webhook 告警') }}</strong></div>
              <div class="f0"><NSwitch v-model:value="alertWebhook.enabled" /></div>
            </div>
            <div class="frow">
              <div class="f1"><div class="flabel">{{ it('Webhook 地址') }}</div>
                <NInput v-model:value="alertWebhook.url" size="small"
                        :placeholder="alertWebhook.url_configured ? (alertWebhook.url_masked || it('已配置（留空保持）')) : 'https://hooks.example.com/orcsy'" /></div>
              <div class="f1"><div class="flabel">{{ it('签名密钥（可选）') }}</div>
                <NInput v-model:value="alertWebhook.secret" type="password" show-password-on="click" size="small"
                        :placeholder="alertWebhook.secret_configured ? it('已配置（留空保持）') : it('未配置')" /></div>
              <div class="f2"><div class="flabel">{{ it('超时（秒）') }}</div>
                <NInputNumber v-model:value="alertWebhook.timeout_seconds" :min="1" :max="120" size="small" /></div>
              <div class="f2"><label class="checkline">
                <NSwitch v-model:value="alertWebhook.verify_tls" /> {{ it('校验 TLS 证书') }}</label></div>
              <div class="f0"><NButton size="small" :loading="!!alertTesting.webhook" :title="it('先保存当前配置，再发送测试')" @click="testAlertChannel('webhook')">{{ it('发送测试') }}</NButton></div>
            </div>
            <div v-if="alertTestMsg.webhook" class="hint">{{ alertTestMsg.webhook }}</div>

            <div class="fsep" />
            <div class="flabel"><strong>{{ it('告警规则') }}</strong>
              <span class="hint">{{ it('逐事件设置开关、推送通道与防重复节奏；默认全部启用、冷却 300 秒、不重复提醒。') }}</span>
            </div>
            <div class="alert-legend">
              <span><b>{{ it('冷却') }}</b>：{{ it('同一任务/项目在此时长内重复触发只发一次，防止刷屏（0 = 不限）。') }}</span>
              <span><b>{{ it('重复间隔 / 次数') }}</b>：{{ it('仅对持续未处理的状态（待审批 / 项目熔断 / 预算暂停）生效：每隔 N 秒再提醒，最多 M 次（0 = 不重复）。') }}</span>
            </div>
            <div class="alert-rules">
              <div class="arow arhead">
                <span>{{ it('告警事件') }}</span>
                <span>{{ it('启用') }}</span>
                <span>{{ it('通道') }}</span>
                <span :title="it('同一任务/项目在此时长内重复触发只发一次；0 = 不限')">{{ it('冷却（秒）') }}</span>
                <span :title="it('仅持续状态事件生效：未处理时每隔多久再提醒')">{{ it('重复间隔（秒）') }}</span>
                <span :title="it('重复提醒上限（不含首次）；0 = 不重复')">{{ it('重复次数') }}</span>
              </div>
              <div v-for="meta in ALERT_RULE_META" :key="meta.key" class="arow">
                <span class="aname">
                  <span>{{ it(meta.label) }}</span>
                  <span class="adesc">{{ it(meta.desc) }}</span>
                </span>
                <span class="arnum">
                  <span class="arflabel">{{ it('启用') }}</span>
                  <NSwitch size="small" v-model:value="alertRules[meta.key].enabled" />
                </span>
                <span class="arnum">
                  <span class="arflabel">{{ it('通道') }}</span>
                  <NSelect multiple size="small" v-model:value="alertRules[meta.key].channels"
                           :options="ALERT_CHANNEL_OPTIONS" />
                </span>
                <span v-if="meta.repeatable" class="arnum" :title="it('持续状态事件按扫描去重，不使用冷却')">
                  <span class="arflabel">{{ it('冷却（秒）') }}</span>
                  <span class="aroff">—</span>
                </span>
                <span v-else class="arnum">
                  <span class="arflabel">{{ it('冷却（秒）') }}</span>
                  <NInputNumber size="small" v-model:value="alertRules[meta.key].cooldown_seconds" :min="0" :max="86400" />
                </span>
                <template v-if="meta.repeatable">
                  <span class="arnum">
                    <span class="arflabel">{{ it('重复间隔（秒）') }}</span>
                    <NInputNumber size="small" v-model:value="alertRules[meta.key].repeat_interval_seconds" :min="0" :max="86400" />
                  </span>
                  <span class="arnum">
                    <span class="arflabel">{{ it('重复次数') }}</span>
                    <NInputNumber size="small" v-model:value="alertRules[meta.key].max_repeats" :min="0" :max="100" />
                  </span>
                </template>
                <template v-else>
                  <span class="arnum" :title="it('仅持续未处理的状态事件支持重复提醒')">
                    <span class="arflabel">{{ it('重复间隔（秒）') }}</span>
                    <span class="aroff">—</span>
                  </span>
                  <span class="arnum" :title="it('仅持续未处理的状态事件支持重复提醒')">
                    <span class="arflabel">{{ it('重复次数') }}</span>
                    <span class="aroff">—</span>
                  </span>
                </template>
              </div>
            </div>
            <div class="sfoot"><NButton type="primary" :loading="alertsSaving" @click="saveAlerts">{{ it('保存告警设置') }}</NButton></div>

            <div class="fsep" />
            <div class="flabel"><strong>{{ it('最近发送') }}</strong>
              <span class="hint">{{ it('仅显示本次进程内最近 10 条实际投递结果，用于确认通道是否正常。') }}</span>
            </div>
            <div v-if="!(store.state?.alerts_status?.recent?.length)" class="hint">{{ it('暂无发送记录') }}</div>
            <div v-else class="alert-log">
              <div v-for="(d, i) in store.state?.alerts_status?.recent || []" :key="i" class="alog">
                <span class="atime">{{ d.at }}</span>
                <span>{{ d.channel }}</span>
                <span>{{ d.kind }}</span>
                <span :class="d.ok ? 'aok' : 'abad'">{{ d.ok ? it('成功') : it('失败') }}</span>
                <span class="hint">{{ d.project }}/{{ d.task_id }}<template v-if="d.error"> · {{ d.error }}</template></span>
              </div>
            </div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'masking'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">security</i> {{ it('数据脱敏') }}</template>
      <label class="checkline">
        <NSwitch v-model:value="maskingDraft.enabled" />
        {{ it('启用脱敏') }}
        <span class="hint">{{ it('发送模型厂商前在本地掩除密码/密钥等敏感信息（高置信规则：sk-/ghp_/glpat-/AKIA/AIza/xox-/JWT/PEM 私钥块/Bearer/URL token 参数/连接串密码段）。处理只在内存中进行，不写磁盘、不进日志；模型写回的占位符在落盘前自动还原原文，任务结束即清除映射。') }}</span>
      </label>
      <label class="checkline">
        <NSwitch v-model:value="maskingDraft.enhanced_rules" />
        {{ it('键值对增强规则') }}
        <span class="hint">{{ it('掩除 api_key=xxx、"password": "xxx" 等键值对的值（键保留）。覆盖面广但误伤面也大——文档示例、测试夹具里的假密钥同样会被替换，模型将读到占位符而非原文，默认关闭，确认工作区无此类内容再开启。') }}</span>
      </label>
      <div class="frow">
        <div class="f1">
          <label>{{ it('自定义脱敏正则（每行一条，整段匹配替换；≤20 条、每条 ≤500 字符）') }}</label>
          <NInput v-model:value="maskingDraft.patternsText" type="textarea"
                  :autosize="{ minRows: 3, maxRows: 8 }"
                  :placeholder="it('例：PROJECT_SECRET_[A-Za-z0-9]{16,}')" />
        </div>
      </div>
      <div class="sfoot"><NButton type="primary" :loading="maskingSaving" @click="saveMasking">{{ it('保存脱敏设置') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'runlog'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">receipt_long</i> {{ it('运行台账（RunLog）') }}</template>
            <div v-if="runlogBusy || mig?.state === 'failed'" class="migbox">
              <NProgress type="line" :percentage="migPercent" :processing="runlogBusy"
                         :status="mig?.state === 'failed' ? 'error' : 'default'" />
              <div class="hint" style="margin-top:6px">
                <template v-if="runlogBusy">
                  {{ it('正在迁移') }} {{ mig?.done_runs || 0 }}/{{ mig?.total_runs || 0 }} {{ it('个 run') }} ·
                  {{ fmtMB(mig?.done_bytes) }}/{{ fmtMB(mig?.total_bytes) }}
                  <template v-if="mig?.current"> · {{ it('当前') }} {{ mig.current }}</template>
                </template>
                <template v-else>
                  {{ it('迁移失败：') }}{{ mig?.error || it('未知错误') }}
                  <NButton size="tiny" type="warning" style="margin-left:8px"
                           @click="retryRunlogMigration">{{ it('重试迁移') }}</NButton>
                </template>
              </div>
            </div>
            <label class="checkline">
              <NSwitch v-model:value="draft.runlog_enabled" :disabled="runlogBusy" />
              {{ it('启用运行台账') }}
              <span class="hint">{{ it('每个任务一轮执行生成一个 run 目录：事件流 + diff + 测试输出 + 审查结论 + 用量。用于看板「任务详情 → 运行记录」回放；关闭后不再记录，不影响任务执行。') }}</span>
            </label>
            <div class="frow">
              <div class="f1"><label>{{ it('保留天数（0 为不按时间清理）') }}</label>
                <NInputNumber v-model:value="draft.runlog_retention" :min="0" :max="3650"
                              :disabled="runlogBusy" /></div>
              <div class="f1"><label>{{ it('总占用上限（MB，超出从最旧 run 删起，0 为不限制）') }}</label>
                <NInputNumber v-model:value="draft.runlog_max_mb" :min="0" :max="100000"
                              :disabled="runlogBusy" /></div>
            </div>
            <div class="frow">
              <div class="f1"><label>{{ it('台账目录（留空 = 配置文件同级 runs/；改目录会自动迁移历史记录）') }}</label>
                <div class="pathline">
                  <NInput v-model:value="draft.runlog_dir" :disabled="runlogBusy"
                          :placeholder="it('留空使用默认目录；也可输入绝对路径')" />
                  <NButton :disabled="runlogBusy" @click="pickRunlogDir">{{ it('浏览…') }}</NButton>
                </div>
              </div>
            </div>
            <div class="hint">
              {{ it('默认不写入受管仓库；自定义目录建议放本机独立磁盘。切换目录后后台异步迁移，') }}
              {{ it('迁移期间台账设置与回放按钮会锁定并显示进度。') }}
            </div>
            <div class="sfoot"><NButton type="primary" :loading="runlogSaving"
                                        :disabled="runlogBusy" @click="saveRunlog">{{ it('保存运行台账设置') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'budget'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">savings</i> {{ it('预算与成本') }}</template>
            <label class="checkline">
              <NSwitch v-model:value="draft.budget_enabled" />
              {{ it('启用预算硬闸') }}
              <span class="hint">{{ it('超限立即停止本次执行（任务标记为受阻，原因 budget_exceeded），保留 worktree 成果；项目当日用尽后暂停领取新任务。默认关闭。') }}</span>
            </label>
            <div class="frow">
              <div class="f1"><label>{{ it('单任务 token 上限（prompt + completion，0 = 不限制）') }}</label>
                <NInputNumber v-model:value="draft.budget_task_tokens" :min="0" :max="1000000000" /></div>
              <div class="f1"><label>{{ it('项目当日 token 上限（本地自然日，0 = 不限制）') }}</label>
                <NInputNumber v-model:value="draft.budget_day_tokens" :min="0" :max="10000000000" /></div>
              <div class="f1"><label>{{ it('单任务成本上限（元，0 = 不限制）') }}</label>
                <NInputNumber v-model:value="draft.budget_task_cost" :min="0" :max="1000000000" /></div>
            </div>
            <div class="price-rate">
              <label>{{ it('美元 → 人民币汇率') }}</label>
              <NSelect v-model:value="draft.budget_rate_source" :options="budgetRateSourceOptions" class="rate-src" />
              <NInputNumber v-model:value="draft.budget_usd_rate" :min="0.01" :max="100000" :step="0.05" />
              <NButton v-if="draft.budget_rate_source === 'auto'" size="small" secondary
                      :loading="budgetRateRefreshing" @click="refreshExchangeRate">{{ it('立即更新') }}</NButton>
            </div>
            <div class="hint">
              {{ it('自动获取成功时会同步为此汇率；获取失败时作为回退值使用（可手动调整）') }}
              <template v-if="budgetRateLive"> · {{ it('当前生效汇率') }} {{ budgetRateLive.rate.toFixed(4) }}
                <template v-if="budgetRateSourceLabel">（{{ budgetRateSourceLabel }}<template v-if="budgetRateLive.fetched_at">，{{ it('更新于') }} {{ fmtRateTime(budgetRateLive.fetched_at) }}</template>）</template>
                <template v-if="budgetRateLive.stale && budgetRateLive.source !== 'fallback'"> · {{ it('可能已过期，正在使用上次的值') }}</template>
              </template>
            </div>
            <label style="margin-top:10px">{{ it('模型单价表（按所选币种填写每百万 tokens 单价；配置后成本上限才生效）') }}</label>
            <div class="price-table">
              <div class="price-head">
                <span>{{ it('模型 / 币种') }}</span>
                <span>{{ it('输入单价 / 百万 tokens') }}</span>
                <span>{{ it('输出单价 / 百万 tokens') }}</span>
                <span>{{ it('缓存单价 / 百万 tokens') }}</span>
                <span />
              </div>
              <div v-for="(row, i) in draft.budget_prices" :key="i" class="price-row">
                <div class="price-model">
                  <NSelect v-model:value="row.model" size="small" filterable clearable
                           :options="budgetPriceModelOptions"
                           :placeholder="it('选择模型')" />
                  <NSelect v-model:value="row.currency" size="small" class="price-cur"
                           :options="budgetCurrencyOptions" />
                </div>
                <NInputNumber v-model:value="row.prompt" size="small" :min="0" :max="1000000"
                              :placeholder="it('输入')" />
                <NInputNumber v-model:value="row.completion" size="small" :min="0" :max="1000000"
                              :placeholder="it('输出')" />
                <NInputNumber v-model:value="row.cache" size="small" :min="0" :max="1000000"
                              :placeholder="it('缓存')" />
                <NButton size="tiny" quaternary type="error"
                         @click="draft.budget_prices.splice(i, 1)">
                  <i class="ms sm">delete</i>
                </NButton>
              </div>
              <div v-if="!draft.budget_prices.length" class="hint">
                {{ it('尚未配置单价：未配单价的模型只按 token 限额，不计算成本') }}
              </div>
              <NButton size="tiny" secondary
                       @click="draft.budget_prices.push({ model: '', prompt: 0, completion: 0, cache: 0, currency: 'cny' })">
                <i class="ms sm">add</i> {{ it('添加模型单价') }}
              </NButton>
            </div>
            <div class="hint">
              {{ it('成本只对配置了单价的模型计算（每百万 tokens 的输入、输出、缓存单价，按各行所选币种填写）。美元单价按汇率折算成人民币后计入成本上限。') }}
              {{ it('预算超限不是失败：任务停在受阻，调高预算后重新入队即可续跑。') }}
            </div>
            <label style="margin-top:6px">{{ it('各项目今日用量') }}</label>
            <div class="budget-today">
              <div v-for="(v, k) in (store.state.budget_today || {})" :key="k" class="budget-row">
                <span class="budget-name">{{ k }}</span>
                <span>{{ fmtTokens(v.total_tokens || 0) }} tokens</span>
                <span>¥{{ (v.cost_cny || 0).toFixed(4) }}<template v-if="v.cost_usd"> · ${{ v.cost_usd.toFixed(4) }}</template></span>
              </div>
              <div v-if="!Object.keys(store.state.budget_today || {}).length" class="hint">{{ it('今日暂无用量记录') }}</div>
            </div>
            <div class="sfoot"><NButton type="primary" :loading="budgetSaving" @click="saveBudget">{{ it('保存预算设置') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'git'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">commit</i> {{ it('Git 自动化') }}</template>
            <label class="checkline">
              <NSwitch v-model:value="draft.git_commit_and_merge" />
              {{ it('任务完成后自动提交并合并回主分支') }}
              <span class="hint">{{ it('默认关闭：改动直接保留在工作区供人工检查（项目卡片「待人工提交」）。开启后 Agent 完成任务即自动 commit + merge；项目级设置可覆盖此全局默认。') }}</span>
            </label>
            <div class="frow">
              <div class="f1"><label>{{ it('Agent 提交作者名（空 = 跟随仓库现有 git config）') }}</label>
                <NInput v-model:value="draft.git_author_name" size="small" placeholder="Orcsy Agent" /></div>
              <div class="f1"><label>{{ it('Agent 提交作者邮箱（空 = 跟随仓库现有 git config）') }}</label>
                <NInput v-model:value="draft.git_author_email" size="small" placeholder="agent@example.com" /></div>
            </div>
            <div class="hint">
              {{ it('企业审计场景用作者身份区分「Agent 提交」与「人工提交」；项目级可在项目设置里单独覆盖。') }}
            </div>
            <div class="sfoot"><NButton type="primary" :loading="gitSaving" @click="saveGit">{{ it('保存 Git 自动化设置') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'comments'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">forum</i> {{ it('任务评论与 @Agent') }}</template>
            <label class="checkline">
              <NSwitch v-model:value="draft.comments_enabled" />
              {{ it('启用评论区 @成员征求只读意见') }}
              <span class="hint">{{ it('评论里 @项目小组成员会触发一次只读独立运行（不改变任务状态）；关闭后 @ 仅作普通提及。') }}</span>
            </label>
            <div class="frow">
              <div class="f1"><label>{{ it('全局在途 @Agent 运行数上限') }}</label>
                <NInputNumber v-model:value="draft.comments_max_concurrent" :min="1" :max="16" /></div>
              <div class="f1"><label>{{ it('单任务并发 @Agent 数上限') }}</label>
                <NInputNumber v-model:value="draft.comments_max_per_task" :min="1" :max="8" /></div>
              <div class="f1"><label>{{ it('单任务每日 @Agent 运行上限') }}</label>
                <NInputNumber v-model:value="draft.comments_max_per_task_daily" :min="0" :max="1000" /></div>
              <div class="f1"><label>{{ it('单次只读探索轮数上限') }}</label>
                <NInputNumber v-model:value="draft.comments_max_turns" :min="1" :max="100" /></div>
            </div>
            <div class="hint">
              {{ it('超额自动排队或拒绝，防止评论风暴烧 token；每日上限 0 = 不限制。') }}
            </div>
            <div class="sfoot"><NButton type="primary" :loading="commentsSaving" @click="saveComments">{{ it('保存评论 @Agent 设置') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'conc'">
          <NCard size="small" class="scard">
            <template #header>
              <div style="display:flex; align-items:center; gap:10px; flex:1; justify-content:space-between; flex-wrap:wrap;">
                <span><i class="ms">bolt</i> {{ it('子代理并发预算') }}</span>
                <div style="display:flex; align-items:center; gap:6px;">
                  <NTag size="small" round :type="subagentLiveLimit === null ? 'default' : 'info'">
                    {{ subagentLiveLimit === null ? it('尚未建立配额池') : tFmt('当前生效的并发上限 {p0}', { p0: subagentLiveLimit }) }}
                  </NTag>
                  <NTooltip trigger="hover" placement="top" :style="{ maxWidth: '320px' }">
                    <template #trigger>
                      <i class="ms sm" style="cursor:help; color: var(--dim, #8891a5); font-size:16px;" tabindex="0">help_outline</i>
                    </template>
                    {{ subagentLiveLimit === null
                      ? it('配额池在 Agent 首次发起 LLM 请求时自动创建（按 base_url + api_key + model 分池），无需手动建立。跑一轮任务后此处会显示实际生效的并发上限。')
                      : it('当前生效的并发上限——可能低于配置值（自适应降速撞 429 后会临时对半砍，成功后逐步爬回）。多个模型/密钥各有独立配额池，取最小值为瓶颈。') }}
                  </NTooltip>
                </div>
              </div>
            </template>
            <span class="hint">{{ it('限制真正打给厂商的在途请求数（与「单次最多派 4 个子代理」的熔断值无关）；厂商不公开并发上限，撞 429 自动对半降并发，成功后逐步爬回。保存后立即生效。') }}</span>
            <div style="display:flex; gap:22px; flex-wrap:wrap; align-items:flex-end; margin-top:12px; margin-bottom:14px;">
              <div class="f1" style="margin:0;">
                <label>{{ it('最大并发请求数（1~16，同一模型+密钥共享）') }}</label>
                <NInputNumber v-model:value="subagentDraft.max_parallel" :min="1" :max="16" style="width: 160px;" />
              </div>
              <div class="f1" style="margin:0;">
                <label>{{ it('按 429 / Retry-After 自适应降速（厂商不返回限流头时也有效）') }}</label>
                <NSwitch v-model:value="subagentDraft.adaptive" />
              </div>
            </div>
            <div class="sfoot"><NButton type="primary" @click="saveConc">{{ it('保存并发预算') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'resilience'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">health_and_safety</i> {{ it('熔断与恢复') }}</template>
            <label class="checkline">
              <NSwitch v-model:value="draft.res_enabled" />
              {{ it('启用失败熔断（暂停项目）') }}
              <span class="hint">{{ it('连续失败或窗口失败率超阈值时，项目暂停领取新任务；正在跑的任务允许收尾。默认需要人工恢复，避免自动重启掩盖系统性故障。') }}</span>
            </label>
            <div class="frow">
              <div class="f1"><label>{{ it('连续失败阈值（0 = 不按此规则）') }}</label>
                <NInputNumber v-model:value="draft.res_consec" :min="0" :max="100" /></div>
              <div class="f1"><label>{{ it('失败率统计窗口（分钟）') }}</label>
                <NInputNumber v-model:value="draft.res_window" :min="1" :max="1440" /></div>
            </div>
            <div class="frow">
              <div class="f1"><label>{{ it('窗口失败率阈值（%，0 = 不按此规则）') }}</label>
                <NInputNumber v-model:value="draft.res_rate_pct" :min="0" :max="100" /></div>
              <div class="f1"><label>{{ it('窗口最少样本数') }}</label>
                <NInputNumber v-model:value="draft.res_samples" :min="1" :max="1000" /></div>
            </div>
            <label class="checkline">
              <NSwitch v-model:value="draft.res_auto" />
              {{ it('窗口结束后自动恢复') }}
              <span class="hint">{{ it('默认关闭：熔断后必须人工点「恢复」。开启后暂停满一个窗口自动恢复一次（清空旧失败记录）。') }}</span>
            </label>
            <label style="margin-top:6px">{{ it('当前暂停的项目') }}</label>
            <div class="budget-today">
              <div v-for="p in pausedProjects" :key="p.name" class="budget-row">
                <span class="budget-name">{{ p.name }} · {{ p.health?.pause_reason || it('已暂停') }}</span>
                <NButton size="tiny" type="warning" @click="resumeProject(p.name)">{{ it('恢复') }}</NButton>
              </div>
              <div v-if="!pausedProjects.length" class="hint">{{ it('当前没有暂停的项目') }}</div>
            </div>
            <div class="sfoot"><NButton type="primary" :loading="resilienceSaving" @click="saveResilience">{{ it('保存熔断设置') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'providers'">
          <NCard size="small" class="scard">
            <template #header>
              <div style="display:flex; align-items:center; gap:10px; flex:1; justify-content:space-between; flex-wrap:wrap;">
                <span><i class="ms">key</i> {{ it('审批 Provider') }}</span>
                <div style="display:flex; align-items:center; gap:8px;">
                  <ProviderPermissionHelp />
                  <NButton size="small" type="primary" @click="openProvider()">{{ it('+ 添加 Provider') }}</NButton>
                </div>
              </div>
            </template>
            <div class="hint">{{ it('配置 GitLab / GitHub / 飞书 / 钉钉等外部审批 Provider；密钥保存后只显示掩码。') }}</div>
            <div v-for="p in providerRows" :key="p.name"
                 style="display:flex; align-items:center; justify-content:space-between; gap:10px; padding:9px 0; border-bottom:1px solid var(--line);">
              <div style="min-width:0;">
                <b>{{ p.name }}</b>
                <NTag size="small" style="margin-left:8px;">{{ p.type }}</NTag>
                <span class="hint" style="margin-left:8px;">{{ providerSummary(p) }}</span>
              </div>
              <div class="btnrow">
                <NButton size="tiny" @click="openProvider(p.name)">{{ it('编辑') }}</NButton>
                <NButton size="tiny" quaternary type="error" @click="deleteProvider(p.name)">{{ it('删除') }}</NButton>
              </div>
            </div>
            <div v-if="!providerRows.length" class="hint" style="margin-top:8px;">{{ it('尚未配置 Provider') }}</div>
            <div class="hint" style="margin-top:10px;">
              {{ it('审批人 email ↔ Provider 身份映射与 quorum 策略在「风险审批」分区配置。') }}
            </div>
          </NCard>

          <NModal v-model:show="providerModal" preset="card" style="width:640px; max-width:94vw;"
                  :title="providerEditing ? it('编辑 Provider') : it('添加 Provider')">
            <div class="frow">
              <div class="f1"><label>{{ it('名称') }}</label>
                <NInput v-model:value="providerDraft.name" :disabled="!!providerEditing" placeholder="gitlab-test" /></div>
              <div class="f1"><label>{{ it('类型') }}</label>
                <NSelect v-model:value="providerDraft.type" :options="providerTypeOptions" :disabled="!!providerEditing" /></div>
            </div>
            <div class="frow" v-if="providerDraft.type !== 'fake'">
              <div class="f1"><label>Base URL（{{ it('可选') }}）</label>
                <NInput v-model:value="providerDraft.base_url" :placeholder="providerBasePlaceholder" /></div>
              <div class="f1"><label>{{ it('请求超时（秒）') }}</label>
                <NInputNumber v-model:value="providerDraft.timeout_seconds" :min="1" :max="60" /></div>
            </div>
            <template v-if="providerDraft.type === 'gitlab'">
              <div class="frow">
                <div class="f1"><label>Project ID / path</label>
                  <NInput v-model:value="providerDraft.project_id" placeholder="group/project 或数字 ID" /></div>
                <div class="f1"><label>Access Token</label>
                  <NInput v-model:value="providerDraft.token" type="password" show-password-on="click"
                          :placeholder="providerSecretPlaceholder('token')" /></div>
              </div>
            </template>
            <template v-if="providerDraft.type === 'github'">
              <div class="frow">
                <div class="f1"><label>Repository</label>
                  <NInput v-model:value="providerDraft.repo" placeholder="owner/name" /></div>
                <div class="f1"><label>Access Token</label>
                  <NInput v-model:value="providerDraft.token" type="password" show-password-on="click"
                          :placeholder="providerSecretPlaceholder('token')" /></div>
              </div>
            </template>
            <template v-if="providerDraft.type === 'feishu'">
              <div class="frow">
                <div class="f1"><label>App ID</label><NInput v-model:value="providerDraft.app_id" /></div>
                <div class="f1"><label>App Secret</label>
                  <NInput v-model:value="providerDraft.app_secret" type="password" show-password-on="click"
                          :placeholder="providerSecretPlaceholder('app_secret')" /></div>
              </div>
              <div class="frow">
                <div class="f1"><label>Approval Code</label><NInput v-model:value="providerDraft.approval_code" /></div>
                <div class="f1"><label>Originator user_id</label><NInput v-model:value="providerDraft.originator_user_id" /></div>
              </div>
              <div class="frow">
                <div class="f1"><label>Form widget ID（{{ it('可选') }}）</label><NInput v-model:value="providerDraft.form_widget_id" /></div>
              </div>
            </template>
            <template v-if="providerDraft.type === 'dingtalk'">
              <div class="frow">
                <div class="f1"><label>AppKey</label><NInput v-model:value="providerDraft.app_key" /></div>
                <div class="f1"><label>AppSecret</label>
                  <NInput v-model:value="providerDraft.app_secret" type="password" show-password-on="click"
                          :placeholder="providerSecretPlaceholder('app_secret')" /></div>
              </div>
              <div class="frow">
                <div class="f1"><label>Process Code</label><NInput v-model:value="providerDraft.process_code" placeholder="PROC-..." /></div>
                <div class="f1"><label>Originator user_id</label><NInput v-model:value="providerDraft.originator_user_id" /></div>
              </div>
              <div class="frow">
                <div class="f1"><label>Dept ID</label><NInputNumber v-model:value="providerDraft.dept_id" :min="1" /></div>
              </div>
              <label>{{ it('钉钉表单值（JSON 数组，按控件 label）') }}</label>
              <NInput v-model:value="providerDraft.form_component_values" type="textarea"
                      :autosize="{ minRows: 3, maxRows: 8 }"
                      placeholder='[{"name":"单行输入框","value":"Orcsy 风险审批"}]' />
            </template>
            <div class="frow">
              <div class="f1"><label>Callback Secret（{{ it('可选') }}）</label>
                <NInput v-model:value="providerDraft.callback_secret" type="password" show-password-on="click"
                        :placeholder="providerSecretPlaceholder('callback_secret')" /></div>
              <div class="f1"><label>{{ it('校验 TLS 证书') }}</label>
                <NSwitch v-model:value="providerDraft.verify_tls" /></div>
            </div>
            <div class="hint">{{ it('密钥留空表示保持原值；新增 Provider 时必填。') }}</div>
            <template #footer>
              <div style="display:flex; justify-content:flex-end; gap:8px;">
                <NButton @click="providerModal = false">{{ it('取消') }}</NButton>
                <NButton type="primary" :loading="providerSaving" @click="saveProvider">{{ it('保存 Provider') }}</NButton>
              </div>
            </template>
          </NModal>
        </div>
        <div v-if="settingsSection === 'risk'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">verified_user</i> {{ it('风险审批（合入前）') }}
              <ProviderHelp /></template>
            <label class="checkline">
              <NSwitch v-model:value="riskDraft.enabled" />
              {{ it('启用合入前风险审批') }}
              <span class="hint">{{ it('Phase 1 为单机单审批人；Phase 2 的 quorum 会签需配置外部 Provider（已支持 GitLab/GitHub/飞书/钉钉）。') }}</span>
            </label>
            <div class="hint">
              {{ it('建议同时设置看板登录密码；无密码看板只能防误操作，不能防本机恶意程序冒充审批。') }}
            </div>
            <div class="frow">
              <div class="f1"><label>{{ it('低风险策略') }}</label>
                <NSelect v-model:value="riskDraft.low" :options="riskPolicyOptions" /></div>
              <div class="f1"><label>{{ it('中风险策略') }}</label>
                <NSelect v-model:value="riskDraft.medium" :options="riskPolicyOptions" /></div>
              <div class="f1"><label>{{ it('高风险策略') }}</label>
                <NSelect v-model:value="riskDraft.high" :options="riskPolicyOptionsFull" /></div>
            </div>
            <div class="frow">
              <div class="f1"><label>{{ it('外部审批 Provider（quorum 用）') }}</label>
                <NSelect :value="riskDraft.provider || null"
                         :options="riskProviderOptions" clearable
                         :placeholder="it('未配置（先在「审批 Provider」里添加）')"
                         @update:value="(v: string | null) => { riskDraft.provider = v || '' }" />
                <div class="hint">{{ it('Provider 凭据在「审批 Provider」分区配置；这里选择名称。') }}</div>
              </div>
              <div class="f1"><label>{{ it('高风险会签人数（quorum）') }}</label>
                <NInputNumber v-model:value="riskDraft.quorum_high" :min="2" :max="20" /></div>
            </div>
            <div class="frow">
              <div class="f1"><label>{{ it('允许审批的 email（每行一个）') }}</label>
                <NInput v-model:value="riskDraft.allowed_text" type="textarea"
                        :autosize="{ minRows: 2, maxRows: 5 }"
                        :placeholder="it('alice@example.com')" /></div>
              <div class="f1"><label>{{ it('轮询间隔（秒，5~300）') }}</label>
                <NInputNumber v-model:value="riskDraft.poll_interval" :min="5" :max="300" /></div>
            </div>
            <label>{{ it('回调地址 callback_url（空 = 仅轮询）') }}</label>
            <div class="frow">
              <div class="f2"><NInput v-model:value="riskDraft.callback_url"
                                      placeholder="https://<domain>/api/risk-approval/callback/{provider}" /></div>
              <div class="f0"><NButton @click="useCurrentDomain">{{ it('使用当前访问域名') }}</NButton></div>
            </div>
            <div style="margin-top:10px; display:flex; justify-content:space-between; align-items:center;">
              <label style="margin:0">{{ it('审批人 email ↔ Provider 身份') }}</label>
              <NButton size="tiny" quaternary type="primary" @click="addRiskApprover">
                {{ it('+ 添加审批人') }}
              </NButton>
            </div>
            <div v-for="(a, ai) in riskApprovers" :key="ai"
                 style="display:flex; gap:6px; align-items:center; margin-bottom:6px; flex-wrap:wrap;">
              <NInput v-model:value="a.email" size="small" :placeholder="it('email')" style="width:200px" />
              <NInput v-model:value="a.gitlab" size="small" placeholder="GitLab username" style="width:140px" />
              <NInput v-model:value="a.github" size="small" placeholder="GitHub login" style="width:140px" />
              <NInput v-model:value="a.feishu" size="small" placeholder="Feishu user_id" style="width:140px" />
              <NInput v-model:value="a.dingtalk" size="small" placeholder="DingTalk user_id" style="width:140px" />
              <NButton size="tiny" quaternary type="error" @click="removeRiskApprover(ai)">{{ it('删除') }}</NButton>
            </div>
            <div class="hint">
              {{ it('email 是 quorum 计数唯一口径；未登记用户的批准/拒绝不会计入。') }}
            </div>
            <div class="frow">
              <div class="f1"><label>{{ it('审批等待上限（分钟，超时阻断）') }}</label>
                <NInputNumber v-model:value="riskDraft.timeout_minutes" :min="1" :max="1440" /></div>
            </div>
            <label>{{ it('追加高风险路径 glob（每行一个，如 src/billing/**）') }}</label>
            <NInput v-model:value="riskDraft.extra_text" type="textarea"
                    :autosize="{ minRows: 2, maxRows: 6 }"
                    :placeholder="it('src/billing/**')" />
            <div class="hint">
              {{ it('内置高风险路径已覆盖自更新、认证、脱敏、出网、预算、存储凭据、配置迁移、依赖锁文件、构建与部署；这里只追加项目自定义路径。') }}
            </div>
            <div class="sfoot">
              <NButton type="primary" :loading="riskSaving" @click="saveRiskApproval">
                {{ it('保存风险审批设置') }}
              </NButton>
            </div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'audit'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">history</i> {{ it('审计日志') }}</template>
            <div class="frow">
              <div class="f1"><label>{{ it('动作过滤（如 task / project / auth）') }}</label>
                <NInput v-model:value="auditAction" :placeholder="it('留空 = 全部')" /></div>
              <div class="f1"><label>{{ it('操作者过滤（user / api_key / local）') }}</label>
                <NInput v-model:value="auditActor" :placeholder="it('留空 = 全部')" /></div>
              <div class="f1" style="justify-content:flex-end">
                <NButton type="primary" secondary :loading="auditLoading" @click="loadAudit">{{ it('刷新') }}</NButton>
              </div>
            </div>
            <div class="audit-list">
              <div v-for="(e, i) in auditEntries" :key="i" class="audit-row">
                <span class="audit-time">{{ (e.ts || '').slice(5, 19).replace('T', ' ') }}</span>
                <span class="audit-action">{{ e.action }}</span>
                <span class="audit-actor">{{ e.actor }}<template v-if="e.ip"> · {{ e.ip }}</template></span>
                <span class="audit-target">{{ e.target }}</span>
                <NTag size="tiny" :bordered="false"
                      :type="e.result === 'ok' ? 'success' : 'error'">{{ e.result }}</NTag>
              </div>
              <div v-if="!auditLoading && !auditEntries.length" class="hint">{{ it('暂无审计记录') }}</div>
            </div>
            <div class="hint">
              {{ it('只展示最近记录；完整日志在数据目录 `logs/audit.jsonl`。参数只记摘要，不记密码、API Key 或任务正文。') }}
            </div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'review'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">rate_review</i> {{ it('任务审查（Review Agent）') }}</template>
      <label class="checkline">
        <NSwitch v-model:value="reviewDraft.enabled" />
        {{ it('启用审查（配置审查模型后即对全部项目默认生效；项目可单独关闭）') }}
      </label>
      <template v-if="reviewDraft.enabled">
        <div class="frow" style="margin-top:8px">
          <div class="f1"><label>{{ it('协议 provider') }}</label>
            <NSelect v-model:value="reviewDraft.provider" :options="[
              { label: it('openai（兼容协议）'), value: 'openai' },
              { label: 'anthropic', value: 'anthropic' },
            ]" /></div>
          <div class="f2"><label>{{ it('审查模型 model（必须与任务模型不同）') }}</label>
            <NSelect v-model:value="reviewDraft.model" :options="reviewModelOptions.map(m => ({ label: m.id, value: m.id }))"
                     filterable tag clearable :placeholder="it('如 deepseek-chat / glm-4-flash（可配便宜小模型）')"
                     @update:value="(v: string | null) => { reviewDraft.model = v || '' }" /></div>
        </div>
        <div class="frow">
          <div class="f1"><label>{{ it('接口 base_url') }}</label>
            <NInput v-model:value="reviewDraft.base_url" placeholder="https://api.deepseek.com/v1" /></div>
        <div class="f1"><label>{{ it('工具调用协议（留空继承全局）') }}</label>
          <NSelect v-model:value="reviewDraft.tool_protocol" :options="[
            { label: it('跟随全局'), value: '' },
            { label: 'native — 原生 function calling', value: 'native' },
            { label: 'text — 文本协议兜底', value: 'text' },
          ]" /></div>
          <div class="f1"><label>{{ it('密钥 api_key') }}</label>
            <NInput v-model:value="reviewDraft.api_key" type="password"
                    :show-password-on="reviewDraft.api_key ? 'click' : undefined"
                    :placeholder="reviewKeyConfigured && reviewKeyMasked ? tFmt('已配置（{p0}），留空保持原值', { p0: reviewKeyMasked }) : it('审查模型服务密钥')"
                    @update:value="reviewKeyTouched = true" /></div>
        </div>
        <label class="checkline" style="margin-top: 6px">
          <NSwitch v-model:value="reviewDraft.enable_thinking" />
          {{ it('请求侧开启模型思考（审查模型）') }}
          <span class="hint">{{ it('默认关闭：审查模型通常无需开启；Anthropic 审查模型需开启后才返回 thinking 块并应用档位。') }}</span>
        </label>
        <div class="frow" v-if="reviewTierCap.supported" style="margin-bottom: 10px">
          <div class="f1">
            <label>{{ it('模型推理档位 reasoning_effort（仅支持的厂商模型显示）') }}</label>
            <NSelect v-model:value="reviewDraft.reasoning_effort" :options="reviewTierOptions"
                     :disabled="reviewTierCap.needsThinking && !reviewDraft.enable_thinking" />
            <div class="hint">{{ tierHintText(reviewTierCap) }}</div>
          </div>
        </div>
        <div class="frow">
          <div class="f1"><label>{{ it('单次审查轮数上限（max_turns）') }}</label>
            <NInputNumber v-model:value="reviewDraft.max_turns" :min="-1" :max="100" :placeholder="it('-1 为不限')" />
            <div class="hint" style="margin-top:2px">{{ it('单次审查工具交互轮次上限（-1 为不限，默认 10）') }}</div></div>
          <div class="f1"><label>{{ it('返工审查轮数上限（全局默认，-1 为不上限）') }}</label>
            <NInputNumber v-model:value="reviewDraft.max_review_rounds" :min="-1" :max="10" :placeholder="it('-1 为不限')" />
            <div class="hint" style="margin-top:2px">{{ it('不通过累计达到上限转受阻（-1 表示不上限持续返工）') }}</div></div>
        </div>
        <label class="checkline stack">
          <NSwitch v-model:value="reviewDraft.security_enabled" />
          {{ it('独立安全审查轮') }}
          <span class="hint">{{ it('AI 审查前先做确定性密钥扫描与可选依赖 CVE；默认开启，不额外调用模型。') }}</span>
        </label>
        <div class="frow">
          <div class="f1"><label>{{ it('安全审查阻断阈值') }}</label>
            <NSelect v-model:value="reviewDraft.security_fail_on" :options="[
              { label: it('major — 密钥泄露与依赖 CVE 都阻断'), value: 'major' },
              { label: it('blocker — 仅密钥泄露阻断，CVE 只留提示'), value: 'blocker' },
            ]" />
            <div class="hint" style="margin-top:2px">{{ it('独立于项目质量门 fail_on；默认 major 保持「密钥 + CVE」都阻断。') }}</div></div>
          <div class="f1"><label>{{ it('保留问题条数上限（max_issues）') }}</label>
            <NInputNumber v-model:value="reviewDraft.max_issues" :min="1" :max="500" />
            <div class="hint" style="margin-top:2px">{{ it('任务正文与返工输入保留的问题条数（按严重度优先）；完整清单仍在运行台账。') }}</div></div>
        </div>
        <label class="checkline stack">
          <NSwitch v-model:value="reviewDraft.require_evidence" />
          {{ it('审查意见必须附验收标准与证据') }}
          <span class="hint">{{ it('blocker/major 缺少 criterion/evidence（或复现命令）时自动降级为提示，防止无依据的挑刺阻断合入。') }}</span>
        </label>
        <label class="checkline stack">
          <NSwitch v-model:value="reviewDraft.require_rework_verification" />
          {{ it('返工轮必须附测试/构建证据') }}
          <span class="hint">{{ it('返工任务 completed 前必须运行 test/build/lint/typecheck 并成功；review_no_tests 任务可豁免。') }}</span>
        </label>
        <label class="checkline stack">
          <NSwitch v-model:value="reviewDraft.verify_repro" />
          {{ it('复跑审查声称失败的测试') }}
          <span class="hint">{{ it('审查问题提供 repro_command 时由系统复跑；退出码 0（未复现）降级为提示，只允许测试/构建/静态检查类命令。') }}</span>
        </label>
        <label class="checkline stack">
          <NSwitch v-model:value="reviewDraft.allow_test_commands" />
          {{ it('审查可执行测试命令') }}
          <span class="hint">{{ it('审查 agent 可用 run_command 实测验证（受项目命令白名单与访问权限审批约束）；关闭=纯只读审查。') }}</span>
        </label>
        <label class="checkline stack">
          <NSwitch v-model:value="reviewDraft.squash_merge" />
          {{ it('返工通过后收敛提交') }}
          <span class="hint">{{ it('返工任务的多个 WIP 提交在通过审查后 merge --squash 收敛为单提交；关闭=保留 --no-ff 合并。') }}</span>
        </label>
        <div class="btnrow" style="margin-top:6px">
          <NButton size="small" :loading="reviewFetching" @click="fetchReviewModelList">{{ it('获取模型列表') }}</NButton>
          <span class="hint">{{ it('审查与任务使用不同模型交叉验证，防止「自审自批」；后端保存时强制校验互斥。') }}</span>
        </div>
      </template>
      <div class="sfoot"><NButton type="primary" :loading="reviewSaving" @click="saveReview">{{ it('保存审查配置') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'tools'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">handyman</i> {{ it('Agent 工具与访问权限') }}</template>
            <!-- 一级：四大核心分类 Tab -->
            <div style="margin-bottom: 14px;">
              <NTabs v-model:value="toolsTab" type="segment" size="small" class="tools-tabs">
                <NTabPane name="tools">
                  <template #tab>
                    <i class="ms">handyman</i> {{ it('Agent 工具能力') }}
                    <NTag size="tiny" round :type="toolsEnabledCount === toolsTotalCount ? 'success' : 'default'" style="margin-left: 6px;">
                      {{ toolsEnabledCount }}/{{ toolsTotalCount }}
                    </NTag>
                  </template>
                </NTabPane>
                <NTabPane name="commands">
                  <template #tab>
                    <i class="ms">terminal</i> {{ it('终端命令白名单') }}
                    <NTag size="tiny" round :type="cmdsEnabledCount === cmdsTotalCount ? 'success' : 'warning'" style="margin-left: 6px;">
                      {{ cmdsEnabledCount }}/{{ cmdsTotalCount }}
                    </NTag>
                  </template>
                </NTabPane>
                <NTabPane name="debug">
                  <template #tab>
                    <i class="ms">language</i> {{ it('本地调试与浏览器') }}
                    <NTag size="tiny" round :type="debugActiveCount > 0 ? 'info' : 'default'" style="margin-left: 6px;">
                      {{ debugActiveCount > 0 ? tFmt('{p0} 项启用', { p0: debugActiveCount }) : it('默认关闭') }}
                    </NTag>
                  </template>
                </NTabPane>
                <NTabPane name="perms"><template #tab><i class="ms">lock</i> {{ it('权限模式与环境') }}</template></NTabPane>
              </NTabs>
            </div>

            <!-- TAB 1: Agent 工具能力 (Core & Extended Tools) -->
            <div v-show="toolsTab === 'tools'" class="tab-content">
              <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px; gap:12px; flex-wrap:wrap;">
                <span class="hint">{{ it('控制 Agent 在任务中可调用的内置核心工具；关闭的工具不会下发给大模型提示词。') }}</span>
                <NInput v-model:value="toolSearch" size="small" :placeholder="it('搜索工具名称或描述...')" clearable style="width: 240px;" />
              </div>

              <div class="tool-groups-container">
                <div v-for="cat in filteredToolCategories" :key="cat.key" class="group-card">
                  <div class="group-header">
                    <div class="group-title-wrap">
                      <span class="group-icon"><i class="ms">{{ miIcon(cat.icon) || cat.icon }}</i></span>
                      <span class="group-title">{{ cat.label }}</span>
                      <span class="group-desc">{{ cat.description }}</span>
                    </div>
                    <div class="group-ops">
                      <NTag size="small" round :type="getGroupToolsCount(cat.tools).enabled === getGroupToolsCount(cat.tools).total ? 'success' : 'warning'">
                        {{ it('已启用') }} {{ getGroupToolsCount(cat.tools).enabled }} / {{ getGroupToolsCount(cat.tools).total }}
                      </NTag>
                      <NButton size="tiny" quaternary @click="toggleToolsGroup(cat.tools, true)">{{ it('全选') }}</NButton>
                      <NButton size="tiny" quaternary @click="toggleToolsGroup(cat.tools, false)">{{ it('全关') }}</NButton>
                    </div>
                  </div>
                  <div class="group-items-grid">
                    <div v-for="tk in getFilteredTools(cat.tools)" :key="tk.name" class="tool-card-item">
                      <div class="tool-card-left">
                        <NSwitch v-if="tk.name === 'finish'" size="small" :value="true" disabled />
                        <NSwitch v-else size="small" v-model:value="toolsDraft[tk.name]" />
                        <span class="tool-name">{{ tk.name }}</span>
                        <NTag size="tiny" :bordered="false" :type="getToolRiskTag(tk.name).type" class="risk-tag">
                          {{ getToolRiskTag(tk.name).label }}
                        </NTag>
                      </div>
                      <div class="tool-card-right">
                        <span class="tool-desc">{{ tk.description }}</span>
                      </div>
                    </div>
                  </div>
                </div>

                <!-- 本地调试工具引导卡片 -->
                <div class="group-card guide-card" style="background: rgba(0, 128, 255, 0.04); border: 1px dashed rgba(0, 128, 255, 0.3);">
                  <div class="group-header" style="border-bottom: none; padding: 10px 14px;">
                    <div class="group-title-wrap">
                      <span class="group-icon"><i class="ms sm">explore</i></span>
                      <span class="group-title">{{ it('本地开发服务与浏览器自动化扩展') }}</span>
                      <span class="group-desc">{{ it('包含 dev_server_* 服务管理（3工具）、http_request 接口调试（1工具）与 Chromium 浏览器自动化（10工具）') }}</span>
                    </div>
                    <div class="group-ops">
                      <NButton size="small" type="primary" secondary @click="toolsTab = 'debug'">
                        {{ it('进入本地调试配置') }} ({{ tFmt('{p0} 项启用', { p0: debugActiveCount }) }}) <i class="ms sm">arrow_forward</i>
                      </NButton>
                    </div>
                  </div>
                </div>
              </div>
              <div class="hint tool-foot" style="margin-top: 10px;">
                {{ it('* finish 为任务结束的协议工具，始终可用；各工具的「变更·需审批」与「高危·需审批」属性受「权限模式与环境」配置约束。') }}
              </div>
            </div>

            <!-- TAB 2: 终端命令白名单 (Terminal Commands Whitelist) -->
            <div v-show="toolsTab === 'commands'" class="tab-content">
              <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px; gap:12px; flex-wrap:wrap;">
                <span class="hint">
                  {{ it('按语言和技术生态细分管理默认放行的命令。关闭的命令从默认白名单移除（Agent 调 run_command 会被直接拦截）。') }}
                </span>
                <div class="cmd-actions">
                  <NButton size="tiny" secondary @click="toggleAllCommands(true)">{{ it('全部放行') }}</NButton>
                  <NButton size="tiny" secondary @click="toggleAllCommands(false)">{{ it('全部禁用') }}</NButton>
                  <NInput v-model:value="cmdSearch" size="small" class="cmd-search"
                          :placeholder="it('过滤命令（如 pytest、npm）...')" clearable />
                </div>
              </div>

              <div class="cmd-groups-container">
                <div v-for="cat in filteredCommandCategories" :key="cat.key" class="group-card">
                  <div class="group-header">
                    <div class="group-title-wrap">
                      <span class="group-icon"><i class="ms">{{ miIcon(cat.icon) || cat.icon }}</i></span>
                      <span class="group-title">{{ cat.label }}</span>
                      <span class="group-desc">{{ cat.description }}</span>
                    </div>
                    <div class="group-ops">
                      <NTag size="small" round :type="getGroupCommandsCount(cat.commands).enabled === getGroupCommandsCount(cat.commands).total ? 'success' : 'warning'">
                        {{ it('已放行') }} {{ getGroupCommandsCount(cat.commands).enabled }} / {{ getGroupCommandsCount(cat.commands).total }}
                      </NTag>
                      <NButton size="tiny" quaternary @click="toggleCommandsGroup(cat.commands, true)">{{ it('全选') }}</NButton>
                      <NButton size="tiny" quaternary @click="toggleCommandsGroup(cat.commands, false)">{{ it('全关') }}</NButton>
                    </div>
                  </div>
                  <div class="cmd-chips-grid">
                    <label v-for="c in getFilteredCommands(cat.commands)" :key="c" class="cmd-chip-card" :class="{ 'disabled-chip': commandsDraft[c] === false }">
                      <NSwitch size="small" v-model:value="commandsDraft[c]" />
                      <span class="cmd-chip-name">{{ c }}</span>
                    </label>
                  </div>
                </div>
              </div>
              <div class="hint tool-foot" style="margin-top: 10px;">
                {{ it('项目设置对话框中的「命令白名单」仍可输入指定命令列表整表替换全局默认白名单。') }}
              </div>
            </div>

            <!-- TAB 3: 本地调试与浏览器 (Local Debug & Browser) -->
            <div v-show="toolsTab === 'debug'" class="tab-content">
              <div class="dbg-switches-box">
                <div class="group-card" style="margin-bottom: 12px;">
                  <div class="group-header">
                    <div class="group-title-wrap">
                      <span class="group-icon"><i class="ms sm">rocket_launch</i></span>
                      <span class="group-title">{{ it('后台开发服务管理 (dev_server)') }}</span>
                      <span class="group-desc">{{ it('支持任务中后台常驻启动 dev server（自动端口与就绪等待），任务结束自动清理') }}</span>
                    </div>
                    <div class="group-ops">
                      <label class="checkline" style="gap:6px">
                        <span style="font-size:12px; font-weight:600">{{ it('服务组主开关：') }}</span>
                        <NSwitch size="small" v-model:value="devServerGroupEnabled" />
                      </label>
                    </div>
                  </div>
                  <div class="group-items-grid">
                    <div v-for="name in devServerTools" :key="name" class="tool-card-item">
                      <div class="tool-card-left">
                        <NSwitch size="small" v-model:value="toolsDraft[name]" />
                        <span class="tool-name">{{ name }}</span>
                        <NTag size="tiny" :bordered="false" :type="getToolRiskTag(name).type" class="risk-tag">
                          {{ getToolRiskTag(name).label }}
                        </NTag>
                      </div>
                      <div class="tool-card-right">
                        <span class="tool-desc">{{ getToolDesc(name) }}</span>
                      </div>
                    </div>
                  </div>
                </div>

                <div class="group-card" style="margin-bottom: 12px;">
                  <div class="group-header">
                    <div class="group-title-wrap">
                      <span class="group-icon"><i class="ms sm">language</i></span>
                      <span class="group-title">{{ it('本地 HTTP API 调试 (http_request)') }}</span>
                      <span class="group-desc">{{ it('支持对本地或内网开发服务发起 HTTP 请求，调试 REST/GraphQL 接口（受下方主机白名单约束）') }}</span>
                    </div>
                    <div class="group-ops">
                      <NSwitch size="small" v-model:value="toolsDraft['http_request']" />
                    </div>
                  </div>
                  <div class="tool-card-item" style="border: none;">
                    <div class="tool-card-left">
                      <span class="tool-name">http_request</span>
                      <NTag size="tiny" :bordered="false" :type="getToolRiskTag('http_request').type" class="risk-tag">
                        {{ getToolRiskTag('http_request').label }}
                      </NTag>
                    </div>
                    <div class="tool-card-right">
                      <span class="tool-desc">{{ getToolDesc('http_request') }}</span>
                    </div>
                  </div>
                </div>

                <div class="group-card" style="margin-bottom: 12px;">
                  <div class="group-header">
                    <div class="group-title-wrap">
                      <span class="group-icon"><i class="ms sm">explore</i></span>
                      <span class="group-title">{{ it('本地 Chromium 浏览器调试 (browser)') }}</span>
                      <span class="group-desc">{{ it('驱动本地 Chrome/Edge 浏览器，支持访问页面、点击输入、截图与监听控制台/网络日志') }}</span>
                    </div>
                    <div class="group-ops">
                      <label class="checkline" style="gap:6px">
                        <span style="font-size:12px; font-weight:600">{{ it('浏览器组主开关：') }}</span>
                        <NSwitch size="small" v-model:value="browserGroupEnabled" />
                      </label>
                    </div>
                  </div>
                  <div class="group-items-grid">
                    <div v-for="name in browserTools" :key="name" class="tool-card-item">
                      <div class="tool-card-left">
                        <NSwitch size="small" v-model:value="toolsDraft[name]" />
                        <span class="tool-name">{{ name }}</span>
                        <NTag size="tiny" :bordered="false" :type="getToolRiskTag(name).type" class="risk-tag">
                          {{ getToolRiskTag(name).label }}
                        </NTag>
                      </div>
                      <div class="tool-card-right">
                        <span class="tool-desc">{{ getToolDesc(name) }}</span>
                      </div>
                    </div>
                  </div>
                </div>

                <!-- 浏览器运行时与网络安全配置卡片 -->
                <div class="group-card">
                  <div class="group-header">
                    <div class="group-title-wrap">
                      <span class="group-icon"><i class="ms">settings</i></span>
                      <span class="group-title">{{ it('调试环境运行参数与安全限制') }}</span>
                      <span class="group-desc">{{ it('配置浏览器内核路径、窗口显示模式及内网穿透防护主机白名单') }}</span>
                    </div>
                  </div>
                  <div style="padding: 12px;">
                    <div class="frow">
                      <div class="f1"><label>{{ it('浏览器引擎') }}</label>
                        <NSelect v-model:value="localDebugDraft.browser" :options="[
                          { label: it('auto（优先 Chrome，无则回退 Edge）'), value: 'auto' },
                          { label: 'Google Chrome', value: 'chrome' },
                          { label: 'Microsoft Edge', value: 'edge' },
                        ]" /></div>
                      <div class="f2"><label>{{ it('自定义浏览器路径（留空则自动探测系统安装）') }}</label>
                        <NInput v-model:value="localDebugDraft.browser_executable" placeholder="C:\...\chrome.exe" /></div>
                    </div>
                    <div class="frow" style="margin-top:8px;align-items:center">
                      <label class="cmd-chip">
                        <NSwitch size="small" v-model:value="localDebugDraft.headless" />
                        <span class="cmd-name">{{ it('无头模式运行（关闭时在桌面弹出浏览器窗口，可直观围观操作）') }}</span>
                      </label>
                      <NButton size="small" :loading="testingBrowser" @click="onTestBrowser">{{ it('测试浏览器探测') }}</NButton>
                    </div>
                    <div class="frow" style="margin-top:10px">
                      <div class="f2">
                        <label>{{ it('允许访问的主机白名单（每行一个，限制未经授权的内网访问；默认仅允许回环地址）') }}</label>
                        <NInput v-model:value="localDebugDraft.hosts_text" type="textarea" :rows="3"
                                placeholder="localhost&#10;127.0.0.1&#10;::1" />
                      </div>
                      <div class="f1">
                        <label>{{ it('导航超时 / 服务就绪超时（秒）') }}</label>
                        <div style="display:flex;gap:8px">
                          <NInputNumber v-model:value="localDebugDraft.navigation_timeout_seconds" :min="5" :max="300" :placeholder="it('导航')" />
                          <NInputNumber v-model:value="localDebugDraft.service_ready_timeout_seconds" :min="5" :max="600" :placeholder="it('就绪')" />
                        </div>
                      </div>
                    </div>
                    <div class="hint tool-foot" style="margin-top:8px; margin-bottom:0">
                      {{ it('浏览器顶层导航与 http_request 仅放行上述白名单主机；云元数据等敏感网段强制拦截；项目级设置可额外追加局域网测试机。') }}
                    </div>
                  </div>
                </div>
              </div>
            </div>

            <!-- TAB 4: 权限模式与环境 (Permissions & Environment) -->
            <div v-show="toolsTab === 'perms'" class="tab-content">
              <div class="group-card" style="margin-bottom: 12px; padding: 12px;">
                <div style="font-size: 13px; font-weight: 600; margin-bottom: 8px; color: var(--text);">
                  <i class="ms sm">security</i> {{ it('敏感操作访问权限模式') }}
                </div>
                <div class="frow">
                  <div class="f2"><label>{{ it('访问权限模式（敏感操作是否挂起等待看板批准）') }}</label>
                    <NSelect v-model:value="permDraft.mode" :options="permOptions" /></div>
                  <div class="f1"><label>{{ it('审批超时（分钟，1~1440，无人响应自动拒绝）') }}</label>
                    <NInputNumber v-model:value="permDraft.timeout_minutes" :min="1" :max="1440" /></div>
                </div>
                <div class="hint pwd-hint" style="margin-top: 6px;">
                  {{ it('询问模式会暂停当前操作并显示「待审批」入口：批准后执行该操作，拒绝后将拒绝结果交给 Agent 处理；可在项目设置中单独覆盖此模式。') }}
                </div>
              </div>

              <div class="group-card" style="margin-bottom: 12px; padding: 12px;">
                <div style="font-size: 13px; font-weight: 600; margin-bottom: 8px; color: var(--text);">
                  <i class="ms sm">gpp_maybe</i> {{ it('操作级风险分级') }}
                </div>
                <label class="checkline stack" style="margin: 0; padding: 0; border: none; background: none;">
                  <div style="display:flex;align-items:center;gap:8px">
                    <NSwitch v-model:value="opRiskDraft.enabled" />
                    <span style="font-weight: 600; font-size: 13px; color: var(--text);">{{ it('启用操作级风险策略') }}</span>
                  </div>
                  <span class="hint" style="margin-top: 6px;">{{ it('把工具调用/命令分为六档风险并按 allow / ask / deny 决策；deny 优先于任何 allow，full_access 也不绕过。commit/merge 默认询问、deploy 默认拒绝。') }}</span>
                </label>
                <template v-if="opRiskDraft.enabled">
                  <div style="display:flex; flex-wrap:wrap; gap:10px; margin-top:10px">
                    <div v-for="r in opRiskLabels" :key="r.key" style="min-width:170px; flex:1">
                      <label>{{ it(r.label) }}</label>
                      <NSelect v-model:value="opRiskDraft.rules[r.key]" size="small" :options="opRiskOptions" />
                    </div>
                  </div>
                  <label style="font-size:12px;color:var(--dim);margin-top:10px;display:block">{{ it('额外拒绝的 glob（每行一个，对完整命令字符串匹配）') }}</label>
                  <NInput v-model:value="opRiskDraft.deny_patterns" type="textarea" :rows="2"
                          placeholder="git push --force*" />
                </template>
              </div>

              <div class="group-card" style="margin-bottom: 12px; padding: 12px;">
                <div style="font-size: 13px; font-weight: 600; margin-bottom: 8px; color: var(--text);">
                  <i class="ms sm">shield</i> {{ it('高级执行：沙箱 / 代码图谱 / 重规划') }}
                </div>
                <div class="hint" :style="{ marginBottom: '8px', color: runnerHealth?.configured && runnerHealth.available === false ? '#d03050' : '' }">
                  <i class="ms sm">dns</i> {{ tFmt('命令/LSP Runner：{p0}', { p0: runnerHealthLabel }) }}
                </div>
                <div v-if="runnerHealth?.configured" class="hint" :style="{ marginBottom: '8px', color: runnerHealth.app_side_exec === 'allowed' ? '#d03050' : '' }">
                  <i class="ms sm">gpp_maybe</i> {{ tFmt('App 侧执行：{p0}', { p0: appSideExecLabel }) }}
                </div>
                <label class="checkline stack" style="margin: 0; padding: 0; border: none; background: none;">
                  <div style="display:flex;align-items:center;gap:8px">
                    <NSwitch v-model:value="execSandboxDraft.enabled" />
                    <span style="font-weight: 600; font-size: 13px; color: var(--text);">{{ it('最小权限执行层') }}</span>
                  </div>
                  <span class="hint" style="margin-top: 6px;">{{ it('净化 Agent run_command 的敏感环境变量（KEY/TOKEN/SECRET/PASSWORD 等），可配置命令前缀套 bwrap/firejail 等外部沙箱。Windows 未配前缀时仅做环境净化，不宣称完全沙箱。') }}</span>
                </label>
                <template v-if="execSandboxDraft.enabled">
                  <div class="frow" style="margin-top: 8px;">
                    <div class="f1"><label>{{ it('保留的环境变量（每行一个，支持 * 通配）') }}</label>
                      <NInput v-model:value="execSandboxDraft.env_allow" type="textarea" :rows="2"
                              placeholder="ORCSY_*" /></div>
                    <div class="f1"><label>{{ it('命令前缀（空格分隔，如 bwrap --dev-bind / / --）') }}</label>
                      <NInput v-model:value="execSandboxDraft.command_prefix" type="textarea" :rows="2"
                              placeholder="bwrap --dev-bind / / --" /></div>
                  </div>
                  <label class="checkline" style="margin-top: 6px;">
                    <NSwitch v-model:value="execSandboxDraft.scrub_env" />
                    <span>{{ it('净化敏感环境变量（关闭则只套命令前缀）') }}</span>
                  </label>

                  <div style="border-top: 1px solid var(--line); margin: 12px 0 8px;"></div>
                  <label class="checkline stack" style="margin: 0;">
                    <div style="display:flex;align-items:center;gap:8px">
                      <NSwitch v-model:value="execSandboxDraft.win_enabled" />
                      <span style="font-weight: 600; font-size: 13px; color: var(--text);">{{ it('Windows 原生沙箱（SEC-06）') }}</span>
                    </div>
                    <span class="hint" style="margin-top: 6px;">{{ it('仅在 Windows 原生、未配置 Runner 时生效；Runner 优先。两种隔离身份：AppContainer SID 或低权限本地用户（每 run 重置随机密码）；默认无网络，不能读取当前用户凭据库/AppData（除非显式授权）；无法启用时 fail closed，不会静默回退为同用户执行。通常需要以管理员运行 Orcsy。') }}</span>
                  </label>
                  <template v-if="execSandboxDraft.win_enabled">
                    <div class="frow" style="margin-top: 8px;">
                      <div class="f1"><label>{{ it('隔离身份') }}</label>
                        <NSelect v-model:value="execSandboxDraft.win_mode" size="small" :options="[
                          { label: it('AppContainer'), value: 'appcontainer' },
                          { label: it('低权限本地用户'), value: 'localuser' },
                        ]" /></div>
                      <div class="f1"><label>{{ it('网络策略') }}</label>
                        <NSelect v-model:value="execSandboxDraft.win_network_mode" size="small" :options="[
                          { label: it('无网络（默认）'), value: 'off' },
                          { label: it('完全放行'), value: 'full' },
                          { label: it('域名/端口白名单'), value: 'allowlist' },
                        ]" /></div>
                    </div>
                    <div class="frow" style="margin-top: 8px;">
                      <div class="f1"><label>{{ it('AppContainer profile 名') }}</label>
                        <NInput v-model:value="execSandboxDraft.win_profile" placeholder="OrcsySandbox" /></div>
                      <div class="f1" v-if="execSandboxDraft.win_mode === 'localuser'"><label>{{ it('低权限本地用户名') }}</label>
                        <NInput v-model:value="execSandboxDraft.win_localuser_name" placeholder="OrcsySandboxUser" /></div>
                    </div>
                    <div class="frow" style="margin-top: 8px;">
                      <div class="f1"><label>{{ it('工具链额外授权目录（每行一个，Read+Execute）') }}</label>
                        <NInput v-model:value="execSandboxDraft.win_grant_paths" type="textarea" :rows="2"
                                placeholder="C:\Python312" /></div>
                    </div>
                    <div v-if="execSandboxDraft.win_network_mode === 'allowlist'" class="frow" style="margin-top: 8px;">
                      <div class="f1"><label>{{ it('网络白名单（每行 host[:port]，host 支持域名/IP/CIDR）') }}</label>
                        <NInput v-model:value="execSandboxDraft.win_network_allow" type="textarea" :rows="3"
                                placeholder="pypi.org:443&#10;127.0.0.1:8000" />
                        <span class="hint">{{ it('域名在命令启动时由宿主解析一次；沙箱内自行 DNS 查询需另放行 DNS 服务器:53。回环连接同样受控，本机服务需显式放行 127.0.0.1:port。') }}</span></div>
                    </div>
                    <div class="frow" style="margin-top: 8px;">
                      <div class="f1"><label>{{ it('单进程内存上限（MB，0 = 不限制）') }}</label>
                        <NInputNumber v-model:value="execSandboxDraft.win_job_memory_mb" :min="0" :max="262144" /></div>
                      <div class="f1"><label>{{ it('活动进程数上限（0 = 不限制）') }}</label>
                        <NInputNumber v-model:value="execSandboxDraft.win_job_process_limit" :min="0" :max="10000" /></div>
                    </div>
                    <label class="checkline" style="margin-top: 6px;">
                      <NSwitch v-model:value="execSandboxDraft.win_grant_acl" />
                      <span>{{ it('自动给项目目录授予 Modify（关闭则需自行预授权）') }}</span>
                    </label>
                    <div style="margin-top: 10px;">
                      <NButton size="small" type="warning" ghost @click="cleanupWindowsSandbox">{{ it('清理沙箱痕迹') }}</NButton>
                    </div>
                  </template>
                </template>

                <div style="border-top: 1px solid var(--line); margin: 10px 0;"></div>
                <label class="checkline stack" style="margin: 0; padding: 0; border: none; background: none;">
                  <div style="display:flex;align-items:center;gap:8px">
                    <NSwitch v-model:value="codeGraphDraft.enabled" />
                    <span style="font-weight: 600; font-size: 13px; color: var(--text);">{{ it('代码图谱') }}</span>
                  </div>
                  <span class="hint" style="margin-top: 6px;">{{ it('为代码任务建立文件/符号/导入索引，Agent 用 code_map 先锁定候选文件再读取，降低上下文成本。索引只读、可重建。') }}</span>
                </label>
                <div v-if="codeGraphDraft.enabled" class="frow" style="margin-top: 8px;">
                  <div class="f1"><label>{{ it('最多索引文件数（100~50000）') }}</label>
                    <NInputNumber v-model:value="codeGraphDraft.max_files" :min="100" :max="50000" /></div>
                  <div class="f1"><label>{{ it('单文件大小上限（KB，64~4096）') }}</label>
                    <NInputNumber v-model:value="codeGraphDraft.max_file_kb" :min="64" :max="4096" /></div>
                </div>

                <div style="border-top: 1px solid var(--line); margin: 10px 0;"></div>
                <label class="checkline stack" style="margin: 0; padding: 0; border: none; background: none;">
                  <div style="display:flex;align-items:center;gap:8px">
                    <NSwitch v-model:value="lspDraft.enabled" />
                    <span style="font-weight: 600; font-size: 13px; color: var(--text);">{{ it('LSP 语义层') }}</span>
                  </div>
                  <span class="hint" style="margin-top: 6px;">{{ it('通过 multilspy 提供 definition / references / document_symbols / workspace_symbols；需安装对应语言服务器。默认关闭，建议只在可信项目启用。') }}</span>
                </label>
                <div v-if="lspDraft.enabled" class="frow" style="margin-top: 8px;">
                  <div class="f1"><label>{{ it('启用语言') }}</label>
                    <NSelect v-model:value="lspDraft.languages" multiple size="small"
                             :options="lspLanguageOptions" /></div>
                  <div class="f1"><label>{{ it('启动/查询超时（秒）') }}</label>
                    <NInputNumber v-model:value="lspDraft.timeout_seconds" :min="5" :max="300" /></div>
                  <div class="f1"><label>{{ it('单次最多结果') }}</label>
                    <NInputNumber v-model:value="lspDraft.max_results" :min="1" :max="500" /></div>
                </div>
                <div style="border-top: 1px solid var(--line); margin: 10px 0;"></div>
                <label class="checkline stack" style="margin: 0; padding: 0; border: none; background: none;">
                  <div style="display:flex;align-items:center;gap:8px">
                    <NSwitch v-model:value="replanDraft.enabled" />
                    <span style="font-weight: 600; font-size: 13px; color: var(--text);">{{ it('动态重规划') }}</span>
                  </div>
                  <span class="hint" style="margin-top: 6px;">{{ it('记录计划快照；显式失效标记、连续同类型失败或耗时超预估时创建 PM 重规划任务，并阻止下游级联失败。') }}</span>
                </label>
                <div v-if="replanDraft.enabled" class="frow" style="margin-top: 8px;">
                  <div class="f1"><label>{{ it('每个计划最多重规划次数（1~10）') }}</label>
                    <NInputNumber v-model:value="replanDraft.max_replans" :min="1" :max="10" /></div>
                  <div class="f1"><label>{{ it('耗时触发倍数（1.0~10.0）') }}</label>
                    <NInputNumber v-model:value="replanDraft.time_multiplier" :min="1" :max="10" :step="0.5" /></div>
                </div>

                <div style="border-top: 1px solid var(--line); margin: 10px 0;"></div>
                <label class="checkline stack" style="margin: 0; padding: 0; border: none; background: none;">
                  <div style="display:flex;align-items:center;gap:8px">
                    <NSwitch v-model:value="txSandboxDraft.enabled" />
                    <span style="font-weight: 600; font-size: 13px; color: var(--text);">{{ it('任务级事务沙盒') }}</span>
                  </div>
                  <span class="hint" style="margin-top: 6px;">{{ it('仅对启用每任务 Git worktree 的代码任务生效：任务取消或执行异常时回滚 worktree 文件，并终止本次任务登记的进程、释放端口；审查/CI/质量门失败默认保留成果供返工。强隔离仍由 Runner 容器或命令前缀提供（配置了才生效），本功能只做清理，不是 OS 沙箱；数据库、外部 API 与系统其他目录的副作用不在回滚范围。') }}</span>
                </label>
                <div v-if="txSandboxDraft.enabled" style="margin-top: 8px;">
                  <label>{{ it('回滚触发条件') }}</label>
                  <NSelect v-model:value="txSandboxDraft.rollback_on" multiple
                           :options="txRollbackOptions"
                           :placeholder="it('选择需要自动回滚的任务结局')" />
                </div>
              </div>

              <div class="group-card" style="margin-bottom: 12px; padding: 12px;">
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom: 8px;">
                  <div style="font-size: 13px; font-weight: 600; color: var(--text);">
                    <i class="ms sm">extension</i> {{ it('外部 Harness 注册表') }}
                  </div>
                  <div style="display:flex; align-items:center; gap:6px;">
                    <NButton size="tiny" quaternary type="primary" :loading="harnessDetecting"
                             @click="detectHarnessPresets">
                      <i class="ms sm">search</i> {{ it('检测本机 CLI') }}
                    </NButton>
                    <NButton size="tiny" quaternary type="primary" @click="toggleHarnessJsonMode">
                      {{ harnessJsonMode ? it('可视化编辑') : it('JSON 编辑') }}
                    </NButton>
                  </div>
                </div>
                <div class="hint" style="margin-bottom: 8px;">
                  {{ it('名称 → 启动契约。executable 必须是绝对路径；output=jsonl 时终结事件需为 {"type":"result","status":"completed|blocked|error","summary":"..."}。') }}
                </div>
                <template v-if="!harnessJsonMode">
                  <div v-if="harnessRows.length === 0" class="hint" style="margin-bottom: 8px;">
                    {{ it('尚未注册任何 Harness。点击「添加 Harness」填写启动契约，保存后即可在项目设置里选择 external。') }}
                  </div>
                  <div v-for="(h, i) in harnessRows" :key="h.id"
                       style="border:1px solid var(--line); border-radius:6px; margin-bottom:8px; background:var(--card);">
                    <div style="display:flex; align-items:center; gap:8px; padding:8px 10px; cursor:pointer;"
                         @click="h.expanded = !h.expanded">
                      <i class="ms sm" :style="{ transform: h.expanded ? 'rotate(180deg)' : 'none', transition: 'transform .15s' }">expand_more</i>
                      <span style="font-weight:600; font-size:12.5px; white-space:nowrap;">{{ h.name.trim() || it('未命名 Harness') }}</span>
                      <span class="hint" style="flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; margin:0;">
                        {{ h.executable.trim() || it('未设置可执行文件') }}
                      </span>
                      <NTag v-if="h.reports_usage" size="tiny" round :bordered="false" type="info">usage</NTag>
                      <NButton size="tiny" quaternary type="error" @click.stop="harnessRows.splice(i, 1)">{{ it('删除') }}</NButton>
                    </div>
                    <div v-show="h.expanded" style="padding:0 10px 10px;">
                      <div class="duo">
                        <div class="f1">
                          <label>{{ it('名称（字母/数字/下划线/连字符）') }}</label>
                          <NInput v-model:value="h.name" placeholder="local-coder" />
                        </div>
                        <div class="f2">
                          <label>{{ it('可执行文件（绝对路径）') }}</label>
                          <NInput v-model:value="h.executable" placeholder="/opt/coder/bin/coder 或 D:/tools/coder.exe" />
                        </div>
                      </div>
                      <label>{{ it('参数 argv（每行一个，按顺序传给可执行文件）') }}</label>
                      <NInput v-model:value="h.argsText" type="textarea" :rows="3"
                              :placeholder="it('每行一个参数，例如：') + '\nrun\n--output\njsonl'" />
                      <div class="duo">
                        <div class="f1">
                          <label>{{ it('输入方式') }}</label>
                          <NSelect v-model:value="h.input" :options="harnessInputOptions" />
                        </div>
                        <div class="f2">
                          <label>{{ it('输出格式') }}</label>
                          <NSelect v-model:value="h.output" :options="harnessOutputOptions" />
                        </div>
                        <div class="f1">
                          <label>{{ it('超时（秒，1~86400）') }}</label>
                          <NInputNumber v-model:value="h.timeout_seconds" :min="1" :max="86400" />
                        </div>
                      </div>
                      <div class="duo">
                        <div class="f1">
                          <label>{{ it('模型身份（开启审查时必填）') }}</label>
                          <NInput v-model:value="h.model_identity" placeholder="claude-sonnet-4-5" />
                        </div>
                        <div class="f2" style="display:flex; align-items:flex-end;">
                          <label class="checkline" style="margin:0;">
                            <NSwitch size="small" v-model:value="h.reports_usage" />
                            <span style="font-size:12px">{{ it('终结事件报告可信用量（硬预算必需）') }}</span>
                          </label>
                        </div>
                      </div>
                    </div>
                  </div>
                  <div style="display:flex; justify-content:space-between; align-items:center;">
                    <NButton size="small" @click="addHarnessRow">{{ it('+ 添加 Harness') }}</NButton>
                    <NButton size="small" type="primary" :loading="harnessSaving"
                             @click="saveHarnessRegistry">{{ it('保存 Harness 注册表') }}</NButton>
                  </div>
                </template>
                <template v-else>
                  <NInput v-model:value="harnessDraft" type="textarea" :rows="8"
                          :placeholder="harnessExample" />
                  <div style="display:flex; justify-content:flex-end; margin-top:8px;">
                    <NButton size="small" type="primary" :loading="harnessSaving"
                             @click="saveHarnessRegistry">{{ it('保存 Harness 注册表') }}</NButton>
                  </div>
                </template>
              </div>

              <div class="group-card" style="padding: 12px;">
                <div style="font-size: 13px; font-weight: 600; margin-bottom: 8px; color: var(--text);">
                  <i class="ms sm">terminal</i> {{ it('Agent 子进程环境变量与 PATH 引导') }}
                </div>
                <label style="font-size: 12px; color: var(--dim); margin-bottom: 4px; display: block;">{{ it('自定义环境变量（代理 / 国内镜像，每行 KEY=VALUE）') }}</label>
                <NInput v-model:value="envDraft" type="textarea" :rows="3"
                        :placeholder="it('每行一个 KEY=VALUE（也接受 KEY: VALUE），例如：') + '\nGOPROXY=https://goproxy.cn,direct\nHTTP_PROXY=http://127.0.0.1:7890'" />
                <div class="hint tool-foot" style="margin-top: 6px;">
                  {{ it('注入 run_command 子进程：国内网络拉依赖失败时配 GOPROXY、npm registry（HTTP_PROXY）、PIP_INDEX_URL 即可；不允许覆盖 PATH/SYSTEMROOT 等系统变量。') }}
                </div>
                <label class="cmd-chip" style="margin-top: 6px;" :title="it('写入前备份旧值到日志，只增不删，可手动改回')">
                  <NSwitch size="small" v-model:value="pathAutofix" />
                  <span class="cmd-name">{{ it('任务启动时自动把缺失的工具目录写入用户 PATH') }}</span>
                </label>
                <div class="hint tool-foot" style="margin-top: 6px;">
                  {{ it('启动任务时扫描 node/npm/go/java 等常用命令：不在 PATH 的自动注入 Agent 会话并写进提示词；开启后还会把缺失目录持久写入用户 PATH。') }}
                </div>
              </div>
            </div>

            <!-- 统一底栏保存按钮 -->
            <div class="sfoot" style="margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--line);">
              <NButton type="primary" :loading="toolsSaving" @click="saveTools">{{ it('保存工具与权限') }}</NButton>
            </div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'mirrors'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">sync_alt</i> {{ it('镜像源管理与测速选源') }}</template>
      <div class="mirror-ops">
        <NButton size="small" :loading="mirrorTesting" @click="testMirrors()">{{ it('测速全部源') }}</NButton>
        <NButton size="small" type="primary" :loading="mirrorApplying" @click="applyMirrors">
          {{ it('应用最快源到环境变量') }}</NButton>
        <span class="hint" v-if="mirrorTestedAt">{{ it('上次测速：') }}{{ mirrorTestedAtText }}</span>
        <span class="hint" v-else>{{ it('尚未测速（Agent 会按内置默认顺序下载）') }}</span>
      </div>
      <div class="hint tool-foot">
        {{ it('测速结果为绕过系统代理的 HTTP 首包响应时延，仅用于比较直连延迟；结果保存至') }}
        {{ it('mirror_speeds.json，Agent 的 env-setup 技能会自动带上「最快源优先」清单。') }}
        {{ it('「应用最快源」把代理类（GOPROXY / pip index / npm registry）的冠军写进上方环境变量。') }}
      </div>

      <div v-for="cat in mirrorCategories" :key="cat.key" class="mcat">
        <div class="mcat-head">
          <span class="mcat-name">{{ cat.label }}</span>
          <NTag size="tiny" :bordered="false" :type="cat.kind === 'proxy' ? 'info' : 'default'">
            <template v-if="cat.kind === 'proxy'"><i class="ms sm">arrow_forward</i> {{ it('可应用') }} {{ cat.env_var }}</template>
            <template v-else>{{ it('下载源') }}</template></NTag>
          <NButton size="tiny" quaternary :loading="mirrorTestingCat === cat.key"
                   :disabled="mirrorTesting" @click="testMirrors(cat.key)">{{ it('只测这类') }}</NButton>
        </div>
        <div v-for="row in mirrorRows(cat.key)" :key="row.url" class="mrow">
          <NSwitch size="small" :value="mirrorEnabled(row.url)"
                   @update:value="(v: boolean) => toggleMirror(row.url, v)" />
          <span class="murl">{{ row.url }}</span>
          <NTag v-if="row.builtin" size="tiny" :bordered="false">{{ it('内置') }}·{{ row.label }}</NTag>
          <NTag v-else size="tiny" :bordered="false" type="success">{{ it('自定义') }}</NTag>
          <NTag size="tiny" :bordered="false" :type="latencyTag(row.url).type">
            {{ latencyTag(row.url).text }}</NTag>
          <NButton v-if="!row.builtin" size="tiny" quaternary type="error"
                   @click="removeCustom(cat.key, row.url)">{{ it('删除') }}</NButton>
        </div>
      </div>

      <div class="madd">
        <NSelect v-model:value="addCat" size="small" :options="catOptions" class="madd-cat" />
        <NInput v-model:value="addUrl" size="small" class="madd-url"
                :placeholder="it('要添加的镜像 URL（http(s)://，需可直接访问；测速时会一并探测）')"
                @keyup.enter="addCustom" />
        <NButton size="small" @click="addCustom">{{ it('添加镜像源') }}</NButton>
      </div>
      <div class="hint tool-foot">
        {{ it('添加/禁用需点下方「保存镜像源配置」生效；禁用的源不参与测速、也不会推荐给 Agent；') }}
        {{ it('自定义源若是内网镜像通常最快，测速后自动成为首选。') }}
      </div>

      <div class="sfoot">
        <NButton type="primary" :loading="mirrorsSaving" :disabled="!mirrorsDirty"
                 @click="saveMirrors">{{ it('保存镜像源配置') }}</NButton>
      </div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'egress'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">lan</i> {{ it('出网白名单') }}</template>
      <div class="frow">
        <div class="f2"><label>{{ it('模式') }}</label>
          <NSelect v-model:value="draft.egress_mode" :options="[
            { label: it('allowlist — 只允许白名单主机（默认）'), value: 'allowlist' },
            { label: it('off — 全部放行（仅排障用）'), value: 'off' },
          ]" />
        </div>
        <div class="f1"><label>{{ it('拒绝时写审计') }}</label>
          <div style="display:flex;align-items:center;gap:8px">
            <NSwitch v-model:value="draft.egress_audit" />
            <span class="hint">logs/audit.jsonl · action=egress.deny</span>
          </div>
        </div>
      </div>
      <div class="frow">
        <div class="f1"><label>{{ it('额外放行主机（extra_hosts）') }}</label>
          <NDynamicTags v-model:value="draft.egress_extra" :max="30"
                        :placeholder="it('api.example.com（可带 :端口；*.example.com 含子域）')" />
          <div class="hint tool-foot">
            {{ it('模型 / Issue / 镜像 / 更新源主机按各自配置自动放行，无需在此重复；') }}
            {{ it('网页抓取要访问的文档站需在此添加。回环地址始终放行；Agent 子进程') }}
            {{ it('（npm / pip / git）的出网不在应用层拦截范围。') }}
          </div>
        </div>
      </div>
      <div class="hint tool-foot">
        {{ it('已推导白名单') }}（{{ (egressStatus?.derived_hosts || []).length }} {{ it('个') }}）：
        {{ (egressStatus?.derived_hosts || []).join('、') || it('（无）') }}
      </div>
      <div v-if="egressStatus" class="hint tool-foot">
        {{ it('运行计数：放行') }} {{ egressStatus.allowed }} {{ it('次 / 拒绝') }} {{ egressStatus.denied }} {{ it('次') }}
        <template v-if="egressStatus.last_denied.length">
          {{ it('；最近拒绝：') }}{{ egressStatus.last_denied.map(d => `${d.host}（${d.purpose}，${d.ts}）`).join('；') }}
        </template>
        <template v-if="egressStatus.runtime_hosts.length">
          {{ it('；运行时放行（更新包 CDN）：') }}{{ egressStatus.runtime_hosts.map(h => h.host).join('、') }}
        </template>
      </div>
      <div class="sfoot">
        <NButton type="primary" :loading="egressSaving" @click="saveEgress">{{ it('保存出网白名单') }}</NButton>
      </div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'backup'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">archive</i> {{ it('存储目标') }}</template>
            <div class="hint tool-foot">
              {{ it('配置备份与项目任务归档共用这些目标；local 为内置本地目标（配置目录 backups/），无需声明。') }}
              {{ it('密钥留空 = 保持不变。') }}
            </div>
            <div v-for="(t, i) in targetsDraft" :key="i" class="trow">
              <div class="frow">
                <div class="f1"><label>{{ it('目标名') }}</label>
                  <NInput v-model:value="t.name" :placeholder="it('如 my-s3 / my-webdav / my-local')" /></div>
                <div class="f1"><label>{{ it('类型') }}</label>
                  <NSelect v-model:value="t.type" :options="[
                    { label: it('本地目录 (local)'), value: 'local' },
                    { label: 'WebDAV', value: 'webdav' },
                    { label: it('S3 兼容'), value: 's3' },
                  ]" /></div>
                <div class="f0" style="display:flex;flex-direction:row;align-items:flex-end;padding-bottom:6px;gap:6px">
                  <NButton size="small" :loading="probeSaving" @click="testTarget(i)">{{ it('测试') }}</NButton>
                  <NButton size="small" quaternary type="error" @click="removeTarget(i)">{{ it('删除') }}</NButton></div>
              </div>
              <div v-if="t.type === 'local'" class="frow">
                <div class="f1"><label>{{ it('目录（留空 = backups）') }}</label>
                  <NInput v-model:value="t.dir" /></div>
              </div>
              <div v-else-if="t.type === 'webdav'" class="frow">
                <div class="f2"><label>{{ it('WebDAV 目录 URL') }}</label>
                  <NInput v-model:value="t.url" placeholder="https://dav.example.com/orcsy/" /></div>
                <div class="f1"><label>{{ it('用户名（留空 = 匿名）') }}</label>
                  <NInput v-model:value="t.username" /></div>
                <div class="f1"><label>{{ it('密码（留空 = 保持不变）') }}</label>
                  <NInput v-model:value="t.password" type="password" show-password-on="click"
                          :placeholder="t.password_masked ? tFmt('已配置：{p0}（留空保持不变）', { p0: t.password_masked }) : ''" /></div>
              </div>
              <template v-else>
                <div class="frow">
                  <div class="f2"><label>{{ it('Endpoint（空 = AWS）') }}</label>
                    <NInput v-model:value="t.endpoint" placeholder="https://s3.example.com" /></div>
                  <div class="f1"><label>{{ it('Bucket') }}</label>
                    <NInput v-model:value="t.bucket" /></div>
                  <div class="f1"><label>{{ it('Region') }}</label>
                    <NInput v-model:value="t.region" placeholder="us-east-1" /></div>
                </div>
                <div class="frow">
                  <div class="f1"><label>{{ it('Access Key（留空 = 保持不变）') }}</label>
                    <NInput v-model:value="t.access_key"
                            :placeholder="t.access_key_masked ? tFmt('已配置：{p0}（留空保持不变）', { p0: t.access_key_masked }) : ''" /></div>
                  <div class="f1"><label>{{ it('Secret Key（留空 = 保持不变）') }}</label>
                    <NInput v-model:value="t.secret_key" type="password" show-password-on="click"
                            :placeholder="t.secret_key_masked ? tFmt('已配置：{p0}（留空保持不变）', { p0: t.secret_key_masked }) : ''" /></div>
                  <div class="f1"><label>{{ it('Session Token（可选）') }}</label>
                    <NInput v-model:value="t.session_token"
                            :placeholder="t.session_token_masked ? tFmt('已配置：{p0}（留空保持不变）', { p0: t.session_token_masked }) : ''" /></div>
                </div>
              </template>
            </div>
            <div class="sfoot">
              <NButton size="small" @click="addTarget">{{ it('添加目标') }}</NButton>
            </div>
          </NCard>

          <NCard size="small" class="scard" style="margin-top:12px">
            <template #header><i class="ms">backup</i> {{ it('配置备份 & 项目归档') }}</template>
            <div class="frow">
              <div class="f1">
                <label class="checkline"><NSwitch v-model:value="backupDraft.backup_enabled" />
                  {{ it('启用配置备份') }}</label>
                <label>{{ it('备份目标') }}</label>
                <NSelect v-model:value="backupDraft.backup_target" :options="targetOptions" />
                <label style="margin-top:8px">{{ it('保留份数') }}</label>
                <NInputNumber v-model:value="backupDraft.backup_keep" :min="1" :max="100" />
                <label class="checkline" style="margin-top:8px">
                  <NSwitch v-model:value="backupDraft.backup_schedule_enabled" />
                  {{ it('定时自动备份') }}</label>
                <template v-if="backupDraft.backup_schedule_enabled">
                  <div style="display:flex;gap:8px">
                    <div style="flex:1;display:flex;flex-direction:column;gap:4px">
                      <label>{{ it('间隔数值') }}</label>
                      <NInputNumber v-model:value="backupDraft.backup_schedule_interval" :min="1" :max="1000" style="width:100%" />
                    </div>
                    <div style="flex:1;display:flex;flex-direction:column;gap:4px">
                      <label>{{ it('间隔单位') }}</label>
                      <NSelect v-model:value="backupDraft.backup_schedule_unit" :options="[
                        { label: it('小时'), value: 'hours' },
                        { label: it('天'), value: 'days' },
                        { label: it('周'), value: 'weeks' },
                        { label: it('月'), value: 'months' },
                      ]" style="width:100%" />
                    </div>
                  </div>
                </template>
              </div>
              <div class="f1">
                <label class="checkline"><NSwitch v-model:value="backupDraft.archive_enabled" />
                  {{ it('启用项目归档') }}</label>
                <label>{{ it('归档目标') }}</label>
                <NSelect v-model:value="backupDraft.archive_target" :options="targetOptions" />
                <label class="checkline" style="margin-top:8px">
                  <NSwitch v-model:value="backupDraft.archive_include_runs" />
                  {{ it('附带 runs 运行台账') }}</label>
                <label>{{ it('保留份数') }}</label>
                <NInputNumber v-model:value="backupDraft.archive_keep" :min="1" :max="100" />
              </div>
            </div>
            <div class="sfoot">
              <NButton type="primary" :loading="backupSaving" @click="saveBackup">{{ it('保存备份与归档设置') }}</NButton>
              <NButton :loading="backupNowSaving" @click="backupNow">{{ it('立即备份') }}</NButton>
              <NSelect v-model:value="archiveProject" :options="archiveProjectOptions"
                       style="width:200px" :placeholder="it('选择要归档的项目')" />
              <NButton :loading="archiveNowSaving" @click="archiveNow">{{ it('立即归档') }}</NButton>
            </div>
          </NCard>
        </div>
        <div v-if="settingsSection === 'app'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">settings</i> {{ it('应用') }}</template>
      <label class="checkline" :title="autostartSupported ? '' : it('当前系统不支持开机自启动（仅 Windows 安装版支持）')">
        <NSwitch :value="store.state.app_autostart.enabled" :disabled="!autostartSupported"
                 @update:value="toggleAutostart" />
        {{ autostartSupported ? it('开机自动启动（写入当前用户注册表）') : it('开机自动启动（仅 Windows 安装版支持）') }}
      </label>
      <div v-if="!autostartSupported" class="hint" style="margin:6px 0 10px 26px; line-height:1.6;">
        {{ it('当前系统不支持开机自启动；Linux 可用 systemd 服务，Docker 可用 restart 策略。') }}
      </div>
      <label class="checkline" style="margin-top:10px">
        <NSwitch v-model:value="updDraft.auto_check" />
        {{ it('启动时自动检查更新（Gitee / GitHub Release 源）') }}
      </label>
      <div class="frow" style="margin-top:10px">
        <div class="f1"><label>{{ it('更新通道') }}</label>
          <NSelect v-model:value="updDraft.channel" :options="[
            { label: it('latest（尝鲜：最高版本）'), value: 'latest' },
            { label: it('stable（稳定：Release 说明标注「发布通道：stable」）'), value: 'stable' },
          ]" />
        </div>
      </div>
      <div class="frow">
        <div class="f2"><label>{{ it('更新源仓库 URL（Gitee / GitHub，Release 附件放安装包）') }}</label>
          <NInput v-model:value="updDraft.repo" placeholder="https://gitee.com/xxx/orcsy 或 https://github.com/xxx/orcsy" /></div>
        <div class="f1"><label>{{ it('访问 token（私有仓库用）') }}</label>
          <NInput v-model:value="updDraft.token" type="password" show-password-on="click"
                  :placeholder="updTokenConfigured
                    ? tFmt('已配置：{p0}（留空保持不变）', { p0: updTokenMasked }) : it('可选')"
                  @update:value="updTokenTouched = true" /></div>
      </div>
      <div class="sfoot">
        <NButton :loading="updSaving" @click="saveUpdate">{{ it('保存更新配置') }}</NButton>
        <NButton :loading="updChecking" @click="checkUpdateNow">{{ it('检查更新') }}</NButton>
      </div>
      <div class="pkg-block">
        <div class="pkg-row">
          <div class="f2">
            <label>{{ it('手动导入本地安装包（orcsy-update-*.zip；同版本覆盖、升/降级均可）') }}</label>
            <NInput :value="localPkg" readonly :placeholder="it('尚未选择更新包文件')" />
          </div>
          <div class="f0 pkg-btns">
            <NButton @click="pickPackage">{{ it('选择安装包…') }}</NButton>
            <NButton type="primary" :loading="pkgInstalling" :disabled="!localPkg"
                     @click="installPackage">{{ it('安装更新包') }}</NButton>
          </div>
        </div>
        <div v-if="localPkg" class="pkg-meta">
          <NTag size="small" :bordered="false" :type="pkgTag.type">{{ pkgTag.text }}</NTag>
          <span class="hint">{{ pkgName }} · {{ it('安装全程静默无 UAC，完成后页面自动刷新；') }}
            {{ it('出错自动打开安装日志，无错误则不打开') }}</span>
        </div>
      </div>
          </NCard>
          <NCard size="small" class="scard" style="margin-top:14px">
            <template #header><i class="ms">lock</i> {{ it('看板访问密码') }}</template>
      <div class="frow">
        <div class="f1"><label>{{ it('看板登录密码（非空时访问页面/API 均需先登录，保存后立即生效）') }}</label>
          <NInput :value="authPwd" type="password" show-password-on="click"
                  :placeholder="store.state.web_cfg.auth_enabled
                    ? it('已设置，留空保持不变') : it('未设置（免登录；外网部署务必设置）')"
                  @update:value="onPwdInput" /></div>
        <div class="f0 pwd-btns">
          <NButton v-if="store.state.web_cfg.auth_enabled" size="small" quaternary
                   type="error" :disabled="authPwdClear" @click="clearAuthPwd">{{ it('清除密码（关闭鉴权）') }}</NButton>
        </div>
      </div>
      <div class="hint pwd-hint" v-if="authPwdClear">
        {{ it('将在保存后关闭登录鉴权（任何能访问该端口的人都可操作看板）；在上方重新输入密码可取消。') }}
      </div>
      <div class="hint pwd-hint" v-else-if="authPwdTouched">
        {{ it('将在保存后启用/更新登录密码，所有已登录会话立即失效，需用新密码重新登录。') }}
      </div>
      <div class="hint pwd-hint" v-else>
        {{ it('与调度/端口/日志保留解耦：此处的保存只提交密码改动。建议外网部署时设置强密码。') }}
      </div>
      <div class="sfoot"><NButton type="primary" @click="saveAuthPwd">{{ it('保存访问密码') }}</NButton></div>
          </NCard>
          <NCard size="small" class="scard" style="margin-top:14px">
            <template #header><i class="ms">lan</i> {{ it('网络与反向代理') }}</template>
      <div class="frow">
        <div class="f1"><label>{{ it('CORS 允许来源（逗号分隔，* = 允许全部）') }}</label>
          <NInput v-model:value="draft.web_cors" size="small" placeholder="*" /></div>
        <div class="f1"><label>{{ it('信任的反向代理 IP/CIDR（逗号分隔；只有来自这些地址的转发头才被采信）') }}</label>
          <NInput v-model:value="draft.web_trusted" size="small" placeholder="127.0.0.1, ::1" /></div>
      </div>
      <div class="frow">
        <div class="f2"><label>{{ it('对外公网地址（手机连接向导展示用，如 https://orcsy.example.com）') }}</label>
          <NInput v-model:value="draft.web_public_url" size="small" placeholder="https://orcsy.example.com" /></div>
      </div>
      <label class="checkline">
        <NSwitch v-model:value="draft.web_open_browser" />
        {{ it('启动时自动打开浏览器') }}
      </label>
      <div class="hint">
        {{ it('反代/穿透部署时填写：信任代理链用于解析真实客户端 IP（登录限速锚点）；公网地址用于「手机连接」二维码与向导展示。直连部署保持默认即可。') }}
      </div>
      <div class="sfoot"><NButton type="primary" :loading="webSaving" @click="saveWebSettings">{{ it('保存网络与反向代理设置') }}</NButton></div>
          </NCard>
        </div>
      </section>
    </div>
  </div>
    <NModal v-model:show="harnessPickVisible" preset="card"
            style="width: 560px; max-width: 92vw;"
            :title="it('选择要添加的外部 CLI')">
      <div class="hint" style="margin-bottom: 10px;">
        {{ it('检测到多个本机 CLI。勾选需要注册的项目，确认后会填入表单（尚未保存）。') }}
      </div>
      <div v-for="row in harnessPickRows" :key="row.preset.name"
           style="border:1px solid var(--line); border-radius:6px; padding:10px; margin-bottom:8px;">
        <label class="checkline" style="margin:0;">
          <NCheckbox v-model:checked="row.selected" />
          <span style="font-weight:600;">{{ row.preset.label }}</span>
          <NTag size="tiny" round type="info">{{ row.preset.version }}</NTag>
        </label>
        <div class="hint" style="margin-top:4px;">{{ row.preset.notes }}</div>
      </div>
      <template #footer>
        <div style="display:flex; justify-content:flex-end; gap:8px;">
          <NButton size="small" @click="harnessPickVisible = false">{{ it('取消') }}</NButton>
          <NButton size="small" type="primary" @click="confirmHarnessPick">{{ it('添加选中项') }}</NButton>
        </div>
      </template>
    </NModal>
</template>
<style scoped>
.settings { padding: 0 20px; display: flex; flex-direction: column; gap: 14px; }
@media (max-width: 768px) { .settings { padding: 0 24px; } }
.settings-search { display: flex; flex-direction: column; gap: 3px;
  width: 100%; padding: 9px 12px; border: 1px solid var(--line);
  border-radius: 10px; background: var(--card); }
.settings-search :deep(.n-auto-complete) { width: 100%; max-width: none; }
.settings-search .hint { padding-left: 2px; }
.setting-search-hit { border-radius: 8px; animation: setting-search-pulse 2.6s ease; }
@keyframes setting-search-pulse {
  0%, 100% { box-shadow: 0 0 0 0 rgba(91, 140, 255, 0); background: transparent; }
  10%, 60% { box-shadow: 0 0 0 3px rgba(91, 140, 255, 0.55); background: rgba(91, 140, 255, 0.08); }
}
/* 工具区四大分类段式 Tab：4 个长标签+计数徽标在窄屏放不下——
   允许胶囊换行成两行两列，避免第三个/第四个标签被截断 */
.tools-tabs :deep(.n-tabs-rail) { flex-wrap: wrap; }
.tools-tabs :deep(.n-tabs-tab-wrapper) { min-width: 46%; }
.tools-tabs :deep(.n-tabs-tab) { justify-content: center; width: 100%; }
/* 左手风琴分区 + 右内容区：窄屏自动竖排 */
.mobile-menu { display: none; }
.layout { display: grid; grid-template-columns: 240px minmax(0, 1fr); gap: 14px; align-items: start; }
@media (max-width: 860px) {
  .layout { grid-template-columns: 1fr; }
  .menu { display: none; }
  /* 工具/命令分组：标题说明占满整行，操作区换到下一行，避免标签与开关
     挤在右列把说明压成竖条 */
  .group-header { align-items: flex-start; }
  .group-title-wrap { flex: 1 0 100%; }
  .group-ops { width: 100%; justify-content: flex-start; flex-wrap: wrap; }
  /* 四个工具分类 Tab 横排放不下带计数的长标签：窄屏一项一行 */
  .tools-tabs :deep(.n-tabs-tab-wrapper) { min-width: 100%; }
  .tools-tabs :deep(.n-tabs-tab) { justify-content: flex-start; white-space: normal; }
  .tools-tabs :deep(.n-tabs-tab__label) { white-space: normal; }
  /* 命令白名单操作行：按钮与过滤框换行，输入框占满整行 */
  .cmd-actions { width: 100%; flex-wrap: wrap; }
  .cmd-actions .cmd-search { width: 100%; }
  .mobile-menu { display: flex; flex-direction: column; gap: 8px;
    border: 1px solid var(--line); border-radius: 10px; padding: 10px;
    background: var(--card); }
  .mchips { display: flex; gap: 6px; overflow-x: auto; padding-bottom: 2px; }
  .mchip { flex: none; border: 1px solid var(--line); border-radius: 999px;
    padding: 6px 12px; background: none; color: var(--dim); font: inherit;
    font-size: 12.5px; white-space: nowrap; cursor: pointer; }
  .mchip.active { border-color: var(--acc, #5b8cff);
    color: var(--acc, #5b8cff); background: rgba(91, 140, 255, 0.12); }
}
.menu { position: sticky; top: 14px; border: 1px solid var(--line);
  border-radius: 10px; padding: 6px; background: var(--card); }
.mgroup + .mgroup { border-top: 1px solid var(--line); }
.mgroup-head { width: 100%; display: flex; align-items: center; gap: 8px;
  padding: 10px 8px; border: 0; border-radius: 6px; background: none;
  color: var(--text); font: inherit; font-size: 13.5px; font-weight: 600;
  text-align: left; cursor: pointer; }
.mgroup-head:hover { background: rgba(128, 140, 180, 0.12); }
.mgroup-head.open { color: var(--acc, #5b8cff); }
.mgroup-head .ms { font-size: 18px; }
.mgroup-label { flex: 1; }
.mchev { color: var(--faint); font-size: 18px; }
.mchildren { display: flex; flex-direction: column; gap: 2px;
  padding: 0 4px 6px 20px; }
.mchild { display: flex; align-items: center; gap: 7px; width: 100%;
  padding: 7px 8px; border: 0; border-radius: 6px; background: none;
  color: var(--dim); font: inherit; font-size: 12.8px; text-align: left;
  cursor: pointer; }
.mchild:hover { background: rgba(128, 140, 180, 0.12); color: var(--text); }
.mchild.active { background: rgba(91, 140, 255, 0.14);
  color: var(--acc, #5b8cff); font-weight: 600; }
.mchild .ms { font-size: 16px; }
.content { min-width: 0; }
.content .scard { margin-bottom: 0; }
/* 卡片标题过长（如 Team Profiles）时换行，窄屏不撑破卡片 */
.content .scard :deep(.n-card-header__main) {
  flex-wrap: wrap; line-height: 1.35; word-break: break-word;
}
/* 窄屏防网格/弹性子项被长标题或输入框撑破 */
.layout, .layout > *, .mobile-menu, .mchips,
.content > div, .content .scard, .content .group-card,
.frow > div, .duo > div { min-width: 0; }
.modelspec { font-size: 12px; color: var(--dim); margin: -4px 0 8px; }
.hint { font-size: 12px; color: var(--faint); font-weight: 400; }
.frow { display: flex; gap: 10px; margin-bottom: 10px; }
.frow > div { display: flex; flex-direction: column; gap: 4px; }
.flabel { font-size: 12.5px; color: var(--dim); display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; }
.fsep { height: 1px; background: var(--line); margin: 14px 0; }
/* 告警规则表：桌面六列；窄屏改两列纵排（表头隐藏，控件补行内标签） */
.alert-legend { display: flex; flex-direction: column; gap: 2px; margin: 6px 0 2px;
  font-size: 12px; color: var(--faint); line-height: 1.5; }
.alert-legend b { color: var(--dim); font-weight: 600; }
.alert-rules { display: flex; flex-direction: column; gap: 6px; margin-top: 8px; }
.arow { display: grid; grid-template-columns: 1.3fr 56px 1.5fr 96px 110px 88px; gap: 8px; align-items: center; }
.arow > * { min-width: 0; }
.arhead { font-size: 12px; color: var(--faint); }
.aname { font-size: 13px; display: flex; flex-direction: column; gap: 2px; }
.adesc { font-size: 11.5px; color: var(--faint); line-height: 1.35; }
.arnum { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.arflabel { display: none; font-size: 11px; color: var(--faint); }
.aroff { font-size: 12px; color: var(--faint); padding-top: 2px; }
@media (max-width: 860px) {
  .arow { grid-template-columns: 1fr 1fr; align-items: start;
    border-top: 1px solid var(--line); padding-top: 8px; }
  .arow.arhead { display: none; }
  .aname { grid-column: 1 / -1; }
  .arflabel { display: block; }
}
.alert-log { display: flex; flex-direction: column; gap: 4px; margin-top: 6px; }
.alog { display: flex; gap: 10px; align-items: baseline; font-size: 12px; color: var(--dim); flex-wrap: wrap; }
.alog .atime { color: var(--faint); }
.aok { color: var(--success, #18a058); }
.abad { color: var(--error, #d03050); }
.pathline { display: flex; gap: 8px; align-items: center; }
.migbox { border: 1px solid var(--line); border-radius: 8px; padding: 10px 12px;
  margin-bottom: 10px; background: rgba(91, 140, 255, 0.06); }
.budget-today { border: 1px solid var(--line); border-radius: 8px; padding: 6px 10px;
  max-height: 220px; overflow: auto; margin-bottom: 8px; }
.budget-row { display: flex; gap: 14px; justify-content: space-between;
  font-size: 12.5px; padding: 4px 2px; border-bottom: 1px dashed var(--line); }
.budget-row:last-child { border-bottom: none; }
.budget-name { flex: 1; color: var(--text); overflow: hidden;
  text-overflow: ellipsis; white-space: nowrap; }
/* 模型单价表：模型下拉 + 币种下拉（同格并排）+ 输入/输出/缓存单价 + 删除，一行一个模型 */
.price-table { border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px;
  margin-bottom: 8px; display: flex; flex-direction: column; gap: 6px; }
.price-head { display: grid; grid-template-columns: 1fr 120px 120px 120px 30px;
  gap: 8px; align-items: center; font-size: 11.5px; color: var(--faint); padding: 0 2px; }
.price-row { display: grid; grid-template-columns: 1fr 120px 120px 120px 30px;
  gap: 8px; align-items: center; }
.price-model { display: flex; gap: 6px; align-items: center; min-width: 0; }
.price-model > :first-child { flex: 1; min-width: 0; }
.price-cur { width: 96px; flex: none; }
/* 汇率单独一行（不挤进限额行，避免四个字段把标签挤折行） */
.price-rate { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-top: 10px; }
.rate-src { width: 130px; flex: none; }
.price-rate > .n-input-number { width: 150px; }
@media (max-width: 768px) {
  .price-head { display: none; }
  .price-row { grid-template-columns: 1fr 1fr 1fr 30px; }
  .price-row > :first-child { grid-column: 1 / -1; }
  .price-row > :nth-child(2) { grid-column: 1 / 2; }
  .price-row > :nth-child(3) { grid-column: 2 / 3; }
  .price-row > :nth-child(4) { grid-column: 3 / 4; }
  .price-row > :nth-child(5) { grid-column: 4 / 5; }
}
.audit-list { border: 1px solid var(--line); border-radius: 8px; padding: 4px 10px;
  max-height: 460px; overflow: auto; }
.audit-row { display: flex; gap: 10px; align-items: center; font-size: 12px;
  padding: 5px 2px; border-bottom: 1px dashed var(--line); }
.audit-row:last-child { border-bottom: none; }
.audit-time { color: var(--faint); font-family: Consolas, monospace; flex: none; }
.audit-action { color: #6f9dff; font-family: Consolas, monospace; min-width: 130px; }
.audit-actor { color: var(--dim); min-width: 150px; }
.audit-target { flex: 1; color: var(--text); overflow: hidden;
  text-overflow: ellipsis; white-space: nowrap; }
.frow label, .checkline { font-size: 12.5px; color: var(--dim); }
.f1 { flex: 1; } .f14 { flex: 1.4; } .f2 { flex: 2; } .f0 { flex: none; }
.btnrow { display: flex; gap: 8px; }
.sfoot { display: flex; justify-content: flex-end; gap: 8px; }
.pkg-block { margin-top: 12px; border-top: 1px solid var(--line); padding-top: 12px; }
.pkg-row { display: flex; gap: 10px; align-items: flex-end; }
.pkg-row > div { display: flex; flex-direction: column; gap: 4px; }
.pkg-btns { flex-direction: row !important; gap: 8px; padding-bottom: 1px; }
.pkg-meta { display: flex; gap: 8px; align-items: center; margin-top: 8px; flex-wrap: wrap; }
.pwd-btns { align-self: flex-end; padding-bottom: 1px; }
.pwd-hint { margin: -4px 0 8px; }
.tools-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(420px, 1fr));
  gap: 6px 18px; margin-bottom: 8px; }
.subhead { display: block; font-size: 13px; font-weight: 600; color: var(--text);
  margin: 14px 0 8px; padding-top: 12px; border-top: 1px solid var(--line); }
/* 命令白名单：横向流式胶囊（开关+命令名），放不下自动换行 */
.cmds-flow { display: flex; flex-wrap: wrap; gap: 6px 14px; margin-bottom: 8px; }
.cmd-chip { display: inline-flex; align-items: center; gap: 6px;
  border: 1px solid var(--line); border-radius: 999px; padding: 3px 12px 3px 8px;
  background: var(--card); }
.cmd-name { font-family: Consolas, monospace; font-size: 12.5px; color: var(--text); }
.tool-line { align-items: baseline; }
.tool-name { font-family: Consolas, monospace; font-size: 12.5px; color: var(--text);
  flex: none; min-width: 92px; }
.tool-desc { flex: 1; min-width: 0; }
.tool-foot { margin-bottom: 10px; }
@media (max-width: 900px) { .tools-grid { grid-template-columns: 1fr; } }
.checkline { display: flex; gap: 10px; align-items: center; }
/* 纵排开关行（如审查配置的两个开关）：hint 折行后行间不贴死 */
.stack { margin-top: 12px; }
.stack .hint { flex: 1; min-width: 0; }
.prow { border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px; margin-bottom: 8px; }
.prow-head { display: flex; gap: 6px; align-items: center; }
.prow-meta { font-size: 12px; color: var(--dim); margin: 4px 0; word-break: break-all; }
.ops-row { display: flex; gap: 6px; }
.empty { color: var(--faint); font-size: 13px; text-align: center; padding: 18px 0; }
/* 镜像源管理：操作行 + 类别分组 + 源行（开关/URL/来源/延迟徽标） */
.mirror-ops { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; flex-wrap: wrap; }
.mcat { border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px; margin-bottom: 8px; }
.mcat-head { display: flex; gap: 8px; align-items: center; margin-bottom: 4px; }
.mcat-name { font-size: 13px; font-weight: 600; color: var(--text); }
.mrow { display: flex; gap: 8px; align-items: center; padding: 2px 0; }
.murl { font-family: Consolas, monospace; font-size: 12px; color: var(--dim);
  flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.madd { display: flex; gap: 8px; align-items: center; margin: 4px 0 8px; }
.madd-cat { width: 190px; flex: none; }
.madd-url { flex: 1; }

/* ---- Agent 工具与命令白名单三级分组样式 ---- */
.tab-content { padding-top: 4px; }
.group-card {
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--card);
  margin-bottom: 12px;
  overflow: hidden;
}
/* 卡片内容行（头部以外的直接子元素）与卡片边缘留出间距：
   头部自带 12px 内边距，正文行此前 0 内边距会贴死卡片左右边框 */
.group-card > div:not(.group-header) { padding: 4px 12px 10px; }
.group-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 8px 12px;
  background: rgba(128, 128, 128, 0.05);
  border-bottom: 1px solid var(--line);
  gap: 10px;
  flex-wrap: wrap;
}
.group-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
  min-width: 0;
  flex-wrap: wrap;
}
.group-icon {
  font-size: 15px;
}
.group-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--text);
}
.group-desc {
  font-size: 12px;
  color: var(--dim);
}
.group-ops {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.group-items-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(460px, 1fr));
  gap: 1px;
  background: var(--line);
}
.tool-card-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 8px 12px;
  background: var(--card);
}
.tool-card-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
.tool-card-right {
  flex: 1;
  min-width: 0;
  text-align: right;
}
/* 窄屏：工具行改上下排列，描述占满整行（否则 460px 网格 + 右侧窄列会把
   文字挤成一列字，行高被拉得很长） */
@media (max-width: 860px) {
  .group-items-grid { grid-template-columns: 1fr; }
  .tool-card-item { flex-direction: column; align-items: stretch; gap: 5px; }
  .tool-card-left { flex-wrap: wrap; }
  .tool-card-right { text-align: left; }
  .tool-card-right .tool-desc { display: block; line-height: 1.55; }
}
.risk-tag {
  font-size: 11px;
  padding: 0 4px;
}
.cmd-chips-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 12px;
}
.cmd-actions { display: flex; gap: 8px; align-items: center; }
.cmd-search { width: 220px; }
.cmd-chip-card {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 1px solid var(--line);
  border-radius: 6px;
  padding: 3px 10px;
  background: var(--bg);
  cursor: pointer;
  transition: all 0.2s ease;
}
.cmd-chip-card:hover {
  border-color: rgba(0, 128, 255, 0.4);
}
.cmd-chip-card.disabled-chip {
  opacity: 0.6;
  background: rgba(128, 128, 128, 0.05);
}
.cmd-chip-name {
  font-family: Consolas, monospace;
  font-size: 12px;
  color: var(--text);
}
@media (max-width: 900px) {
  .group-items-grid {
    grid-template-columns: 1fr;
  }
}
</style>
