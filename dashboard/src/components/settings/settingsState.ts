import { computed, nextTick, reactive, ref, shallowRef, watch } from 'vue'
import { api, type AppStateT, type AuditEntryT, type HarnessPresetT, type MirrorRowT, type ModelInfo } from '../../api'
import { beginRestartWait, openDirBrowser, refresh, settingsSection, store } from '../../store'
import { cmpVersion, fmtTokens, fmtVer } from '../../utils'
import { miIcon } from '../../mi'
import { tNow as it, tFmt } from '../../lang'
import { lookupTierCapability, recordModelTierCaps, tierHintText, tierSelectOptions, type ReasoningEffort, type TierCapability } from '../../modelTiers'
import ProviderHelp from '../ProviderHelp.vue'
import ProviderPermissionHelp from '../ProviderPermissionHelp.vue'

export const message = () => window.$message
// 本会话内从厂商模型列表拿到的档位能力（按 provider|base_url|model 缓存）
export const fetchedTierCaps = reactive<Record<string, TierCapability>>({})

export const secretStore = computed(() => store.state?.secret_store)
export const secretStoreLabel = computed(() => {
  const backend = secretStore.value?.backend
  if (backend === 'keyring') return it('OS 凭据库（Windows Credential Manager / macOS Keychain / Linux Secret Service）')
  if (backend === 'file') return it('0600 文件降级（headless/Docker）')
  if (backend === 'env') return it('环境变量注入（只读）')
  return it('未初始化')
})
export const runnerHealth = computed(() => store.state?.runner_health)
export const runnerHealthLabel = computed(() => {
  const h = runnerHealth.value
  if (!h || !h.configured) return it('本地模式（未配置独立 Runner）')
  if (h.available) return tFmt('可用（{p0}，{p1} ms）', { p0: h.label, p1: h.latency_ms })
  return tFmt('不可用：{p0}', { p0: h.error || it('连接失败') })
})
// Runner 模式下「项目代码留在 App 进程内执行」的策略：默认拒绝；显式放行等于绕过 Runner 隔离，标红提醒
export const appSideExecLabel = computed(() => runnerHealth.value?.app_side_exec === 'allowed'
  ? it('已放行（项目命令可在 App 进程内运行，绕过 Runner 隔离）')
  : it('已拒绝（后台开发服务、外部 Harness、CI 门禁等尚未迁移到 Runner 的路径不会在 App 内执行）'))

// ---- 功能分区：左侧「一级分类 → 子项」菜单，右侧只渲染当前分区（懒加载） ----
// key 与 settingsSection 联动（跨视图跳转定位，如看板「设置」按钮直达对应分区）
export interface SettingItem { key: string; label: string; icon: string; desc: string }
export interface SettingGroup { key: string; label: string; icon: string; items: SettingItem[] }

export const SETTING_GROUPS: SettingGroup[] = [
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

export const SECTION_GROUP: Record<string, string> = Object.fromEntries(
  SETTING_GROUPS.flatMap(g => g.items.map(it => [it.key, g.key])))
export const SECTION_LABEL: Record<string, string> = Object.fromEntries(
  SETTING_GROUPS.flatMap(g => g.items.map(it => [it.key, it.label])))
export const openGroups = reactive<Record<string, boolean>>({})

// ---- 设置页功能搜索：分区 + 常用开关/字段的统一索引 ----
// match 是页面里真实出现的 label/开关文案；跳转后按文案找 DOM 并高亮，
// 不依赖给每个控件手工加 id（设置项多且模板会调整）。
export interface SettingSearchItem {
  id: string
  section: string
  label: string
  match?: string
  aliases?: string
  desc?: string
  tab?: 'tools' | 'commands' | 'debug' | 'perms'
}

export const SETTING_SEARCH_OPTIONS: SettingSearchItem[] = [
  { id: 'llm-key', section: 'llm', label: 'API Key', match: 'API Key', aliases: 'key 密钥 凭据 鉴权' },
  { id: 'llm-model', section: 'llm', label: '模型 model', match: '模型 model', aliases: '模型名 大模型 provider 协议 协议 provider' },
  { id: 'llm-temperature', section: 'llm', label: '采样温度 temperature', match: '采样温度 temperature', aliases: 'temperature 温度 随机性' },
  { id: 'llm-max-output', section: 'llm', label: '最大输出 max_tokens', match: '最大输出 max_tokens', aliases: 'max_tokens 最大输出 输出长度' },
  { id: 'llm-base', section: 'llm', label: 'API 地址 base_url', match: 'API 地址 base_url', aliases: '接口 地址 代理' },
  { id: 'llm-context', section: 'llm', label: '上下文窗口', match: '上下文窗口 max_context_tokens', aliases: 'context 上下文长度' },
  { id: 'llm-timeout', section: 'llm', label: '请求超时', match: '请求超时', aliases: 'timeout 超时' },
  { id: 'llm-retry', section: 'llm', label: '厂商故障重试', match: '厂商故障重试次数', aliases: '重试 冷却 重试冷却时间 冷却时间 429 5xx retry cooldown retry_cooldown' },
  { id: 'llm-thinking', section: 'llm', label: '请求侧开启模型思考', match: '请求侧开启模型思考', aliases: 'thinking 思考 推理' },
  { id: 'llm-tier', section: 'llm', label: '模型推理档位', match: '模型推理档位', aliases: 'reasoning_effort effort tier 档位 推理强度' },
  { id: 'llm-protocol', section: 'llm', label: '工具调用协议', match: '工具调用协议', aliases: 'function calling tool_protocol' },
  { id: 'llm-extra', section: 'llm', label: '扩展请求体 extra_body', match: '扩展请求体 extra_body', aliases: 'extra_body 请求体' },
  { id: 'profiles-team', section: 'profiles', label: '多模型项目小组', match: '多模型项目小组', aliases: 'team profiles 角色预设 小组 预设名称 职能角色 职责简介 模型推理档位 单任务轮数上限 自动化测试脚本' },
  { id: 'profiles-prompt', section: 'profiles', label: '角色专属补充提示词', match: '角色专属补充提示词', aliases: 'prompt 提示词' },
  { id: 'review-enabled', section: 'review', label: '启用审查', match: '启用审查', aliases: 'review 审查开关' },
  { id: 'review-model', section: 'review', label: '审查模型', match: '审查模型 model', aliases: 'reviewer 审查大模型' },
  { id: 'review-security', section: 'review', label: '独立安全审查轮', match: '独立安全审查轮', aliases: '安全审查 密钥扫描 CVE' },
  { id: 'review-test', section: 'review', label: '审查可执行测试命令', match: '审查可执行测试命令', aliases: '测试命令 审查执行' },
  { id: 'review-squash', section: 'review', label: '返工通过后收敛提交', match: '返工通过后收敛提交', aliases: 'squash 合并提交' },
  { id: 'review-turns', section: 'review', label: '单次审查轮数上限', match: '单次审查轮数上限', aliases: 'max_turns 轮数' },
  { id: 'review-rounds', section: 'review', label: '返工审查轮数上限', match: '返工审查轮数上限', aliases: 'max_review_rounds 返工' },
  { id: 'review-evidence', section: 'review', label: '审查意见必须附验收标准与证据', match: '审查意见必须附验收标准与证据', aliases: 'evidence 证据 验收标准 降级 挑刺' },
  { id: 'review-rework-verify', section: 'review', label: '返工轮必须附测试/构建证据', match: '返工轮必须附测试/构建证据', aliases: 'rework 返工 测试 构建 证据 验证' },
  { id: 'review-repro', section: 'review', label: '复跑审查声称失败的测试', match: '复跑审查声称失败的测试', aliases: 'repro repro_command 复跑 复现 测试' },
  { id: 'review-security-fit', section: 'review', label: '安全审查阻断阈值', match: '安全审查阻断阈值', aliases: 'security_fail_on max_issues CVE 阻断 阈值' },
  { id: 'review-max-issues', section: 'review', label: '保留问题条数上限', match: '保留问题条数上限', aliases: 'max_issues 问题条数 条数上限' },
  { id: 'review-thinking', section: 'review', label: '请求侧开启模型思考（审查模型）', match: '请求侧开启模型思考（审查模型）', aliases: 'thinking 思考 推理 审查模型' },
  { id: 'review-tier', section: 'review', label: '模型推理档位 reasoning_effort', match: '模型推理档位 reasoning_effort', aliases: 'reasoning_effort effort tier 档位 推理强度' },
  { id: 'review-baseurl', section: 'review', label: '接口 base_url', match: '接口 base_url', aliases: 'base_url 接口 审查地址' },
  { id: 'review-protocol', section: 'review', label: '工具调用协议（留空继承全局）', match: '工具调用协议（留空继承全局）', aliases: 'tool_protocol 工具调用协议 function calling' },
  { id: 'review-key', section: 'review', label: '密钥 api_key', match: '密钥 api_key', aliases: 'api_key 密钥 审查密钥' },
  { id: 'comments-enabled', section: 'comments', label: '启用评论区 @Agent', match: '启用评论区', aliases: '评论 @成员 mention 启用评论区 @成员征求只读意见' },
  { id: 'comments-concurrency', section: 'comments', label: '评论 @Agent 并发上限', match: '全局在途 @Agent 运行数上限', aliases: '并发 评论 agent 单任务 每日 探索 轮数' },
  { id: 'comments-task-limits', section: 'comments', label: '单任务 @Agent 上限', match: '单任务并发 @Agent 数上限', aliases: '单任务并发 每日 探索轮数 上限 评论' },
  { id: 'comments-daily', section: 'comments', label: '单任务每日 @Agent 运行上限', match: '单任务每日 @Agent 运行上限', aliases: '每日 每天 上限 评论 agent' },
  { id: 'comments-turns', section: 'comments', label: '单次只读探索轮数上限', match: '单次只读探索轮数上限', aliases: '探索 轮数 只读 评论 agent' },
  { id: 'sched-interval', section: 'sched', label: '扫描间隔', match: '扫描间隔', aliases: 'interval 调度 扫描' },
  { id: 'sched-parallel', section: 'sched', label: '并行 Agent 数', match: '并行 Agent 数', aliases: 'parallel 并行' },
  { id: 'sched-port', section: 'sched', label: '看板端口', match: '看板端口', aliases: 'port 端口 看板' },
  { id: 'sched-log-retention', section: 'sched', label: '日志保留', match: '日志保留', aliases: 'log 日志 归档' },
  { id: 'sched-log-size', section: 'sched', label: '日志总占用上限', match: '日志总占用上限', aliases: 'log 大小 上限' },
  { id: 'sched-log-level', section: 'sched', label: '日志级别', match: '日志级别', aliases: 'log level 调试' },
  { id: 'sched-log-file', section: 'sched', label: '日志文件路径', match: '日志文件路径', aliases: 'log file 日志 路径 logs/orcsy.log' },
  { id: 'sched-task-approval', section: 'sched', label: '任务审批门', match: '未标注的任务执行前也需要人工审批', aliases: 'task approval 任务审批 审批门 requires_human_approval 审批超时 超时后' },
  { id: 'budget-enabled', section: 'budget', label: '启用预算硬闸', match: '启用预算硬闸', aliases: 'budget 预算 限额' },
  { id: 'budget-task-tokens', section: 'budget', label: '单任务 token 上限', match: '单任务 token 上限', aliases: 'token 预算 单任务' },
  { id: 'budget-project-tokens', section: 'budget', label: '项目当日 token 上限', match: '项目当日 token 上限', aliases: '每日 项目 预算' },
  { id: 'budget-cost', section: 'budget', label: '单任务成本上限', match: '单任务成本上限', aliases: '费用 成本 金额' },
  { id: 'budget-price', section: 'budget', label: '模型单价表', match: '模型单价表', aliases: '价格 单价 缓存价格' },
  { id: 'budget-rate', section: 'budget', label: '美元 → 人民币汇率', match: '美元 → 人民币汇率', aliases: '汇率 美元 人民币 exchange rate 自动更新' },
  { id: 'conc-max', section: 'conc', label: '最大并发请求数', match: '最大并发请求数', aliases: '并发 请求 429' },
  { id: 'conc-adaptive', section: 'conc', label: '自适应降速', match: '按 429 / Retry-After 自适应降速', aliases: '429 retry 限流' },
  { id: 'resilience-enabled', section: 'resilience', label: '启用失败熔断', match: '启用失败熔断', aliases: '熔断 失败 暂停' },
  { id: 'resilience-threshold', section: 'resilience', label: '连续失败阈值', match: '连续失败阈值', aliases: '失败率 阈值 窗口 样本数 统计窗口 窗口失败率阈值 最少样本数' },
  { id: 'resilience-window', section: 'resilience', label: '失败率统计窗口', match: '失败率统计窗口', aliases: '窗口失败率阈值 窗口最少样本数 失败率窗口 样本数 统计窗口 失败率' },
  { id: 'resilience-rate', section: 'resilience', label: '窗口失败率阈值', match: '窗口失败率阈值', aliases: '失败率 阈值 窗口 样本数 最少样本数' },
  { id: 'resilience-recover', section: 'resilience', label: '窗口结束后自动恢复', match: '窗口结束后自动恢复', aliases: '恢复 自动 熔断' },
  { id: 'risk-enabled', section: 'risk', label: '启用合入前风险审批', match: '启用合入前风险审批', aliases: '风险审批 合入 审批' },
  { id: 'risk-policy', section: 'risk', label: '风险策略（低/中/高）', match: '低风险策略', aliases: '低风险 中风险 高风险 低风险策略 中风险策略 高风险策略 策略' },
  { id: 'risk-quorum', section: 'risk', label: '高风险会签人数', match: '高风险会签人数', aliases: 'quorum 会签 人数' },
  { id: 'risk-callback', section: 'risk', label: '回调地址 callback_url', match: '回调地址 callback_url', aliases: 'callback 回调 webhook' },
  { id: 'risk-provider', section: 'risk', label: '外部审批 Provider', match: '外部审批 Provider（quorum 用）', aliases: 'provider 外部审批 会签 quorum' },
  { id: 'risk-approvers', section: 'risk', label: '审批人 email ↔ Provider 身份', match: '审批人 email ↔ Provider 身份', aliases: '审批人 approvers 会签 email gitlab github feishu dingtalk 允许审批的 email' },
  { id: 'risk-timeout', section: 'risk', label: '审批等待上限', match: '审批等待上限', aliases: 'timeout 超时 审批等待 轮询间隔 poll' },
  { id: 'risk-extra-paths', section: 'risk', label: '高风险路径 glob', match: '追加高风险路径 glob', aliases: '路径 glob 高风险 追加 extra_high_risk_paths' },
  { id: 'git-commit', section: 'git', label: '自动提交并合并', match: '任务完成后自动提交并合并回主分支', aliases: 'commit merge 自动提交' },
  { id: 'git-author', section: 'git', label: 'Agent 提交作者名', match: 'Agent 提交作者名', aliases: 'git author 提交身份 作者名' },
  { id: 'git-author-email', section: 'git', label: 'Agent 提交作者邮箱', match: 'Agent 提交作者邮箱', aliases: 'git author email 邮箱 提交身份' },
  { id: 'masking-enabled', section: 'masking', label: '启用脱敏', match: '启用脱敏', aliases: 'masking 脱敏 敏感信息' },
  { id: 'masking-rules', section: 'masking', label: '键值对增强规则', match: '键值对增强规则', aliases: '规则 脱敏 regex' },
  { id: 'masking-custom', section: 'masking', label: '自定义脱敏正则', match: '自定义脱敏正则', aliases: '正则 regex 脱敏' },
  { id: 'runlog-enabled', section: 'runlog', label: '启用运行台账', match: '启用运行台账', aliases: 'runlog 回放 台账' },
  { id: 'runlog-retention', section: 'runlog', label: '台账保留天数', match: '保留天数', aliases: 'runlog 清理 保留' },
  { id: 'runlog-dir', section: 'runlog', label: '台账目录', match: '台账目录', aliases: 'runlog 目录 存储' },
  { id: 'runlog-size', section: 'runlog', label: '台账总占用上限', match: '总占用上限', aliases: 'runlog 大小 上限 MB' },
  { id: 'tools-tab', section: 'tools', label: 'Agent 工具能力', match: 'Agent 工具能力', aliases: 'tools 工具开关', tab: 'tools' },
  { id: 'commands-tab', section: 'tools', label: '终端命令白名单', match: '终端命令白名单', aliases: 'command 命令 白名单', tab: 'commands' },
  { id: 'debug-tab', section: 'tools', label: '本地调试与浏览器', match: '本地调试与浏览器', aliases: 'debug 浏览器 调试 浏览器引擎 无头 headless 无头模式运行 主机白名单 dev_server 服务组主开关 浏览器组主开关 自定义浏览器路径 导航超时', tab: 'debug' },
  { id: 'perms-tab', section: 'tools', label: '权限模式与环境', match: '权限模式与环境', aliases: 'permission 权限 沙箱 权限模式 审批超时 环境变量', tab: 'perms' },
  { id: 'tools-perm-mode', section: 'tools', label: '访问权限模式', match: '访问权限模式（敏感操作是否挂起等待看板批准）', aliases: 'permission 权限模式 审批超时 挂起 等待批准 访问权限', tab: 'perms' },
  { id: 'tools-env', section: 'tools', label: '自定义环境变量', match: '自定义环境变量（代理 / 国内镜像，每行 KEY=VALUE）', aliases: '环境变量 env PATH 代理 镜像 KEY=VALUE 工具目录 用户 PATH 缺失工具目录', tab: 'perms' },
  { id: 'tools-lsp', section: 'tools', label: 'LSP 语义层', match: 'LSP 语义层', aliases: 'lsp 语言服务器 multilspy definition references symbols 代码语义', tab: 'perms' },
  { id: 'tools-win-sandbox', section: 'tools', label: 'Windows 原生沙箱', match: 'Windows 原生沙箱（SEC-06）', aliases: 'windows 沙箱 原生沙箱 appcontainer localuser SEC-06 隔离', tab: 'perms' },
  { id: 'tools-sandbox', section: 'tools', label: '最小权限执行层', match: '最小权限执行层', aliases: 'sandbox 沙箱 bwrap firejail 环境净化 命令前缀 环境变量', tab: 'perms' },
  { id: 'tools-codegraph', section: 'tools', label: '代码图谱', match: '代码图谱', aliases: 'code graph 索引', tab: 'perms' },
  { id: 'tools-replan', section: 'tools', label: '重规划', match: '重规划', aliases: 'replan 动态重规划 重规划次数 耗时触发倍数 计划快照', tab: 'perms' },
  { id: 'tools-oprisk', section: 'tools', label: '操作级风险分级', match: '启用操作级风险策略', aliases: 'operation policy 操作风险 风险策略 ask deny allow', tab: 'perms' },
  { id: 'tools-tx-sandbox', section: 'tools', label: '任务级事务沙盒', match: '任务级事务沙盒', aliases: 'transactional sandbox 事务 回滚 回滚触发条件 worktree 撤销', tab: 'perms' },
  { id: 'tools-harness', section: 'tools', label: '外部 Harness 注册表', match: '外部 Harness 注册表', aliases: 'harness 外部执行器 cli 编码执行器 可执行文件 参数 argv 输入方式 输出格式 模型身份 终结事件', tab: 'perms' },
  { id: 'backup-targets', section: 'backup', label: '存储目标', match: '存储目标', aliases: '备份目标 归档目标 WebDAV WebDAV 目录 URL S3 endpoint bucket Region Access Key Secret Key Session Token 目标名 类型 目录 用户名 密码' },
  { id: 'backup-config', section: 'backup', label: '配置备份 & 项目归档', match: '启用配置备份', aliases: '配置备份 自动备份 定时备份 定时自动备份 项目归档 归档 runs 运行台账 保留份数' },
  { id: 'backup-archive', section: 'backup', label: '启用项目归档', match: '启用项目归档', aliases: '项目归档 归档 附带 runs 运行台账 归档目标' },
  { id: 'backup-schedule', section: 'backup', label: '定时自动备份', match: '定时自动备份', aliases: '定时备份 自动备份 间隔 小时 天 周 月 调度 间隔数值 间隔单位' },
  { id: 'mirrors-tab', section: 'mirrors', label: '镜像源管理与测速', match: '镜像源管理与测速选源', aliases: 'mirror 镜像 测速' },
  { id: 'audit-filter', section: 'audit', label: '审计过滤', match: '动作过滤', aliases: '动作过滤 操作者过滤 action actor 审计过滤' },
  { id: 'egress-list', section: 'egress', label: '出网白名单', match: '出网白名单', aliases: 'egress 网络 白名单' },
  { id: 'egress-extra', section: 'egress', label: '额外放行主机', match: '额外放行主机（extra_hosts）', aliases: 'extra_hosts 额外放行 主机 白名单 egress' },
  { id: 'egress-audit', section: 'egress', label: '拒绝时写审计', match: '拒绝时写审计', aliases: '审计 forbid deny audit 模式 allowlist off' },
  { id: 'notify-sound', section: 'notify', label: '提示音', match: '提示音', aliases: 'sound 声音 提醒' },
  { id: 'notify-system', section: 'notify', label: '系统通知', match: '系统通知', aliases: 'notification 通知 托盘' },
  { id: 'alerts-enabled', section: 'alerts', label: '启用外部告警', match: '启用外部告警', aliases: 'alerts 外部告警 总开关 告警' },
  { id: 'alerts-email', section: 'alerts', label: '邮件告警', match: '邮件告警', aliases: 'email smtp smtp服务器 邮箱 通知 发件人 收件人 授权码 tls 校验 TLS 证书' },
  { id: 'alerts-smtp', section: 'alerts', label: 'SMTP 服务器', match: 'SMTP 服务器', aliases: 'smtp 服务器 端口 加密方式 发件人 收件人 授权码 邮箱' },
  { id: 'alerts-webhook', section: 'alerts', label: 'Webhook 告警', match: 'Webhook 告警', aliases: 'webhook 回调 机器人 钉钉 飞书 地址 签名密钥 tls 校验 TLS 证书' },
  { id: 'alerts-rules', section: 'alerts', label: '告警规则', match: '告警规则', aliases: '规则 冷却 重复 间隔' },
  { id: 'app-channel', section: 'app', label: '更新通道', match: '更新通道', aliases: 'channel stable latest 更新' },
  { id: 'app-autocheck', section: 'app', label: '自动检查更新', match: '自动检查更新', aliases: 'update 更新 检查' },
  { id: 'app-password', section: 'app', label: '看板访问密码', match: '看板访问密码', aliases: 'password 登录密码 看板登录密码 鉴权' },
  { id: 'app-autostart', section: 'app', label: '开机自启动', match: '开机自动启动', aliases: 'autostart 启动 开机 开机自动启动' },
  { id: 'app-update-repo', section: 'app', label: '更新源仓库 URL', match: '更新源仓库 URL', aliases: 'repo token 访问 token 更新源 仓库 URL gitee github' },
  { id: 'app-update-pkg', section: 'app', label: '手动导入本地安装包', match: '手动导入本地安装包', aliases: '安装包 zip 更新包 本地包 pkg 手动导入' },
  { id: 'app-network', section: 'app', label: '网络与反向代理', match: 'CORS 允许来源', aliases: '网络 反向代理 反代 CORS 可信代理 信任的反向代理 IP/CIDR 公网地址 对外公网地址 open_browser 启动浏览器 启动时自动打开浏览器' },
]

export const SETTING_SEARCH_INDEX: SettingSearchItem[] = [
  ...SETTING_GROUPS.flatMap(g => g.items.map(si => ({
    id: `section:${si.key}`, section: si.key, label: si.label, desc: si.desc,
  }))),
  ...SETTING_SEARCH_OPTIONS,
]
export const settingsSearch = ref<string>('')
export const settingsSearchOptions = computed(() => {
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
export const mobileGroup = ref(groupOfSection(settingsSection.value))
export const groupOptions = computed(() => SETTING_GROUPS.map(g => ({ label: it(g.label), value: g.key })))
export const mobileGroupItems = computed(() =>
  SETTING_GROUPS.find(g => g.key === mobileGroup.value)?.items || [])

watch(mobileGroup, (key) => {
  const group = SETTING_GROUPS.find(g => g.key === key)
  if (!group) return
  if (!group.items.some(it => it.key === settingsSection.value)) {
    settingsSection.value = group.items[0].key
  }
})

export function groupOfSection(key: string): string {
  return SECTION_GROUP[key] || SETTING_GROUPS[0].key
}

export function toggleGroup(key: string): void {
  const wasOpen = !!openGroups[key]
  for (const k of Object.keys(openGroups)) openGroups[k] = false
  if (!wasOpen) openGroups[key] = true
}

export function selectSection(key: string): void {
  settingsSection.value = key
  const g = groupOfSection(key)
  if (!openGroups[g]) {
    for (const k of Object.keys(openGroups)) openGroups[k] = false
    openGroups[g] = true
  }
}

export async function jumpToSetting(id: string): Promise<void> {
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
      'label, .flabel, .checkline, .group-card, .scard, .hint, .n-tabs-tab'))
      // 顶部配置场景预设横幅常驻所有分区，其标签文字会误中搜索关键词；排除它
      .filter(el => !el.closest('.profile-banner'))
    const hit = nodes
      .filter(el => (el.textContent || '').toLowerCase().includes(needle))
      .sort((a, b) => (a.textContent || '').length - (b.textContent || '').length)[0]
    if (hit) target = hit.closest<HTMLElement>(
      '.checkline, .frow, .group-card, .scard, .n-tabs-tab') || hit
  }
  if (!target) target = content.querySelector<HTMLElement>('.scard:not(.profile-banner)') || content
  // 命中折叠在「高级 / 专家设置」里的字段时，先自动展开再滚动高亮
  if (target.closest('.expert-zone') && !settingsExpertOpen.value) {
    settingsExpertOpen.value = true
    await nextTick()
    await new Promise<void>(resolve => requestAnimationFrame(() => resolve()))
  }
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
export const draft = reactive({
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
export const reviewDraft = reactive({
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
export const reviewKeyMasked = shallowRef('')
export const reviewKeyConfigured = shallowRef(false)
export const reviewKeyTouched = shallowRef(false)
export const reviewSaving = shallowRef(false)
export const reviewModelOptions = ref<ModelInfo[]>([])
export const reviewFetching = shallowRef(false)
// ---- 密钥/令牌三态（H2）：后端只回掩码，不回填明文。未触碰的字段保存时不带
//      对应的键（后端保持原值）；触碰过（含又清空）才上报，空串 = 显式清除 ----
export const apiKeyMasked = shallowRef('')
export const apiKeyConfigured = shallowRef(false)
export const apiKeyTouched = shallowRef(false)
export const updTokenMasked = shallowRef('')
export const updTokenConfigured = shallowRef(false)
export const updTokenTouched = shallowRef(false)
// ---- 软件更新配置草稿 ----
export const updDraft = reactive({ repo: '', token: '', auto_check: true,
                            channel: 'latest' as 'latest' | 'stable' })
// ---- 备份与归档草稿（S2 存储目标 + 配置备份 + 项目归档）----
export const backupDraft = reactive({
  backup_enabled: false, backup_target: 'local', backup_keep: 10,
  backup_schedule_enabled: false, backup_schedule_interval: 1, backup_schedule_unit: 'days',
  archive_enabled: false, archive_target: 'local', archive_include_runs: false, archive_keep: 10,
})
export const targetsDraft = ref<Array<Record<string, string>>>([])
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
export const toolsCatalog = ref<{ name: string; description: string; group?: string | null }[]>([])
export const toolsDraft = reactive<Record<string, boolean>>({})

export const browserTools = [
  'browser_navigate', 'browser_snapshot', 'browser_click',
  'browser_type', 'browser_wait', 'browser_screenshot',
  'browser_console', 'browser_network', 'browser_eval',
  'browser_close',
]
export const devServerTools = [
  'dev_server_start', 'dev_server_logs', 'dev_server_stop',
]

export const browserGroupEnabled = computed({
  get: () => browserTools.some(k => toolsDraft[k]),
  set: (val: boolean) => {
    for (const k of browserTools) toolsDraft[k] = val
  },
})

export const devServerGroupEnabled = computed({
  get: () => devServerTools.some(k => toolsDraft[k]),
  set: (val: boolean) => {
    for (const k of devServerTools) toolsDraft[k] = val
  },
})

// ---- 三级页面导航与分组控制（Agent 工具与命令白名单） ----
export const toolsTab = shallowRef<'tools' | 'commands' | 'debug' | 'perms'>('tools')
export const cmdSearch = shallowRef('')
export const toolSearch = shallowRef('')

// 选项标签随语言切换更新（it=tNow 一次性取值，须包 computed）
export const defaultToolCategories = computed(() => [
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
export const defaultCommandCategories = computed(() => [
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

export const toolCategories = computed(() => {
  return store.state?.tool_categories?.filter(c => c.key !== 'local_debug' && c.key !== 'browser_auto') ?? defaultToolCategories.value
})

export const commandCategories = computed(() => {
  return store.state?.command_categories ?? defaultCommandCategories.value
})

export const mutatingToolsSet = new Set([
  'write_file', 'edit_file', 'multi_edit', 'delete_file', 'move_file', 'run_command',
  'create_tasks', 'dev_server_start', 'browser_click', 'browser_type', 'browser_eval',
])
export const riskyToolsSet = new Set(['delete_file', 'move_file', 'run_command', 'dev_server_start'])

export function getToolRiskTag(name: string): { label: string; type: 'success' | 'warning' | 'error' | 'info' } {
  if (name === 'finish') return { label: '核心协议·恒可用', type: 'info' }
  if (riskyToolsSet.has(name)) return { label: '高危·需审批', type: 'error' }
  if (mutatingToolsSet.has(name)) return { label: '变更·需审批', type: 'warning' }
  return { label: '只读安全', type: 'success' }
}

export function getToolDesc(name: string): string {
  const found = toolsCatalog.value.find(t => t.name === name)
  return found ? found.description : ''
}

export function toggleToolsGroup(tools: string[], enable: boolean): void {
  for (const name of tools) {
    if (name === 'finish') continue
    toolsDraft[name] = enable
  }
}

export function toggleCommandsGroup(cmds: string[], enable: boolean): void {
  for (const name of cmds) {
    commandsDraft[name] = enable
  }
}

export function toggleAllCommands(enable: boolean): void {
  for (const c of commandsCatalog.value) {
    commandsDraft[c] = enable
  }
}

export function getGroupToolsCount(tools: string[]): { enabled: number; total: number } {
  let enabled = 0
  for (const t of tools) {
    if (t === 'finish' || toolsDraft[t]) enabled++
  }
  return { enabled, total: tools.length }
}

export function getGroupCommandsCount(cmds: string[]): { enabled: number; total: number } {
  let enabled = 0
  for (const c of cmds) {
    if (commandsDraft[c] !== false) enabled++
  }
  return { enabled, total: cmds.length }
}

export function getFilteredTools(toolNames: string[]) {
  const q = toolSearch.value.trim().toLowerCase()
  return toolsCatalog.value.filter(t => {
    if (!toolNames.includes(t.name)) return false
    if (!q) return true
    return t.name.toLowerCase().includes(q) || t.description.toLowerCase().includes(q)
  })
}

export function getFilteredCommands(cmdNames: string[]) {
  const q = cmdSearch.value.trim().toLowerCase()
  if (!q) return cmdNames
  return cmdNames.filter(c => c.toLowerCase().includes(q))
}

export const filteredToolCategories = computed(() => {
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

export const filteredCommandCategories = computed(() => {
  const q = cmdSearch.value.trim().toLowerCase()
  if (!q) return commandCategories.value
  return commandCategories.value.filter(cat => {
    if (cat.label.toLowerCase().includes(q) || cat.description.toLowerCase().includes(q)) return true
    return cat.commands.some(c => c.toLowerCase().includes(q))
  })
})

export const toolsTotalCount = computed(() => toolsCatalog.value.filter(t => !t.group && t.name !== 'http_request').length)
export const toolsEnabledCount = computed(() => toolsCatalog.value.filter(t => !t.group && t.name !== 'http_request' && (t.name === 'finish' || toolsDraft[t.name])).length)
export const cmdsTotalCount = computed(() => commandsCatalog.value.length)
export const cmdsEnabledCount = computed(() => commandsCatalog.value.filter(c => commandsDraft[c] !== false).length)
export const debugActiveCount = computed(() => {
  let count = 0
  if (browserGroupEnabled.value) count += browserTools.filter(k => toolsDraft[k]).length
  if (devServerGroupEnabled.value) count += devServerTools.filter(k => toolsDraft[k]).length
  if (toolsDraft['http_request']) count += 1
  return count
})
// ---- 命令白名单开关草稿（全局默认；只上报禁用项，未列出 = 放行） ----
export const commandsCatalog = ref<string[]>([])
export const commandsDraft = reactive<Record<string, boolean>>({})
// ---- Agent 子进程环境变量草稿（多行 KEY=VALUE，代理/国内镜像） ----
export const envDraft = shallowRef('')
// PATH 自动修复开关：任务启动时把扫描到的缺失工具目录持久写入用户 PATH
export const pathAutofix = shallowRef(false)
export const toolsSaving = shallowRef(false)
// ---- 本地调试工具与浏览器配置草稿 ----
export const localDebugDraft = reactive({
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
export const subagentDraft = reactive({ max_parallel: 4, adaptive: true })
// 运行时实际生效值：自适应撞过 429 时可能低于配置值；多池取最小（瓶颈池）
export const subagentLiveLimit = computed<number | null>(() => {
  const pools = store.state?.subagent_cfg?.pools ?? []
  if (!pools.length) return null
  return Math.min(...pools.map(p => p.limit))
})

// ---- 子代理并发预算保存：只带 subagent 键（后端分块保存，其余分区不受影响），
// 与工具/命令/权限等大包解耦；后端同步进程级配额池，无需重启 ----
export async function cleanupWindowsSandbox(): Promise<void> {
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

export async function saveConc(): Promise<void> {
  try {
    await api.config({ subagent: { max_parallel: subagentDraft.max_parallel, adaptive: subagentDraft.adaptive } })
    message()?.(it('已保存并生效'), 'success')
  } catch (e: any) { message()?.(e.message, 'error') }
  void import('../../store').then(m => m.refresh(true))
}
export async function saveRiskApproval(): Promise<void> {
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
  void import('../../store').then(m => m.refresh(true))
}

export const testingBrowser = shallowRef(false)
export async function onTestBrowser(): Promise<void> {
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
export const permOptions = computed(() => [
  { label: it('变更前询问（发生变更时询问：写/改/删/移文件、执行命令都挂起等批准）'), value: 'ask_on_change' },
  { label: it('自主模式（有风险时询问：仅 delete_file / move_file / run_command）'), value: 'autonomous' },
  { label: it('完全访问（减少确认次数：一律不询问，与历史行为一致）'), value: 'full_access' },
])
export const permDraft = reactive({ mode: 'full_access' as string, timeout_minutes: 30 })
// ---- 操作级风险分级：六档风险 allow/ask/deny + deny glob ----
export const opRiskDefaults: Record<string, string> = {
  read: 'allow', test: 'allow', local_write: 'allow',
  commit: 'ask', merge: 'ask', deploy: 'deny',
}
export const opRiskDraft = reactive({
  enabled: false,
  rules: { ...opRiskDefaults } as Record<string, string>,
  deny_patterns: '',
})
export const opRiskOptions = computed(() => [
  { label: it('允许（allow）'), value: 'allow' },
  { label: it('询问（ask）'), value: 'ask' },
  { label: it('拒绝（deny）'), value: 'deny' },
])
export const opRiskLabels: { key: string; label: string }[] = [
  { key: 'read', label: '只读 read' },
  { key: 'test', label: '测试 test' },
  { key: 'local_write', label: '本地写入 local_write' },
  { key: 'commit', label: '提交 commit' },
  { key: 'merge', label: '合并 merge' },
  { key: 'deploy', label: '部署 deploy' },
]
// ---- 高级执行（SEC-03 / CTX-01 / ORC-01）：默认全部关闭 ----
export const execSandboxDraft = reactive({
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
export const txSandboxDraft = reactive({
  enabled: false,
  rollback_on: ['cancelled', 'execution_error'] as string[],
})
export const harnessDraft = ref('{}')
export const harnessSaving = shallowRef(false)
export const harnessJsonMode = ref(false)
export interface HarnessRow {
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
export let harnessRowSeq = 1
export const harnessRows = ref<HarnessRow[]>([])
export const harnessInputOptions = computed(() => [
  { label: it('stdin（标准输入）'), value: 'stdin' },
  { label: it('prompt_file（写入临时文件并传路径）'), value: 'prompt_file' },
])
export const harnessOutputOptions = computed(() => [
  { label: it('jsonl（结构化终结事件，自动判成功）'), value: 'jsonl' },
  { label: it('text（仅诊断，不自动判成功）'), value: 'text' },
])
export const harnessExample = computed(() => JSON.stringify({
  'local-coder': {
    executable: '/opt/coder/bin/coder',
    args: ['run', '--output', 'jsonl'],
    input: 'stdin', output: 'jsonl', timeout_seconds: 1800,
    model_identity: '', reports_usage: false,
  },
}, null, 2))

export function rowsFromHarnessRegistry(registry: Record<string, any>): HarnessRow[] {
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

export function harnessRegistryFromRows(): Record<string, any> {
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

export function addHarnessRow(): void {
  harnessRows.value.push({
    id: harnessRowSeq++,
    name: '', executable: '', argsText: '',
    input: 'stdin', output: 'jsonl', timeout_seconds: 1800,
    model_identity: '', reports_usage: false,
    expanded: true,  // 手动新增时展开，方便直接填写
  })
}

export const harnessDetecting = shallowRef(false)

export const harnessPickVisible = ref(false)
export const harnessPickRows = ref<{ preset: HarnessPresetT; selected: boolean }[]>([])

export function addHarnessPresets(presets: HarnessPresetT[]): string[] {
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

export async function detectHarnessPresets(): Promise<void> {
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

export function confirmHarnessPick(): void {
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

export function toggleHarnessJsonMode(): void {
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
export const txRollbackOptions = computed(() => [
  { label: it('用户取消任务'), value: 'cancelled' },
  { label: it('执行异常（模型/进程错误）'), value: 'execution_error' },
  { label: it('安全违规'), value: 'security_violation' },
])
export const codeGraphDraft = reactive({ enabled: false, max_files: 5000, max_file_kb: 512 })
export const replanDraft = reactive({ enabled: false, max_replans: 2, time_multiplier: 2 })
export const lspDraft = reactive({
  enabled: false, timeout_seconds: 20, max_results: 100,
  languages: ['python'] as string[],
})
export const lspLanguageOptions = [
  'python', 'typescript', 'javascript', 'go', 'rust', 'java', 'csharp',
  'cpp', 'php', 'ruby', 'kotlin', 'dart', 'elixir',
].map(v => ({ label: v, value: v }))
// ---- 合入前风险审批（Phase 1 单机单审批人） ----
export type RiskPolicy = 'off' | 'single' | 'quorum'
export interface RiskApproverDraft {
  email: string
  gitlab: string
  github: string
  feishu: string
  dingtalk: string
  fake: string
}
export const riskDraft = reactive({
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
export const riskApprovers = reactive<RiskApproverDraft[]>([])
export const riskSaving = shallowRef(false)
export const riskPolicyOptions = computed(() => [
  { label: it('关闭（不加门）'), value: 'off' },
  { label: it('单人审批（看板批准后合入）'), value: 'single' },
])
export const riskPolicyOptionsFull = computed(() => [
  ...riskPolicyOptions.value,
  { label: it('多人会签（外部 Provider）'), value: 'quorum' },
])
export const riskProviderOptions = computed(() =>
  Object.keys(store.state?.approval_providers || {}).map(k => ({ label: k, value: k })))

// ---- 审批 Provider 可视化配置 ----
export type ProviderType = 'gitlab' | 'github' | 'feishu' | 'dingtalk' | 'fake'
export const providerModal = ref(false)
export const providerSaving = shallowRef(false)
export const providerEditing = ref('')          // 原名称；空 = 新增（名称编辑时禁用重命名）
export const providerTypeOptions = computed(() => [
  { label: 'GitLab', value: 'gitlab' },
  { label: 'GitHub', value: 'github' },
  { label: it('飞书'), value: 'feishu' },
  { label: it('钉钉'), value: 'dingtalk' },
  { label: it('fake（测试用）'), value: 'fake' },
])
export const providerDraft = reactive({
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
export const providerRows = computed(() =>
  Object.entries(store.state?.approval_providers || {})
    .map(([name, p]) => ({ name, ...(p as any) })))
export const providerBasePlaceholder = computed(() => {
  switch (providerDraft.type) {
    case 'gitlab': return 'https://gitlab.com 或自建地址'
    case 'github': return 'https://api.github.com'
    case 'feishu': return 'https://open.feishu.cn'
    case 'dingtalk': return 'https://oapi.dingtalk.com'
    default: return ''
  }
})

export function providerSummary(p: any): string {
  const bits = [p.repo, p.project_id, p.app_id || p.app_key,
                p.approval_code || p.process_code].filter(Boolean)
  return bits.join(' · ')
}

export function providerSecretPlaceholder(field: 'token' | 'app_secret' | 'callback_secret'): string {
  const p = store.state?.approval_providers?.[providerEditing.value] as any
  if (p?.[`${field}_configured`]) return it('已配置，留空保持不变')
  return field === 'callback_secret' ? it('可选') : it('必填')
}

export function openProvider(name?: string): void {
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
export function providerConfigFromState(p: any): Record<string, unknown> {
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

export async function saveProvider(): Promise<void> {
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
    await import('../../store').then(m => m.refresh(true))
  } catch (e: any) {
    message()?.(e.message, 'error')
  } finally {
    providerSaving.value = false
  }
}

export function deleteProvider(name: string): void {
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
      await import('../../store').then(m => m.refresh(true))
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


export function useCurrentDomain(): void {
  const path = window.location.pathname.replace(/\/+$/, '')
  riskDraft.callback_url =
    `${window.location.origin}${path}/api/risk-approval/callback/{provider}`
}

export function addRiskApprover(): void {
  riskApprovers.push({ email: '', gitlab: '', github: '', feishu: '',
                       dingtalk: '', fake: '' })
}

export function removeRiskApprover(idx: number): void {
  riskApprovers.splice(idx, 1)
}
// ---- 任务结束提醒草稿（完成/受阻时提示音 + 系统通知；cancelled 不提醒） ----
export const notifyDraft = reactive({ sound: true, system: true })
export const notifySaving = shallowRef(false)

// ---- 外部告警草稿（邮件 / Webhook + 事件规则；默认关闭） ----
export interface AlertRuleDraft {
  enabled: boolean
  channels: string[]
  cooldown_seconds: number
  repeat_interval_seconds: number
  max_repeats: number
}
export const ALERT_RULE_META: { key: string; label: string; desc: string; repeatable: boolean }[] = [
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
export const ALERT_CHANNEL_OPTIONS = computed(() => [
  { label: it('邮件'), value: 'email' },
  { label: it('Webhook'), value: 'webhook' },
])
export const ALERT_SECURITY_OPTIONS = computed(() => [
  { label: 'SSL（465）', value: 'ssl' },
  { label: 'STARTTLS（587）', value: 'starttls' },
  { label: it('明文（不推荐）'), value: 'none' },
])
export const alertsEnabled = ref(false)
export const alertScanSeconds = ref(30)
export const alertMaxPerMinute = ref(30)
export const alertEmail = reactive({
  enabled: false, smtp_host: '', smtp_port: 465, security: 'ssl',
  username: '', from: '', to: '', subject_prefix: '[Orcsy]',
  verify_tls: true, timeout_seconds: 15,
  password: '', password_masked: '', password_configured: false,
})
export const alertWebhook = reactive({
  enabled: false, url: '', secret: '', verify_tls: true, timeout_seconds: 10,
  url_masked: '', url_configured: false, secret_masked: '', secret_configured: false,
})
export const alertRules = reactive<Record<string, AlertRuleDraft>>({})
for (const meta of ALERT_RULE_META) {
  alertRules[meta.key] = {
    enabled: true, channels: ['email', 'webhook'],
    cooldown_seconds: 300, repeat_interval_seconds: 0, max_repeats: 0,
  }
}
export const alertsSaving = shallowRef(false)
export const alertTesting = reactive<Record<string, boolean>>({})
export const alertTestMsg = reactive<Record<string, string>>({})

export function applyAlertsCfg(s: AppStateT): void {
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

export async function saveAlerts(): Promise<boolean> {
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
    void import('../../store').then(m => m.refresh(true))
  }
}

export async function testAlertChannel(channel: 'email' | 'webhook'): Promise<void> {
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
export const approvalDraft = reactive({ enabled: false, timeout_minutes: 0, timeout_action: 'block' as 'block' | 'reject' | 'remind' })
export const approvalSaving = shallowRef(false)
export const timeoutActionOptions = computed(() => [
  { label: it('转受阻（等人工重新入队）'), value: 'block' },
  { label: it('视为拒绝'), value: 'reject' },
  { label: it('仅提醒一次，继续等待'), value: 'remind' },
])
export async function saveTaskApproval(): Promise<void> {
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
  void import('../../store').then(m => m.refresh(true))
}
// ---- 数据脱敏草稿：开关两枚 + 自定义正则（每行一条） ----
export const maskingDraft = reactive({ enabled: true, enhanced_rules: false, patternsText: '' })
export const maskingSaving = shallowRef(false)
// ---- 镜像源管理与测速选源（草稿态：自定义源可增删、内置/自定义皆可禁用；
//      测速结果是服务端数据，随轮询即时刷新——Agent 自测后看板也能看到） ----
export const mirrorTesting = shallowRef(false)
export const mirrorTestingCat = shallowRef<string | null>(null)
export const mirrorApplying = shallowRef(false)
export const mirrorsSaving = shallowRef(false)
export const mirrorCustom = ref<Record<string, string[]>>({})   // 草稿：类别 → 用户添加 URL
export const mirrorDisabled = ref<string[]>([])                 // 草稿：禁用的源 URL
export const mirrorSpeeds = ref<Record<string, number | null>>({})
export const mirrorTestedAt = shallowRef('')
// 后端存 ISO 形态（2026-11-04T03:11:27），展示转成标准时间（T 换空格）
export const mirrorTestedAtText = computed(() => mirrorTestedAt.value.replace('T', ' '))
export const addCat = shallowRef('goproxy')
export const addUrl = shallowRef('')
export let inited = false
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
export const profilesDraft = ref<Record<string, any>>({})
export const profilesTouchedKeys = reactive<Record<string, boolean>>({})
export const profilesSaving = shallowRef(false)
export const editingProfileId = shallowRef<string | null>(null)
export const profileTestingId = shallowRef<string | null>(null)

// 选项标签随语言切换更新（it=tNow 一次性取值，须包 computed）
export const roleSelectOptions = computed(() => [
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

export function getRoleIcon(role: string): string {
  const map: Record<string, string> = {
    pm: 'manage_accounts', architect: 'architecture', backend: 'terminal',
    frontend: 'palette', qa: 'science', devops: 'dns',
    ui_critic: 'visibility', security: 'gpp_maybe', custom: 'extension',
  }
  return map[role] || 'smart_toy'
}

export function getRoleTemplate(role: string): string {
  if (store.state?.role_prompt_templates?.[role]) {
    return store.state.role_prompt_templates[role]
  }
  const builtIn = store.state?.built_in_roles?.[role]
  if (builtIn?.default_prompt_template) {
    return builtIn.default_prompt_template
  }
  return ''
}

export function loadRolePromptTemplate(prof: any): void {
  const tpl = getRoleTemplate(prof.role)
  if (!tpl) {
    message()?.(it('未找到该角色的内置模版'), 'warning')
    return
  }
  prof.extra_prompt = tpl
  message()?.(tFmt('已为「{p0}」载入内置职责规范模版', { p0: prof.name || prof.role }), 'success')
}

export function syncProfilesDraft(profs: Record<string, any> | undefined): void {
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

export function addProfile(): void {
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
export function fillBuiltinProfiles(): void {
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

export function removeProfile(id: string): void {
  delete profilesDraft.value[id]
  delete profilesTouchedKeys[id]
  if (editingProfileId.value === id) {
    editingProfileId.value = Object.keys(profilesDraft.value)[0] || null
  }
}

export const profileFetchingId = shallowRef<string | null>(null)

export async function fetchProfileModelList(pid: string): Promise<void> {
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

export async function testProfileModel(pid: string): Promise<void> {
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

export async function saveProfiles(): Promise<void> {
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
    await import('../../store').then(m => m.refresh(true))
    message()?.(it('Agent 角色预设池已保存并生效'))
    for (const k of Object.keys(profilesTouchedKeys)) delete profilesTouchedKeys[k]
  } catch (e: any) {
    message()?.(e.message, 'error')
  } finally {
    profilesSaving.value = false
  }
}

export async function saveLlm(): Promise<void> {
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
  void import('../../store').then(m => m.refresh(true))
}

export async function saveNotify(): Promise<void> {
  notifySaving.value = true
  try {
    await api.config({ notify: { sound: notifyDraft.sound, system: notifyDraft.system } })
    message()?.(it('已保存并生效（下个任务结束即按新开关提醒）'))
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { notifySaving.value = false }
  void import('../../store').then(m => m.refresh(true))
}

// ---- 数据脱敏保存：正则按行拆分、去空行；后端校验（≤20 条/可编译）失败 400 透传 ----
export async function saveMasking(): Promise<void> {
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
  void import('../../store').then(m => m.refresh(true))
}

// ---- 审查 Agent 保存：模型三态 + 未配置模型时清除绑定（后端 null=审查未启用） ----
export async function saveReview(): Promise<void> {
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
  void import('../../store').then(m => m.refresh(true))
}

export async function fetchReviewModelList(): Promise<void> {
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
export function effTaskModel(): { value: string } {
  return { value: store.state?.llm.model || '' }
}

// ---- 任务评论与 @Agent：保存后立即生效 ----
export const commentsSaving = shallowRef(false)
export async function saveComments(): Promise<void> {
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
  void import('../../store').then(m => m.refresh(true))
}

// ---- Git 自动化（全局默认）：保存后立即生效 ----
export const gitSaving = shallowRef(false)
export async function saveGit(): Promise<void> {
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
  void import('../../store').then(m => m.refresh(true))
}

// ---- 网络与反向代理：CORS / 信任代理链 / 公网地址 / 启动打开浏览器 ----
export const webSaving = shallowRef(false)
export async function saveWebSettings(): Promise<void> {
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
  void import('../../store').then(m => m.refresh(true))
}

export async function saveSched(): Promise<void> {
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
  void import('../../store').then(m => m.refresh(true))
}

// ---- 看板访问密码保存：只带 auth_password 键（后端 web 其余字段键缺失=保持现
// 值），与调度/端口/日志保留解耦——改密码不再顺带提交半编辑的其它草稿值 ----
export async function saveAuthPwd(): Promise<void> {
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
  void import('../../store').then(m => m.refresh(true))
}

// ---- 运行台账（V1-R1）：保存即重建台账单例（开关/保留期热生效，无需重启） ----
export const runlogSaving = shallowRef(false)
export async function saveRunlog(): Promise<void> {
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
  void import('../../store').then(m => m.refresh(true))
}

export function pickRunlogDir(): void {
  openDirBrowser(draft.runlog_dir || '', (p) => { draft.runlog_dir = p }, 'dir')
}

// ---- 预算硬闸：保存后立即生效 ----
export const budgetSaving = shallowRef(false)
// 币种选项：符号通用，无需翻译
export const budgetCurrencyOptions = [
  { label: '¥ CNY', value: 'cny' },
  { label: '$ USD', value: 'usd' },
]
// 汇率来源下拉（文案走翻译，故用 computed）
export const budgetRateSourceOptions = computed(() => [
  { label: it('自动获取'), value: 'auto' },
  { label: it('手动填写'), value: 'manual' },
])
// 当前生效汇率：来自 /api/state 的只读缓存（后端不在这条请求里触网）
export const budgetRateLive = computed(() => store.state?.budget_cfg?.usd_to_cny_live || null)
// 来源 key → 文案；后端 label 是中文原文，这里按 key 取翻译
export const budgetRateSourceLabel = computed(() => {
  const key = budgetRateLive.value?.source || ''
  return { chinamoney: it('中国货币网中间价'), jsdelivr: it('jsDelivr 汇率数据'),
           manual: it('手动填写'), fallback: it('手动值（自动获取尚未成功）') }[key] || ''
})
export function fmtRateTime(ts: number): string {
  return new Date(ts * 1000).toLocaleString()
}
export const budgetRateRefreshing = shallowRef(false)
export async function refreshExchangeRate(): Promise<void> {
  budgetRateRefreshing.value = true
  try {
    const r = await api.budgetRefreshExchangeRate()
    if (r.message) message()?.(r.message)
    else message()?.(r.refreshed ? it('汇率已更新') : it('汇率更新失败，继续使用现有汇率'),
                      r.refreshed ? 'success' : 'warning')
    await import('../../store').then(m => m.refresh(true))
    // auto 模式下后端会把回退值同步为最近一次成功汇率，刷新后同步到草稿，避免界面仍显示旧默认值
    if (r.refreshed && draft.budget_rate_source === 'auto' && r.rate_info?.rate) {
      draft.budget_usd_rate = Number(Number(r.rate_info.rate).toFixed(4))
    }
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { budgetRateRefreshing.value = false }
}
export async function saveBudget(): Promise<void> {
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
  void import('../../store').then(m => m.refresh(true))
}

// ---- 熔断停机（V1-R4）：保存后立即生效；触发后需人工恢复 ----
export const resilienceSaving = shallowRef(false)
export async function saveResilience(): Promise<void> {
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
  void import('../../store').then(m => m.refresh(true))
}

// ---- 出网白名单（V1-R6）：保存后立即生效；off 仅用于排障 ----
export const egressSaving = shallowRef(false)
export async function saveEgress(): Promise<void> {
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
  void import('../../store').then(m => m.refresh(true))
}
export const egressStatus = computed(() => store.state?.egress_status)

// ---- 备份与归档：存储目标 + 配置备份/项目归档 ----
export const backupSaving = shallowRef(false)
export function newTarget(): Record<string, string> {
  return { name: '', type: 'webdav', dir: '', url: '', username: '', password: '',
           endpoint: '', bucket: '', region: '', access_key: '', secret_key: '', session_token: '' }
}
export function addTarget(): void { targetsDraft.value.push(newTarget()) }
export function removeTarget(i: number): void { targetsDraft.value.splice(i, 1) }
export const targetOptions = computed(() => [
  { label: it('local — 配置目录 backups/'), value: 'local' },
  ...targetsDraft.value.filter(t => (t.name || '').trim())
    .map(t => ({ label: (t.name || '').trim(), value: (t.name || '').trim() })),
])
export async function saveBackup(): Promise<void> {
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
  void import('../../store').then(m => m.refresh(true))
}
// ---- 手动触发：立即备份 / 立即归档 ----
export const backupNowSaving = shallowRef(false)
export async function backupNow(): Promise<void> {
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
export const archiveNowSaving = shallowRef(false)
export const archiveProject = ref('')
export const archiveProjectOptions = computed(() =>
  (store.state?.projects || []).map((p: any) => ({ label: p.name, value: p.name })))
export async function archiveNow(): Promise<void> {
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
export const probeSaving = shallowRef(false)
export async function testTarget(i: number): Promise<void> {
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

export const pausedProjects = computed(() =>
  (store.state?.projects || []).filter(p => p.health?.paused))

export async function resumeProject(name: string): Promise<void> {
  try {
    await api.resumeProject(name)
    message()?.(tFmt('项目 {p0} 已恢复', { p0: name }), 'success')
  } catch (e: any) { message()?.(e.message, 'error') }
  void import('../../store').then(m => m.refresh(true))
}

// ---- 写操作审计（V1-R5）：只读最近记录 ----
export const auditEntries = ref<AuditEntryT[]>([])
export const auditLoading = shallowRef(false)
export const auditAction = shallowRef('')
export const auditActor = shallowRef('')

export async function loadAudit(): Promise<void> {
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
export const mig = computed(() => store.state?.runlog_migration)
export const runlogBusy = computed(() => mig.value?.state === 'running')
export const migPercent = computed(() => Math.min(100, Math.max(0, mig.value?.percent || 0)))
export let migTimer: ReturnType<typeof setInterval> | null = null

export function fmtMB(n?: number): string {
  return `${((n || 0) / 1048576).toFixed(1)} MB`
}

export async function pollMigration(): Promise<void> {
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
    void import('../../store').then(m => m.refresh(true))
  }
  if (s === 'failed' && prev === 'running') {
    message()?.(it('运行台账目录迁移失败，请查看错误后重试或改回原目录'), 'error')
  }
}, { immediate: true })

export async function retryRunlogMigration(): Promise<void> {
  try {
    const r = await api.retryRunlogMigration()
    if (store.state) store.state.runlog_migration = r.migration
    message()?.(it('已重新开始迁移'))
  } catch (e: any) { message()?.(e.message, 'error') }
}


// ---- 看板登录密码（web.auth_password）：留空保持不变 / 输入即改 / 清除即关鉴权 ----
export const authPwd = shallowRef('')
export const authPwdTouched = shallowRef(false)
export const authPwdClear = shallowRef(false)
export function onPwdInput(v: string): void {
  authPwd.value = v
  authPwdTouched.value = v.length > 0
  if (v) authPwdClear.value = false  // 重新输入视为放弃「清除」
}
export function clearAuthPwd(): void {
  authPwd.value = ''
  authPwdTouched.value = false
  authPwdClear.value = true
}

export const autostartSupported = computed(() => store.state?.app_autostart?.supported !== false)

export async function toggleAutostart(enabled: boolean): Promise<void> {
  if (!autostartSupported.value) {
    message()?.(it('当前系统不支持开机自启动（仅 Windows 安装版支持）'), 'warning')
    return
  }
  try {
    const r = await api.autostart(enabled)
    message()?.(r?.message || (it('开机自启动已') + (enabled ? it('开启') : it('关闭'))))
  } catch (e: any) { message()?.(e.message, 'error') }
  void import('../../store').then(m => m.refresh(true))
}

export async function saveHarnessRegistry(): Promise<void> {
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
    void import('../../store').then(m => m.refresh(true))
  } catch (e: any) {
    message()?.(e.message, 'error')
  } finally {
    harnessSaving.value = false
  }
}

export async function saveTools(): Promise<void> {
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
  void import('../../store').then(m => m.refresh(true))
}

// ---- 镜像源管理与测速选源 ----

export const mirrorCategories = computed(() => store.state?.mirror_categories ?? [])
export const catOptions = computed(() =>
  mirrorCategories.value.map(c => ({ label: c.label, value: c.key })))

/** 某类别的行 = 服务端内置清单 + 本地草稿新增的自定义源（与内置重复的不再显示） */
export function mirrorRows(cat: string): MirrorRowT[] {
  const builtin = store.state?.mirrors_catalog?.[cat] ?? []
  const builtinUrls = new Set(builtin.map(r => r.url))
  const customs: MirrorRowT[] = (mirrorCustom.value[cat] ?? [])
    .filter(u => !builtinUrls.has(u))
    .map(u => ({ url: u, label: it('用户添加'), builtin: false, enabled: true, test_url: u }))
  return [...builtin, ...customs]
}

export function mirrorEnabled(url: string): boolean {
  return !mirrorDisabled.value.includes(url)
}

export function toggleMirror(url: string, on: boolean): void {
  mirrorDisabled.value = on
    ? mirrorDisabled.value.filter(u => u !== url)
    : [...new Set([...mirrorDisabled.value, url])]
}

export function removeCustom(cat: string, url: string): void {
  mirrorCustom.value = {
    ...mirrorCustom.value,
    [cat]: (mirrorCustom.value[cat] ?? []).filter(u => u !== url),
  }
  mirrorDisabled.value = mirrorDisabled.value.filter(u => u !== url)
}

export function addCustom(): void {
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
export function latencyTag(url: string): { type: 'success' | 'warning' | 'error' | 'default'; text: string } {
  if (!(url in mirrorSpeeds.value)) return { type: 'default', text: '未测' }
  const ms = mirrorSpeeds.value[url]
  if (ms == null) return { type: 'error', text: '不可达' }
  if (ms <= 800) return { type: 'success', text: `${Math.round(ms)}ms` }
  if (ms <= 2500) return { type: 'warning', text: `${Math.round(ms)}ms` }
  return { type: 'error', text: `${Math.round(ms)}ms 慢` }
}

export const mirrorsDirty = computed(() => {
  const cfg = store.state?.mirrors_cfg
  if (!cfg) return false
  const norm = (c: Record<string, string[]>, d: string[]) =>
    JSON.stringify({ c, d: [...d].sort() })
  return norm(mirrorCustom.value, mirrorDisabled.value)
      !== norm(cfg.custom ?? {}, cfg.disabled ?? [])
})

export function syncMirrorDraft(): void {
  const s = store.state
  if (!s) return
  mirrorCustom.value = JSON.parse(JSON.stringify(s.mirrors_cfg?.custom ?? {}))
  mirrorDisabled.value = [...(s.mirrors_cfg?.disabled ?? [])]
}

export async function saveMirrors(): Promise<void> {
  mirrorsSaving.value = true
  try {
    const custom = Object.fromEntries(
      Object.entries(mirrorCustom.value).filter(([, v]) => v.length))
    await api.config({ mirrors: { custom, disabled: mirrorDisabled.value } })
    message()?.(it('镜像源配置已保存并生效'))
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { mirrorsSaving.value = false }
  const m = await import('../../store')
  await m.refresh(true)
  syncMirrorDraft()  // 以后端清洗结果为准（去重/校验后的落盘值）
}

export async function testMirrors(category?: string): Promise<void> {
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

export async function applyMirrors(): Promise<void> {
  mirrorApplying.value = true
  try {
    const r = await api.mirrorApply()
    message()?.(r.message || it('已应用最快源'), 'success')
    const m = await import('../../store')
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
export const updSaving = shallowRef(false)
export async function saveUpdate(): Promise<void> {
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

export const updChecking = shallowRef(false)
export async function checkUpdateNow(): Promise<void> {
  updChecking.value = true
  try {
    const r = await api.updateCheck()
    if (r.phase === 'available') message()?.(tFmt('发现新版本 v{p0}，可点顶部「更新到 {p1}」安装', { p0: fmtVer(r.latest), p1: fmtVer(r.latest) }), 'success')
    else message()?.(tFmt('已是最新版本（v{p0}）', { p0: r.current }), 'success')
  } catch (e: any) { message()?.(e.message, 'error') }
  finally { updChecking.value = false }
}

// ---- 手动导入本地安装包：选 zip → 版本对照（同/异版本均允许） → 零 UAC 静默安装 ----
export const localPkg = shallowRef('')
export const pkgInstalling = shallowRef(false)
export function pickPackage(): void {
  openDirBrowser('', (p) => { localPkg.value = p }, 'file')
}
export const pkgName = computed(() => localPkg.value.split(/[\\/]/).pop() || '')
export const pkgVersion = computed(() => {
  const m = pkgName.value.match(/(\d+\.\d+(?:\.\d+){0,2})/)
  return m ? m[1] : ''
})
export const pkgTag = computed(() => {
  const cur = store.state?.version || ''
  if (!pkgVersion.value)
    return { type: 'warning' as const, text: '版本未知（文件名未识别到版本号，仍可安装）' }
  const c = cmpVersion(pkgVersion.value, cur)
  if (c === 0) return { type: 'default' as const, text: `同版本 v${pkgVersion.value}（覆盖重装）` }
  return c > 0
    ? { type: 'success' as const, text: `升级 v${cur} → v${pkgVersion.value}` }
    : { type: 'warning' as const, text: `降级 v${cur} → v${pkgVersion.value}` }
})
export function installPackage(): void {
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
export const fetching = shallowRef(false)
export const testing = shallowRef(false)
export const modelSpecs = ref<ModelInfo[]>([])
// label 必须与 value 一致：naive 选中后按 label 回填输入框，带标注的 label
// 会被当成模型名存进配置（曾导致「step-5-preview（977K）」404）
export const modelOptions = computed(() =>
  modelSpecs.value.map(m => ({ label: m.id, value: m.id })))

// 全局预设池各角色可用模型选项（仅动态聚合实际配置与在线拉取的真实模型，不硬编码任何预设）
export const profileModelOptions = computed(() => {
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
export const budgetPriceModelOptions = computed(() => {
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
export const selectedSpec = computed(() =>
  modelSpecs.value.find(m => m.id.toLowerCase() === draft.model.trim().toLowerCase()))

export async function fetchModels(): Promise<void> {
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
export async function testModel(): Promise<void> {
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

export function onModelPick(v: string | null): void {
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

export const providerOptions = computed(() => [
  { label: it('openai（兼容协议）'), value: 'openai' },
  { label: 'anthropic', value: 'anthropic' },
])

export const protocolOptions = computed(() => [
  { label: it('native — 原生 function calling（默认）'), value: 'native' },
  { label: it('text — 文本协议兜底（解析器互斥的中转用）'), value: 'text' },
])

// ---- 模型推理档位（仅厂商模型列表回报能力的模型显示） ----
export const mainThinkingEnabled = computed(() => !!store.state?.llm?.enable_thinking)
export const savedTierCaps = computed(() => store.state?.model_capabilities || {})
export const llmTierCap = computed(() => lookupTierCapability(
  draft.provider, draft.base_url.trim() || store.state?.llm?.base_url || '', draft.model,
  fetchedTierCaps, savedTierCaps.value))
export const reviewTierCap = computed(() => lookupTierCapability(
  reviewDraft.provider, reviewDraft.base_url.trim() || store.state?.llm?.base_url || '',
  reviewDraft.model.trim(),
  fetchedTierCaps, savedTierCaps.value))
export const tierOptions = computed(() => tierSelectOptions(llmTierCap.value))
export const reviewTierOptions = computed(() => tierSelectOptions(reviewTierCap.value))
export function profileTierCap(prof: any): TierCapability {
  const provider = prof?.llm?.provider || store.state?.llm?.provider || 'openai'
  const model = prof?.llm?.model || store.state?.llm?.model || draft.model || ''
  const baseUrl = (prof?.llm?.base_url || '').trim()
    || draft.base_url.trim() || store.state?.llm?.base_url || ''
  return lookupTierCapability(provider, baseUrl, model, fetchedTierCaps, savedTierCaps.value)
}
export function profileTierOptions(prof: any) {
  return tierSelectOptions(profileTierCap(prof), it('继承上级（留空）'))
}
export function validTierFor(cap: TierCapability, value: string): string {
  const v = String(value || '').trim().toLowerCase()
  return cap.supported && cap.values.includes(v) ? v : ''
}

export { it, tFmt }
export { store, settingsSection, beginRestartWait, openDirBrowser, refresh }
export { api }
export { cmpVersion, fmtTokens, fmtVer }
export { miIcon }
export { lookupTierCapability, recordModelTierCaps, tierHintText, tierSelectOptions }
export { ProviderHelp, ProviderPermissionHelp }


// ---- 配置场景预设（T-04 backend profiles）：顶部横幅一键切换 + 确认摘要 ----
export interface SettingsProfileT {
  name: string
  title: string
  description: string
  recommended: boolean
  toggles: Record<string, boolean>
  enabled: string[]
  disabled: string[]
  budget_defaults: Record<string, number>
  project_defaults: Record<string, any>
}

const PROFILE_TOGGLE_LABELS: Record<string, string> = {
  'runlog.enabled': '运行台账',
  'masking.enabled': '数据脱敏',
  'resilience.enabled': '熔断与恢复',
  'code_graph.enabled': '代码图谱',
  'budget.enabled': '预算硬闸',
  'operation_policy.enabled': '操作风险策略',
  'exec_sandbox.enabled': '最小权限执行层',
  'review.security_enabled': '独立安全审查',
  'replan.enabled': '动态重规划',
  'risk_approval.enabled': '风险审批',
  'task_approval.enabled': '任务审批',
  'transactional_sandbox.enabled': '任务级事务沙盒',
  'alerts.enabled': '告警通知',
}

export function profileToggleLabel(key: string): string {
  return PROFILE_TOGGLE_LABELS[key] || key
}

export const settingsProfiles = ref<SettingsProfileT[]>([])
export const settingsRecommendedProfile = ref('')
export const settingsProfilesLoading = shallowRef(false)
export const applyingProfile = shallowRef('')
export const pendingProfile = ref<SettingsProfileT | null>(null)
export const profileConfirmVisible = ref(false)
export const settingsProfilesError = shallowRef('')
let settingsProfilesLoaded = false

/** 当前配置中各预设开关的真实值（state 尚未加载的字段按关闭处理） */
export function profileToggleCurrent(key: string): boolean {
  const s = store.state
  if (!s) return false
  switch (key) {
    case 'runlog.enabled': return !!s.runlog?.enabled
    case 'masking.enabled': return !!s.masking_cfg?.enabled
    case 'resilience.enabled': return !!s.resilience_cfg?.enabled
    case 'code_graph.enabled': return !!s.code_graph_cfg?.enabled
    case 'budget.enabled': return !!s.budget_cfg?.enabled
    case 'operation_policy.enabled': return !!s.operation_policy_cfg?.enabled
    case 'exec_sandbox.enabled': return !!s.exec_sandbox_cfg?.enabled
    case 'review.security_enabled': return !!s.review_cfg?.security_enabled
    case 'replan.enabled': return !!s.replan_cfg?.enabled
    case 'risk_approval.enabled': return !!s.risk_approval_cfg?.enabled
    case 'task_approval.enabled': return !!s.task_approval_cfg?.enabled
    case 'transactional_sandbox.enabled': return !!s.transactional_sandbox_cfg?.enabled
    case 'alerts.enabled': return !!s.alerts_cfg?.enabled
    default: return false
  }
}

const PROFILE_TOGGLE_KEYS = Object.keys(PROFILE_TOGGLE_LABELS).sort()
export const currentProfileEnabled = computed(() =>
  PROFILE_TOGGLE_KEYS.filter(k => profileToggleCurrent(k)))
export const currentProfileDisabled = computed(() =>
  PROFILE_TOGGLE_KEYS.filter(k => !profileToggleCurrent(k)))

/** 当前配置完全匹配的预设名；不匹配任一内置预设时返回 'custom' */
export const activeProfileName = computed<string>(() => {
  const profiles = settingsProfiles.value
  const match = profiles.find(p => {
    const toggles = p.toggles || {}
    const keys = Object.keys(toggles)
    if (!keys.length) return false
    return keys.every(k => profileToggleCurrent(k) === !!toggles[k])
  })
  return match ? match.name : 'custom'
})

/** 高级 / 专家参数折叠开关：默认折叠，展开后显示低频专家字段（绑定与保存逻辑不变） */
export const settingsExpertOpen = ref(false)

export function toggleExpertSettings(): void {
  settingsExpertOpen.value = !settingsExpertOpen.value
}

async function fetchSettingsProfiles(): Promise<void> {
  settingsProfilesLoading.value = true
  settingsProfilesError.value = ''
  try {
    const r = await api.settingsProfiles()
    if (r && r.ok !== false) {
      settingsProfiles.value = Array.isArray(r.profiles) ? r.profiles : []
      settingsRecommendedProfile.value = String(r.recommended || '')
      settingsProfilesLoaded = true
    } else {
      settingsProfilesError.value = String(r?.message || it('加载配置场景预设失败'))
    }
  } catch (e: any) {
    settingsProfilesError.value = e?.message || it('加载配置场景预设失败')
  } finally {
    settingsProfilesLoading.value = false
  }
}

export async function initSettingsProfiles(force = false): Promise<void> {
  if (settingsProfilesLoaded && !force && settingsProfiles.value.length) return
  await fetchSettingsProfiles()
}

export function chooseProfile(name: string): void {
  const p = settingsProfiles.value.find(x => x.name === name)
  if (!p || applyingProfile.value) return
  pendingProfile.value = p
  profileConfirmVisible.value = true
}

export function cancelProfileApply(): void {
  profileConfirmVisible.value = false
  pendingProfile.value = null
}

export async function confirmApplyProfile(): Promise<void> {
  const p = pendingProfile.value
  if (!p || applyingProfile.value) return
  applyingProfile.value = p.name
  try {
    const r = await api.applySettingsProfile(p.name)
    if (r && r.ok === false) throw new Error(r.message || it('应用配置预设失败'))
    message()?.(r?.message || tFmt('已应用配置预设「{p0}」', { p0: it(p.title) }))
    profileConfirmVisible.value = false
    pendingProfile.value = null
    await refresh(true)
  } catch (e: any) {
    message()?.(e.message || it('应用配置预设失败'), 'error')
  } finally {
    applyingProfile.value = ''
  }
}

export function disposeSettingsState(): void {
  if (migTimer) { clearInterval(migTimer); migTimer = null }
}
