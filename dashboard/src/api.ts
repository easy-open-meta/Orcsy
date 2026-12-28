import { tNow, tFmt } from './lang'
// 后端 API 的类型化封装。端点与 orcsy/web.py 的 do_GET/do_POST 一一对应。

export type ThemeName = 'dark' | 'light'
export type TaskStatus = 'open' | 'in_progress' | 'done' | 'blocked' | 'cancelled' | 'awaiting_approval'

export type AgentRoleType = 'pm' | 'architect' | 'backend' | 'frontend' | 'qa' | 'devops' | 'ui_critic' | 'security' | 'custom'

export interface BuiltInRoleInfoT {
  role: AgentRoleType
  label: string
  icon: string
  description: string
  produces_code: boolean
  default_max_turns: number
  default_tools: Record<string, boolean>
  default_prompt_template?: string
}

export interface AgentProfileT {
  id: string
  name: string
  role: AgentRoleType
  description: string
  llm?: (Record<string, string> & {
    api_key_masked?: string
    api_key_configured?: boolean
  }) | null
  tools?: Record<string, boolean> | null
  max_turns?: number | null
  produces_code?: boolean | null
  allow_test_scripts?: boolean
  extra_prompt?: string
}

/** 本机外部 CLI 探测结果：可直接填入 Harness 可视化注册表 */
export interface HarnessPresetT {
  name: string
  label: string
  version: string
  /** 探测到的 CLI 可执行文件（供展示/排错；实际启动用 spec.executable） */
  executable: string
  notes?: string
  spec: {
    executable: string
    args: string[]
    input: 'stdin' | 'prompt_file'
    output: 'jsonl' | 'text'
    timeout_seconds: number
    model_identity: string
    reports_usage: boolean
  }
}

export interface TeamMemberT {
  id: string
  profile: string
  enabled: boolean
  name: string
  role: string
  description: string
  llm?: (Record<string, string> & {
    api_key_masked?: string
    api_key_configured?: boolean
  }) | null
  tools?: Record<string, boolean> | null
  max_turns?: number | null
  produces_code?: boolean | null
  allow_test_scripts?: boolean | null
  extra_prompt?: string
  /** 成员级执行器覆盖：'' = 继承项目；external 时引用顶层 harnesses 名称 */
  runner?: '' | 'builtin' | 'external'
  harness?: string
}

export interface ProjectTeamT {
  enabled: boolean
  execution_mode: 'parallel_worktree' | 'sequential'
  max_qa_rounds: number
  max_split_depth: number
  chain_within_cycle: boolean
  max_chain_steps_per_cycle: number
  fallback_role?: string
  members: TeamMemberT[]
}

export interface PendingFileT {
  /** 相对所属仓库根的路径（repo-aware diff/discard 用） */
  path: string
  /** 跨仓库展示名：子仓库自动带 repo/ 前缀 */
  display: string
  /** git status --porcelain 的 XY，如 " M" / "??" */
  status?: string
  /** file=普通文件；gitlink=子仓库干净但父仓库指针变化 */
  kind?: 'file' | 'gitlink'
}

export interface PendingRepoT {
  /** "" = 主仓库；其他值 = 相对项目根的 gitlink 路径 */
  repo: string
  label: string
  nested: boolean
  count: number
  files: PendingFileT[]
}

export interface ProjectPendingChangesT {
  is_git: boolean
  /** 主仓库 + 所有嵌套仓库的真实文件总数 */
  count: number
  /** 兼容旧调用方的扁平展示名列表 */
  files: string[]
  repos?: PendingRepoT[]
  errors?: string[]
}

export interface TaskT {
  id: string
  title: string
  priority: string
  rank: number
  status: TaskStatus
  labels: string[]
  assignee: string
  error: string
  file: string
  description: string
  /** 审查门状态：true = 已完成待审查（任务卡片「待审查」徽标） */
  review_pending?: boolean
  /** 累计审查不通过轮数（0 = 从未不通过） */
  review_round?: number
  /** 受阻原因：budget_exceeded / stale_lease */
  block_reason?: string
  /** 受阻原因全文：Agent 给出的完整说明，看板卡片直接展示 */
  block_notes?: string
  /** 看板拖拽排序的手动序号；null = 未手动排过（显示回退 状态→优先级→id） */
  order: number | null
  /** 前置依赖任务 ID 列表 */
  depends_on?: string[]
  parent_id?: string
  split_depth?: number
  qa_round?: number
  created_by?: string
  dep_state?: 'ready' | 'waiting' | 'upstream_blocked'
  blocking_deps?: { id: string; status: string }[]
  dep_done_count?: number
  dep_total_count?: number
  /** 执行前人工审批标注：true 必等 / false 必不等 / null 跟随全局开关 */
  requires_human_approval?: boolean | null
  /** 评论数徽标 */
  comment_count?: number
}

/** 任务源 M1：批量添加逐行结果 */
export interface BatchCreateItemT {
  line: number
  title: string
  priority: string
  status: 'new' | 'duplicate' | 'created' | 'error'
  /** Markdown 导入预览时返回识别出的正文；普通批量结果为节省流量不返回 */
  description?: string
  /** 正文长度（字符） */
  body_chars?: number
  /** 导入来源文件名 */
  source?: string
  reason?: string
  existing_id?: string
  duplicate_of_line?: number
  id?: string
  error?: string
}

export interface BatchCreateResultT {
  ok: boolean
  dry_run: boolean
  total: number
  created: BatchCreateItemT[]
  skipped: BatchCreateItemT[]
  errors: BatchCreateItemT[]
  items: BatchCreateItemT[]
  created_count: number
  skipped_count: number
  error_count: number
}

/** 任务详情里的前置依赖概览（Phase 1）：状态/归档/成果摘要 */
export interface TaskDepT {
  id: string
  title: string
  status: string
  assignee: string
  archived: boolean
  missing: boolean
  summary: string
  qa_round: number
  parent_id: string
}

/** 第三方任务源（/api/state 公开形态：不含凭据引用/明文，只带「已配置」标记） */
export interface TaskSourceT {
  id: string
  type: string
  label: string
  enabled: boolean
  base_url: string
  scope?: Record<string, string | number | boolean | null>
  filters?: Record<string, string | number | boolean | (string | number | boolean)[]>
  mapping?: Record<string, any>
  options?: Record<string, any>
  pull?: { interval_seconds?: number; limit?: number }
  credential_configured?: boolean
  sync?: {
    interval?: number
    imported?: number
    skipped?: number
    failed?: number
    total?: number
    last_error?: string
    last_run_at?: string
  }
}
/** 任务源可选面板/项目（/api/project/task-sources/scopes） */
export interface TaskSourceScopeT { id: string; name: string; parent?: string }
/** 任务源同步预览项（/api/project/task-sources/sync?preview） */
export interface TaskSourcePreviewItemT {
  external_id: string
  title: string
  status: string
  assigned_to: string
  updated_at: string
  exists: boolean
}
/** 任务源同步结果（预览或导入） */
export interface TaskSourceSyncResultT {
  ok: boolean
  project: string
  source_id: string
  total: number
  preview?: boolean
  items?: TaskSourcePreviewItemT[]
  imported?: number
  skipped?: number
  failed?: number
  errors?: { external_id: string; reason: string }[]
  last_run_at?: string
}

export interface KnowledgeRefT {
  id: string
  title: string
  description: string
  kind: 'file' | 'dir' | 'url'
  path?: string
  url?: string
  enabled: boolean
}

export interface ProjectT {
  name: string
  path: string
  enabled: boolean
  /** 预算软停：true = 项目当日 token 预算用尽，暂停领取新任务 */
  budget_paused?: boolean
  budget_today?: {
    date?: string
    prompt_tokens?: number
    completion_tokens?: number
    total_tokens?: number
    cost_cny?: number
    cost_usd?: number
  }
  /** 熔断状态（V1-R4） */
  health?: {
    paused?: boolean
    pause_reason?: string
    paused_by?: string
    paused_at?: number
    consecutive_failures?: number
    window_samples?: number
    window_failures?: number
    failure_rate?: number
  }
  tasks_dir: string
  guide_file: string
  max_tasks_per_cycle: number
  max_agent_turns: number
  allowed_branch: string | null
  allowed_commands: string[] | null
  /** 多模型 Agent 项目小组编排配置 */
  team?: ProjectTeamT | null
  team_enabled?: boolean
  team_members_effective?: {
    id: string
    role: string
    name: string
    icon: string
    description: string
    model: string
    provider: string
    produces_code: boolean
    allow_test_scripts: boolean
    max_turns: number
  }[]
  active_roles?: Record<string, string>
  /** 项目群聊摘要（最后一条消息预览，卡片群组化用） */
  chat?: { count: number; last_at: string; last_body: string }
  worktree_isolation_effective?: boolean
  pending_git_changes?: ProjectPendingChangesT
  /** 项目级审查开关；null/缺省 = 跟随全局 review_cfg.enabled */
  review_enabled?: boolean | null
  /** 项目级审查模型绑定（部分覆盖全局 review_cfg 的 llm）；null = 未绑定；
   * api_key 只回掩码，绝不下发明文（同 llm 的 H2 规则） */
  review_llm?: (Record<string, string> & {
    api_key_masked?: string
    api_key_configured?: boolean
  }) | null
  /** 项目级返工次数覆盖（1~10，-1 为不上限）；null = 跟随全局 review_cfg.max_review_rounds */
  review_max_rounds?: number | null
  /** 项目级调试主机白名单追加；null = 仅用全局 allowed_hosts */
  debug_allowed_hosts?: string[] | null
  /** 代码提交与合并开关：任务完成后是否自动 commit 并 merge 到主分支；null = 跟随全局（全局默认 false 关闭） */
  commit_and_merge?: boolean | null
  commit_and_merge_effective?: boolean
  /** 项目级 opt-in：合并前在目标 worktree 执行一次复测；默认关闭 */
  premerge_test_enabled?: boolean
  /** 合并前复测命令的 argv；null = 未配置 */
  premerge_test_command?: string[] | null
  /** 合入前 CI 门禁（lint / 类型 / 构建 / 测试）；null = 未配置 */
  ci?: {
    enabled: boolean
    steps: { name: string; command: string[]; timeout_seconds: number; required: boolean }[]
  } | null
  /** 确定性质量门（VAL-01）；null = 未配置 */
  quality_gate?: {
    enabled: boolean
    fail_on: 'major' | 'blocker'
    exclude: string[]
    cve_mode?: 'off' | 'auto' | 'online' | 'offline'
    cve_snapshot?: string
  } | null
  /** 项目级代码图谱覆盖（CTX-01）；null = 跟随全局 */
  code_graph?: {
    enabled?: boolean
    max_files?: number
    max_file_kb?: number
  } | null
  /** 项目级重规划覆盖（ORC-01）；null = 跟随全局 */
  replan?: {
    enabled?: boolean
    max_replans?: number
    time_multiplier?: number
  } | null
  /** 外部知识引用（轻量引用注入）：索引进系统提示词，按需 read_knowledge 读取 */
  knowledge_refs?: KnowledgeRefT[]
  /** 编码执行器：builtin（内部 LLM 工具循环）| external（本机 Harness） */
  runner?: 'builtin' | 'external'
  /** external 时引用的顶层 harnesses 注册表名称 */
  harness?: string
  /** 项目级提交身份覆盖（null = 继承全局） */
  git_author_name?: string | null
  git_author_email?: string | null
  /** 审查门生效状态（后端两级解析）：开关/模型/返工上限/互斥冲突提示 */
  review?: {
    enabled_effective: boolean
    model_configured: boolean
    effective_model: string
    api_key_masked: string
    effective_max_rounds: number
    warning: string
  }
  /** 项目专属模型绑定（部分覆盖全局 llm）；null = 未绑定；
   * api_key 只回掩码（api_key_masked + api_key_configured），绝不下发明文（安全审计 H2） */
  llm?: (Record<string, string> & {
    api_key_masked?: string
    api_key_configured?: boolean
  }) | null
  /** 远程仓库绑定（Issues 导入）；null = 未绑定；认证 token 与账号密码二选一；
   * auto_pull_interval 为定时自动拉取间隔（秒），缺省 = 仅手动拉取。
   * token/password 只回掩码与「已配置」标记，绝不下发明文（安全审计 H2） */
  repo?: { url: string; username?: string; provider?: string; api_base?: string
           auto_pull_interval?: number
           token_masked?: string; token_configured?: boolean
           password_masked?: string; password_configured?: boolean } | null
  /** 项目级工具开关覆盖 {工具名: bool}；null = 跟随全局 tools_cfg */
  tools?: Record<string, boolean> | null
  /** 项目级访问权限覆盖；null = 跟随全局 permissions_cfg.mode */
  permission_mode?: PermissionMode | null
  /** 当前生效的访问权限模式（后端解析：项目覆盖 ?? 全局） */
  permission_mode_effective?: PermissionMode
  /** 定时拉取 Issues 状态（repo.auto_pull_interval 启用时非空） */
  issue_auto_pull?: { interval: number; imported?: number; skipped?: number
                      total?: number; last_error?: string } | null
  /** 第三方任务源（公开形态；同步状态在 sync 字段里） */
  task_sources?: TaskSourceT[]
  /** 程序自更新状态机 */
  update?: {
    phase: 'idle' | 'checking' | 'latest' | 'available' | 'downloading'
           | 'applying' | 'restarting' | 'error'
    message?: string
    current?: string
    latest?: string
    notes?: string
    asset_name?: string
    percent?: number
    install_log_tail?: string
    target_version?: string | null
  }
  is_git_repo: boolean
  /** 含 gitlink/嵌套 Git 仓库时列出路径；该模式回退主工作区串行执行 */
  nested_gitlinks?: string[]
  guide_file_path: string
  guide_exists: boolean
  tasks: TaskT[]
  parse_errors: { id: string; path: string; error: string }[]
  archived: TaskT[]
}

export interface SkillT {
  name: string
  description: string
  scope: string      // 'global' 或项目名
  enabled: boolean
  path: string
  origin: string     // 'created'=本程序新建（可硬删除）；'imported'=外部导入（只能移除）
  error: string
}

/** 访问权限模式：变更前询问 / 自主模式（仅高风险询问）/ 完全访问（不询问） */
export type PermissionMode = 'ask_on_change' | 'autonomous' | 'full_access'

/** 一条挂起的人工审批请求（GET /api/state 的 approvals 字段） */
export interface ApprovalT {
  id: string
  project: string
  task_id: string
  tool: string
  args_preview: string
  mode: PermissionMode
  created_at: number
  waited_seconds: number
}

/** 一条挂起的合入前风险审批（GET /api/state 的 risk_approvals 字段） */
export interface RiskApprovalT {
  id: string
  project: string
  task_id: string
  title: string
  risk_level: 'low' | 'medium' | 'high'
  reasons: string[]
  files: string[]
  additions: number
  deletions: number
  branch: string
  commit: string
  digest: string
  requested_by: string
  created_at: number
  timeout_seconds: number
  waited_seconds: number
  status: string
  /** single = Phase 1 看板会话；quorum = 外部 Provider 会签 */
  mode?: 'single' | 'quorum'
  provider?: string
  provider_type?: string
  required?: number
  approved_count?: number
  approvers?: {
    email: string
    provider?: string
    id?: string
    name?: string
    decision?: string
    at?: string
  }[]
  expires_at?: number
  external_url?: string
}

/** 一条任务评论（tasks/.comments/<id>.jsonl 的一行） */
export interface TaskCommentT {
  id: string
  task_id: string
  author: { type: 'human' | 'agent' | 'system'; id: string; name: string }
  body: string
  mentions: string[]
  reply_to: string
  /** 本条是对哪个成员的 @ 的回复 */
  mention_of: string
  run_id: string
  /** comment = 普通评论；其余为审批/系统记录 */
  kind: 'comment' | 'approval_request' | 'approval_decision' | 'approval_reminder' | 'mention_status'
  created_at: string
  /** approval_decision 用 */
  decision?: 'approved' | 'rejected' | 'timeout'
  source?: string
  by?: string
}

/** 可被 @ 的项目小组成员 */
export interface MentionMemberT {
  id: string
  name: string
  role: string
  icon: string
}

export interface TaskApprovalCfgT {
  enabled: boolean
  timeout_minutes: number
  timeout_action: 'block' | 'reject' | 'remind'
}

/** 一个挂起中的任务级人工审批（执行前） */
export interface TaskApprovalT {
  project: string
  id: string
  title: string
  priority: string
  assignee: string
  requested_at: string
  requested_by: string
  /** 超时时刻（ISO）；空 = 不超时 */
  timeout_at: string
  /** 触发依据 */
  source: string
}

/** GET /api/task/comments 的响应 */
export interface TaskCommentsRespT {
  ok: boolean
  comments: TaskCommentT[]
  members: MentionMemberT[]
  /** 正在征求中的 (评论, 成员) 对 */
  inflight: { comment_id: string; member_id: string }[]
  /** 任务处于等待审批时的请求信息；否则 null */
  approval: TaskApprovalT | null
  status: TaskStatus
  requires_human_approval: boolean | null
  task_approval_cfg: TaskApprovalCfgT
}

/** 一条项目群聊消息（tasks/.chat/project.jsonl 的一行） */
export interface ProjectChatMessageT {
  id: string
  project: string
  author: { type: 'human' | 'agent' | 'system'; id: string; name: string }
  body: string
  mentions: string[]
  /** message = 人类消息；task_created = 系统建任务确认；progress = 进度回答；system = 一般说明 */
  kind: 'message' | 'task_created' | 'progress' | 'system'
  task_id: string
  created_at: string
}

/** GET /api/project/chat 的响应 */
export interface ProjectChatRespT {
  ok: boolean
  messages: ProjectChatMessageT[]
  members: MentionMemberT[]
  last: { count: number; last_at: string; last_body: string }
}

/** 一个外部审批 Provider（/api/state.approval_providers；secret 只回掩码） */
export interface ApprovalProviderT {
  type: 'gitlab' | 'github' | 'feishu' | 'dingtalk' | 'fake'
  base_url?: string
  project_id?: string
  repo?: string
  app_id?: string
  approval_code?: string
  app_key?: string
  process_code?: string
  originator_user_id?: string
  dept_id?: number
  form_widget_id?: string
  form_component_values?: { name: string; value: string }[]
  verify_tls?: boolean
  timeout_seconds?: number
  token_masked?: string
  token_configured?: boolean
  callback_secret_masked?: string
  callback_secret_configured?: boolean
  app_secret_masked?: string
  app_secret_configured?: boolean
}

/** 一条模型用量记录（任务级台账，logs/usage.jsonl；kind=task/review） */
export interface UsageEntryT {
  at: string
  project: string
  task_id: string
  outcome: string
  turns: number
  prompt_tokens: number
  completion_tokens: number
  model: string
  kind?: string
}
export interface UsageAggT {
  tasks: number
  turns: number
  prompt_tokens: number
  completion_tokens: number
}
/** 角色明细一条（「按 Agent 角色用量」展开行；与聚合行同源台账） */
export interface UsageRoleEntryT {
  at: string
  project: string
  task_id: string
  outcome: string
  kind: string
  turns: number
  prompt_tokens: number
  completion_tokens: number
  model: string
  agent_name: string
}
/** 模型用量聚合：总体 + 各项目 + 按角色 + 近 14 天逐日 + 最近记录 */
export interface UsageT {
  total: UsageAggT
  projects: (UsageAggT & { name: string; last_at?: string })[]
  /** 按角色聚合；小组模式每个角色带 members 成员明细 */
  roles?: (UsageAggT & { role: string; members?: (UsageAggT & { role: string; agent: string })[] })[]
  days: (UsageAggT & { date: string })[]
  recent: UsageEntryT[]
}

/** ORC-01 计划快照 / 重规划历史（/api/replan） */
export interface ReplanHistoryT {
  parent_id: string
  project?: string
  created_at: string
  tasks: number
  failures: number
  replan_count: number
  history: {
    at?: string
    trigger?: string
    failed?: string
    signature?: string
    downstream?: string[]
    replan_task?: string
    result?: string
  }[]
  task_list: {
    id: string
    title: string
    assignee: string
    depends_on: string[]
    estimate_minutes: number | null
  }[]
}

/** OBS-01 闭环指标（/api/metrics；字段只增不改） */
export interface MetricsT {
  version: string
  window: { days: number; since: string; until: string }
  definitions: Record<string, string>
  totals: {
    runs: number
    done: number
    cancelled: number
    cancel_rate: number
    reviewed: number
    review_fail: number
    review_fail_rate: number
    p95_seconds: number | null
    unit_cost_cny: number | null
    throughput_per_day: number
    waiting_time_seconds: number | null
    usage: {
      records: number
      prompt_tokens: number
      completion_tokens: number
      cached_tokens: number
      cache_hit_rate: number
      cost_cny: number
      cost_usd?: number
    }
  }
  daily: {
    date: string
    done: number
    cancelled: number
    reviewed: number
    review_fail: number
    prompt_tokens: number
    completion_tokens: number
    cached_tokens: number
    cache_hit_rate: number
    cost_cny: number
    cost_usd?: number
  }[]
  projects: Record<string, unknown>[]
  comparison?: {
    throughput_delta: number
    rework_rate_delta: number
    cancel_rate_delta: number
    p95_delta_seconds: number | null
    warnings: string[]
  }
}

export interface EvalManifestSummaryT {
  name: string
  version: number
  baseline: string
  project: string
  tasks: number
  blind: number
  heldout: number
  path: string
}

export interface EvalReportRowT {
  id: string
  kind: string
  split: string
  task_id: string
  baseline: string
  outcome: string
  review_verdict: string
  acceptance: { command: string[]; passed: boolean; exit_code: number | null
    output: string; duration_seconds: number }[]
  success: boolean
  reason: string
  manual_revision_minutes: number
  waiting_minutes: number
}

export interface EvalReportT {
  format: string
  generated_at: string
  eval: string
  version: number
  manifest_sha256: string
  baseline: string
  project: string
  summary: {
    tasks: number
    success: number
    success_rate: number
    blind: { tasks: number; success: number; success_rate: number }
    heldout: { tasks: number; success: number; success_rate: number }
    manual_revision_minutes_total: number
    waiting_minutes_total: number
    manual_success_rate: number | null
    manual_revision_minutes: number | null
  }
  tasks: EvalReportRowT[]
  warnings: string[]
}

export interface EvalJobT {
  id: string
  status: 'running' | 'done' | 'error'
  project: string
  manifest: string
  started_at: string
  finished_at?: string
  error?: string
  report?: EvalReportT
}

export interface AlertRuleT {
  enabled: boolean
  channels: string[]
  cooldown_seconds: number
  repeat_interval_seconds: number
  max_repeats: number
  projects: string[]
  priorities: string[]
}

export interface AlertsCfgT {
  enabled: boolean
  scan_seconds: number
  max_per_minute: number
  language: string
  email: {
    enabled: boolean
    smtp_host: string
    smtp_port: number
    security: string
    username: string
    from: string
    to: string[]
    subject_prefix: string
    verify_tls: boolean
    timeout_seconds: number
    password_masked: string
    password_configured: boolean
  }
  webhook: {
    enabled: boolean
    verify_tls: boolean
    timeout_seconds: number
    headers: Record<string, string>
    url_configured: boolean
    url_masked: string
    secret_masked: string
    secret_configured: boolean
  }
  rules: Record<string, AlertRuleT>
}

export interface AlertDeliveryT {
  at: string
  kind: string
  channel: string
  ok: boolean
  error: string
  project: string
  task_id: string
}

export interface AppStateT {
  version: string
  config_path: string
  /** 已注册的任务源适配器类型（绑定来源时渲染类型下拉） */
  task_source_types?: { type: string; key: string; label: string }[]
  /** 凭据后端：keyring=OS 凭据库；file=0600 headless 降级；env=只读注入 */
  secret_store?: {
    backend: string
    /** keyring 条目的数据目录作用域（数据目录短哈希）；凭据库未初始化时没有这个字段 */
    scope?: string
    file: string
    file_secret: boolean
    file_mode: string
    secure_backend: boolean
    read_only: boolean
  }
  /** 命令/LSP Runner 健康（15s 缓存；未配置时 configured=false = 本地模式） */
  runner_health?: {
    configured: boolean
    available: boolean | null
    mode: string
    label: string
    root: string
    jobs: number
    latency_ms: number
    error: string
    checked_at: number
    /** Runner 模式下项目代码能否留在 App 进程内执行：allowed / denied；本地模式为空串 */
    app_side_exec: string
  }
  /** 程序自更新状态机（与 ProjectT.update 同构；看板轮询取这里） */
  update?: ProjectT['update']
  /** 上次升级结果：后端一次性曝光（读后即清）；ok=false 时弹窗并已自动打开安装日志 */
  update_result?: { ok: boolean; message?: string } | null
  /** 当前配置模型 → 厂商模型列表回报的档位能力（仅含被配置引用的模型） */
  model_capabilities?: Record<string, ModelTierCapabilityT>
  llm: {
    provider: 'openai' | 'anthropic'
    model: string
    base_url: string
    key_configured: boolean
    /** 掩码回显（如 sk-1…abcd），绝不返回明文（安全审计 H2） */
    api_key_masked: string
    temperature: number
    max_tokens: number
    max_context_tokens: number
    enable_thinking: boolean
    /** 模型推理档位：空=不传；取值来自厂商模型列表回报 */
    reasoning_effort?: string
    timeout_seconds: number
    /** 厂商故障（429/5xx/超时/网络）原地重试次数（不含首次） */
    retry_count: number
    /** 每次重试前最短冷却秒数（0 = 内置指数退避） */
    retry_cooldown_seconds: number
    /** 扩展请求体（OpenAI 兼容）：逐键合并进 chat/completions 请求 */
    extra_body?: Record<string, unknown> | null
    /** 工具调用协议：native=原生 function calling；text=文本协议兜底 */
    tool_protocol?: 'native' | 'text'
  }
  /** 全局审查（Review Agent）配置：model_configured=false = 审查未启用默认态 */
  review_cfg: {
    enabled: boolean
    tool_protocol?: 'native' | 'text'
    enable_thinking?: boolean
    reasoning_effort?: string
    model_configured: boolean
    provider: 'openai' | 'anthropic'
    model: string
    base_url: string
    api_key_masked: string
    max_turns: number
    max_review_rounds: number
    allow_test_commands: boolean
    squash_merge: boolean
    security_enabled?: boolean
    security_fail_on?: 'major' | 'blocker'
    max_issues?: number
    require_evidence?: boolean
    require_rework_verification?: boolean
    verify_repro?: boolean
  }
  scheduler: {
    running: boolean
    cycles_done: number
    last_cycle_at: string
    next_cycle_at: string
    interval_seconds: number
    last_cycle_stats: Record<string, number>
  }
  scheduler_cfg: { interval_seconds: number; max_parallel_agents: number }
  /** 子代理并发预算：max_parallel/adaptive 为配置值，pools 为运行时实际生效值 */
  subagent_cfg?: {
    max_parallel: number
    adaptive: boolean
    pools?: {
      key: string
      limit: number
      max_limit: number
      in_flight: number
      adaptive: boolean
      shrink_count: number
    }[]
  }
  web_cfg: { host: string; port: number; open_browser: boolean; auth_enabled: boolean
    cors_origins: string[]; trusted_proxies: string[]; public_url: string }
  update_cfg: {
    repo: string
    /** 掩码回显（如 ghp_…abcd），绝不返回明文（安全审计 H2） */
    token_masked: string
    token_configured: boolean
    auto_check: boolean
    channel?: 'latest' | 'stable'
  }
  /** 任务结束提醒开关（完成/受阻时提示音 + 系统通知；cancelled 不提醒） */
  notify_cfg: { sound: boolean; system: boolean }
  /** 外部告警（邮件 / Webhook）：密码与 URL 只回掩码 */
  alerts_cfg?: AlertsCfgT
  alerts_status?: {
    enabled: boolean
    queue: number
    last_error: string
    recent: AlertDeliveryT[]
    channels: { email: boolean; webhook: boolean }
  }
  /** 数据脱敏设置（发送模型厂商前本地掩除敏感信息；处理只在内存、任务结束即清除） */
  masking_cfg: {
    enabled: boolean
    /** 键值对增强规则（api_key=xxx 等）：误伤面大，默认关 */
    enhanced_rules: boolean
    /** 自定义脱敏正则列表（整段匹配替换） */
    custom_patterns: string[]
  }
  logging: { level: string; file: string; retention_days: number; max_total_mb: number }
  /** 运行台账（V1-R1）：dir 为空 = 配置文件同级 runs/ */
  runlog?: {
    enabled: boolean
    dir: string
    retention_days: number
    max_total_mb: number
  }
  /** 目录迁移进度：state=running 时前端锁定台账设置与回放按钮 */
  runlog_migration?: RunLogMigrationT
  /** 预算硬闸：限额/单价 + 各项目今日用量。单价按行可标币种（缺省人民币；
   *  usd 行按 usd_to_cny 折算成人民币计入上限）；cost_usd 为原生美元小计（仅对账展示） */
  budget_cfg?: {
    enabled: boolean
    max_tokens_per_task: number
    max_tokens_per_project_per_day: number
    max_cost_per_task_cny: number
    usd_to_cny?: number
    /** 汇率来源：auto 自动获取（中国货币网中间价，备用 jsDelivr）/ manual 手动 */
    usd_to_cny_source?: 'auto' | 'manual'
    /** 当前生效汇率（只读缓存，不触发网络请求） */
    usd_to_cny_live?: { rate: number; source: string; label: string; stale: boolean; fetched_at?: number | null }
    prices: Record<string, { prompt?: number; completion?: number; cache?: number; currency?: 'cny' | 'usd' }>
  }
  budget_today?: Record<string, {
    date?: string
    prompt_tokens?: number
    completion_tokens?: number
    total_tokens?: number
    cost_cny?: number
    cost_usd?: number
  }>
  /** 熔断停机（V1-R4）：阈值配置；各项目状态在 ProjectT.health */
  resilience_cfg?: {
    enabled: boolean
    max_consecutive_failures: number
    window_minutes: number
    max_failure_rate: number
    min_samples: number
    auto_resume: boolean
  }
  /** 统一出口白名单（V1-R6）：配置 + 当前策略状态 */
  egress_cfg?: {
    mode: string
    extra_hosts: string[]
    audit: boolean
  }
  egress_status?: EgressStatusT
  /** 存储目标注册表（备份/归档共用）：密钥只出掩码不出明文 */
  storage_targets?: Record<string, {
    type: 'local' | 'webdav' | 's3'
    dir: string
    url: string
    username: string
    password_masked: string
    endpoint: string
    bucket: string
    region: string
    access_key_masked: string
    secret_key_masked: string
    session_token_masked: string
  }>
  /** 配置备份（S2）：target = storage_targets 目标名，local 为内置 */
  backup_cfg?: {
    enabled: boolean
    target: string
    keep_last: number
    schedule_enabled: boolean
    schedule_interval: number
    schedule_unit: string
  }
  /** 项目归档（评估⑤） */
  archive_cfg?: { enabled: boolean; target: string; include_runs: boolean; keep_last: number }
  /** 全局 Agent 工具开关：只含显式设置过的项，未列出的工具默认启用 */
  tools_cfg: Record<string, boolean>
  /** 可开关工具目录（名称+中文描述+所属组；finish 为协议工具不在其中） */
  tools_catalog: {
    name: string
    description: string
    group?: string | null
    category?: string | null
    is_mutating?: boolean
    is_risky?: boolean
    default_off?: boolean
  }[]
  /** 工具组映射字典 */
  tool_groups?: Record<string, string[]>
  /** 工具业务功能分类定义 */
  tool_categories?: {
    key: string
    label: string
    icon: string
    description: string
    tools: string[]
  }[]
  /** 默认关闭的工具清单（如本地调试相关工具） */
  default_off_tools?: string[]
  /** 本地调试配置（Chrome/Edge 与后台服务） */
  local_debug_cfg?: {
    browser: 'auto' | 'chrome' | 'edge'
    browser_executable: string
    headless: boolean
    allowed_hosts: string[]
    navigation_timeout_seconds: number
    service_ready_timeout_seconds: number
    max_services: number
    artifacts_retention_days: number
  }
  /** Git 自动化工作流配置：任务完成后的提交与合并策略 */
  git_cfg?: {
    commit_and_merge: boolean
    /** Agent 自动提交身份（空 = 跟随环境 git config） */
    author_name: string
    author_email: string
  }
  /** 全局访问权限：模式 + 审批超时（分钟） */
  permissions_cfg: { mode: PermissionMode; timeout_minutes: number }
  /** 通用 Harness 注册表（名称 → 启动契约）；默认空 = 全部 builtin */
  harnesses?: Record<string, {
    executable: string
    args: string[]
    input: 'stdin' | 'prompt_file'
    output: 'jsonl' | 'text'
    timeout_seconds: number
    model_identity: string
    reports_usage: boolean
  }>
  /** 操作级风险策略（SEC-02）：六档风险决策 + 额外拒绝 glob */
  operation_policy_cfg: {
    enabled: boolean
    rules: Record<string, 'allow' | 'ask' | 'deny'>
    deny_patterns: string[]
  }
  /** 任务级事务沙盒（SEC-01 MVP）：仅 worktree 文件回滚 */
  transactional_sandbox_cfg?: {
    enabled: boolean
    mode: 'worktree'
    rollback_on: string[]
  }
  /** 最小权限执行层（SEC-03）：环境净化 + 可选命令前缀 */
  exec_sandbox_cfg?: {
    enabled: boolean
    scrub_env: boolean
    env_deny_patterns: string[]
    env_allow: string[]
    command_prefix: string[]
    /** Windows 原生沙箱（SEC-06） */
    windows?: {
      enabled: boolean
      profile: string
      grant_project_acl: boolean
      grant_paths: string[]
      job_memory_mb: number
      job_process_limit: number
      mode: string
      localuser_name: string
      network_mode: string
      network_allow: string[]
    }
  }
  /** 代码图谱（CTX-01）：索引开关与上限 */
  code_graph_cfg?: {
    enabled: boolean
    max_files: number
    max_file_kb: number
  }
  /** 可选 LSP 语义层（multilspy） */
  lsp_cfg?: {
    enabled: boolean
    timeout_seconds: number
    max_results: number
    languages: string[]
  }
  /** 动态重规划（ORC-01）：触发开关、次数与耗时倍数 */
  replan_cfg?: {
    enabled: boolean
    max_replans: number
    time_multiplier: number
  }
  /** 当前挂起的人工审批请求（5s 轮询刷新；处理后条目消失） */
  approvals: ApprovalT[]
  /** 外部审批 Provider 注册表（secret 只回掩码） */
  approval_providers: Record<string, ApprovalProviderT>
  /** email ↔ Provider 身份映射（quorum 计数唯一口径） */
  approvers: Record<string, Record<string, string>>
  /** 合入前风险审批配置（全局） */
  risk_approval_cfg: {
    enabled: boolean
    policy: Record<'low' | 'medium' | 'high', 'off' | 'single' | 'quorum'>
    timeout_minutes: number
    extra_high_risk_paths: string[]
    provider: string
    quorum: Record<string, number>
    allowed_approvers: Record<string, string[]>
    callback_url: string
    poll_interval_seconds: number
  }
  /** 当前挂起的合入前风险审批请求 */
  risk_approvals: RiskApprovalT[]
  /** 任务级人工审批门（执行前）：配置 + 挂起中的任务 */
  task_approval_cfg: TaskApprovalCfgT
  task_approvals: TaskApprovalT[]
  /** 评论区 @Agent：配置 */
  task_comments_cfg: { enabled: boolean; max_concurrent: number; max_per_task: number
    max_per_task_daily: number; max_turns: number }
  /** 全局命令白名单开关：只含显式设置过的项，未列出的命令默认放行 */
  commands_cfg: Record<string, boolean>
  /** 默认命令白名单目录（逐命令开关用，含通配符模式如 gradle*） */
  commands_catalog: string[]
  /** 命令生态分类定义列表 */
  command_categories?: {
    key: string
    label: string
    icon: string
    description: string
    commands: string[]
  }[]
  /** 全局 Agent 角色预设池（多模型项目小组自由引用） */
  agent_profiles?: Record<string, AgentProfileT>
  /** 内置角色元数据 */
  built_in_roles?: Record<string, BuiltInRoleInfoT>
  /** 各角色内置标准职责规范提示词模版 (类似 AGENT.md) */
  role_prompt_templates?: Record<string, string>
  /** Agent 子进程自定义环境变量（代理 / 国内镜像，注入 run_command） */
  env_cfg: Record<string, string>
  /** 任务启动时是否把缺失的工具目录写入用户 PATH（只增不删，可手动改回） */
  env_path_autofix?: boolean
  /** 镜像源管理：类别表（kind=proxy 的类别参与「应用最快源」写 env.vars） */
  mirror_categories: MirrorCategoryT[]
  /** 各类别源清单：内置在前、用户添加在后，含启用态（disabled 的 enabled=false） */
  mirrors_catalog: Record<string, MirrorRowT[]>
  /** 用户镜像配置：custom 按类别分组的添加源；disabled 为禁用源 URL */
  mirrors_cfg: { custom: Record<string, string[]>; disabled: string[] }
  /** 测速结果边车：tested_at 为空串 = 从未测速；results 值 null = 探测失败 */
  mirror_speeds: { tested_at: string; results: Record<string, number | null> }
  /** 模型用量台账聚合（「用量」页签） */
  usage: UsageT
  app_autostart: { enabled: boolean; supported?: boolean }
  skills_dir: string
  skills: SkillT[]
  projects: ProjectT[]
  log_tail: string
}

export interface ModelTierCapabilityT {
  supported: boolean
  param: string
  values: string[]
  needs_thinking: boolean
  source?: string
}

export interface ModelInfo {
  id: string
  context_window: number | null
  max_output_tokens: number | null
  tier?: ModelTierCapabilityT
}

/** 镜像源类别（go_dist=Go 安装包 / goproxy / npm / pip / node_dist / jdk / python_dist） */
export interface MirrorCategoryT {
  key: string
  label: string
  kind: 'dist' | 'proxy'
  env_var: string
}

/** 一个镜像源行：builtin=内置（不可删只可禁用）；test_url 为测速探测地址 */
export interface MirrorRowT {
  url: string
  label: string
  builtin: boolean
  enabled: boolean
  test_url: string
}

export interface DirListing {
  ok: boolean
  path: string
  parent: string | null
  dirs: string[]
  /** 目录下的文件（完整路径）；文件选择模式用 */
  files?: string[]
  note?: string
}

// Windows 回环偶发连接重置 / 看板重启瞬间，fetch 会抛 TypeError("Failed to
// fetch")——网络层失败转成人话；GET 是幂等读，自动重试一次
const NET_ERR = () => tNow('无法连接看板服务（可能正在重启），请刷新页面重试')

function isNetErr(e: unknown): boolean {
  return e instanceof TypeError  // fetch 的网络层失败统一是 TypeError
}

// ---- 登录鉴权：401 全局回调（store 注册后把应用切到未登录态，登录层接管） ----
export class UnauthorizedError extends Error {
  constructor() { super(tNow('未登录或会话已过期')) }
}

// 任务并发保存冲突（后端 409 Conflict）：携带服务端最新任务内容，
// 由任务弹窗弹「保留我的修改 / 采用最新状态」冲突解决交互
export class ConflictError extends Error {
  latestTask: Record<string, any>
  constructor(message: string, latestTask: Record<string, any>) {
    super(message)
    this.latestTask = latestTask
  }
}

let onUnauthorized: (() => void) | null = null
export function setUnauthorizedHandler(fn: () => void): void { onUnauthorized = fn }

function handle401(r: Response, path: string): void {
  // /api/login 的 401 是「密码错误」，属正常业务反馈，不触发全局登出
  if (r.status === 401 && path !== '/api/login') onUnauthorized?.()
}

// ---- Cookie + Bearer Token 双轨鉴权（移动端远程访问）：登录响应体里的
// token 持久化到 localStorage，每次请求附加 Authorization: Bearer——iOS Safari
// 等移动浏览器在反代/切网/息屏后极易丢 Cookie，token 是第二凭证
const AUTH_TOKEN_KEY = 'orcsyAuthToken'
export function getAuthToken(): string {
  // 双层读取：记住设备 → localStorage；未记住 → sessionStorage（Cookie 仍是主凭证）
  return localStorage.getItem(AUTH_TOKEN_KEY)
      || sessionStorage.getItem(AUTH_TOKEN_KEY) || ''
}
export function setAuthToken(t: string, persistent = true): void {
  localStorage.removeItem(AUTH_TOKEN_KEY)
  sessionStorage.removeItem(AUTH_TOKEN_KEY)
  if (!t) return
  // persistent=true：用户勾选了「记住这台设备」→ localStorage 跨浏览器会话保存；
  // false：仅 sessionStorage（随标签页结束消失）——两种存储都按源严格隔离，
  // 主凭证始终是服务端的 HttpOnly Cookie（XSS 不可读）
  ;(persistent ? localStorage : sessionStorage).setItem(AUTH_TOKEN_KEY, t)
}
export function clearAuthToken(): void {
  localStorage.removeItem(AUTH_TOKEN_KEY)
  sessionStorage.removeItem(AUTH_TOKEN_KEY)
}

function authHeaders(): Record<string, string> {
  const t = getAuthToken()
  return t ? { Authorization: `Bearer ${t}` } : {}
}

async function post(path: string, body: unknown): Promise<any> {
  let r: Response
  try {
    r = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...authHeaders() },
      body: JSON.stringify(body),
    })
  } catch {
    throw new Error(NET_ERR())
  }
  handle401(r, path)
  const j = await r.json().catch(() => ({}))
  if (r.status === 409 || j.conflict === true) {
    throw new ConflictError(j.message || '任务已被其他终端或后台 Agent 修改', j.latest_task || {})
  }
  if (!r.ok || j.ok === false) throw new Error(j.message || j.error || `HTTP ${r.status}`)
  return j
}

async function get(path: string): Promise<any> {
  let last: unknown
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const r = await fetch(path, { headers: authHeaders() })
      handle401(r, path)
      const j = await r.json().catch(() => ({}))
      if (!r.ok || j.ok === false) throw new Error(j.message || j.error || `HTTP ${r.status}`)
      return j
    } catch (e: unknown) {
      if (!isNetErr(e)) throw e  // 业务错误直接抛，不重试
      last = e
      await new Promise(res => setTimeout(res, 250))
    }
  }
  throw new Error(NET_ERR())
}

/** 运行台账（V1-R1）：一次任务执行的结构化留痕 */
export interface RunSummaryT {
  run_id: string
  project: string
  task_id: string
  role: string
  agent_name: string
  model: string
  started_at: string
  finished_at: string
  outcome: string
  exit_reason: string
  event_count: number
  review_verdict: string
  commit: string
  tokens: { prompt_tokens?: number; completion_tokens?: number }
  turns: number
}

export interface RunEventT {
  seq: number
  ts: string
  type: string
  actor: string
  data: Record<string, any>
}

export interface RunReviewIssueT {
  file?: string
  line?: number | null
  severity?: string
  message?: string
  pre_existing?: boolean
  verified?: boolean
  verification?: string
  issue_id?: string
  fingerprint?: string
  criterion?: string
  evidence?: string
  repro_command?: string[]
  repro_verified?: boolean | null
  repro_detail?: string
  rebuttal?: string
  disposition?: string
  disposition_reason?: string
  disposition_actor?: string
  disposition_at?: string
}

export interface RunDetailT {
  ok: boolean
  meta: Record<string, any>
  events: RunEventT[]
  event_total: number
  offset: number
  artifacts: { name: string; size: number }[]
  review_issues?: RunReviewIssueT[]
  review_summary?: string
  review_verdict?: string
}

/** SEC-01 任务事务：进程/端口台账与人工回滚 */
export interface TaskTransactionRecordT {
  transaction_id: string
  status: string
  reason?: string
  base_commit: string
  head_after?: string
  restored_files?: number
  removed_files?: number
  processes_killed?: number
  ports_released?: number
  isolation?: string
  started_at?: string
  finished_at?: string
  error?: string
  processes?: Record<string, any>[]
  ports?: number[]
}

export interface TaskTransactionInfoT {
  ok: boolean
  exists: boolean
  run_id?: string
  transaction?: TaskTransactionRecordT
  status?: string
  rollbackable?: boolean
  worktree_exists?: boolean
  running?: boolean
  reason?: string
}

/** 运行台账目录迁移（V1-R1）：后台线程状态与进度 */
export interface RunLogMigrationT {
  state: 'idle' | 'running' | 'done' | 'failed'
  old_root: string
  new_root: string
  total_runs: number
  done_runs: number
  total_bytes: number
  done_bytes: number
  current: string
  percent: number
  started_at: string
  finished_at: string
  error: string
}

/** 写操作审计（V1-R5） */
export interface AuditEntryT {
  ts: string
  action: string
  actor: string
  ip: string
  target: string
  result: string
  detail: string
}

/** 每轮模型调用的吞吐/缓存指标（OBS-04） */
export interface ActivityMetricsT {
  prompt_tokens: number
  completion_tokens: number
  cached_tokens: number
  cache_write_tokens: number
  duration_ms: number
  /** 输入 token / 秒（总请求平均） */
  input_tps: number
  /** 输出 token / 秒（总请求平均） */
  output_tps: number
  /** cached_tokens / prompt_tokens（0~1） */
  cache_hit_rate: number
}

/** 实时 Agent 行动轨迹（OBS-04）：单个动作步骤 */
export interface ActivityStepT {
  id: string
  seq: number
  action: string
  tool: string
  target: string
  status: string
  at: string
  started_at: string
  finished_at: string
  duration_ms: number | null
  summary: string
  turn?: number
  elapsed_ms?: number
  metrics?: ActivityMetricsT
}

/** 实时 Agent 行动轨迹：一个执行/审查/子代理 */
export interface ActivityAgentT {
  agent_id: string
  project: string
  task_id: string
  task_title: string
  run_id: string
  agent_kind: string
  role: string
  agent_name: string
  model: string
  parent_agent_id: string | null
  display_name: string
  focus: string
  status: string
  phase: string
  turn: number
  started_at: string
  updated_at: string
  current: ActivityStepT | null
  last_result: { ok: boolean; summary: string; duration_ms: number | null; status: string } | null
  last_model_metrics?: ActivityMetricsT | null
  steps: ActivityStepT[]
  is_recent?: boolean
  ended_ago_ms?: number
}

/** 实时 Agent 行动轨迹快照（GET /api/activity） */
export interface ActivitySnapshotT {
  ok: boolean
  revision: number
  server_time: string
  summary: {
    active_agents: number
    active_tasks: number
    active_projects: number
    waiting_approval: number
    recent_agents?: number
    truncated?: boolean
  }
  agents: ActivityAgentT[]
}

/** 统一出口白名单（V1-R6）：当前策略 + 进程内放行/拒绝计数 */
export interface EgressStatusT {
  mode: string
  audit: boolean
  extra_hosts: string[]
  derived_hosts: string[]
  runtime_hosts: { host: string; purpose: string; ts: string }[]
  allowed: number
  denied: number
  last_denied: { ts: string; host: string; purpose: string }[]
}

export const api = {
  /** 全量状态；summary=true 移动端轻量摘要（省略日志尾部与归档，省流量省电） */
  state: (summary = false): Promise<AppStateT> =>
    get(summary ? '/api/state?summary=true' : '/api/state'),
  /** 轻量日志尾部（移动端日志区展开期间的实时刷新用，只回 60KB 日志） */
  logs: (): Promise<{ ok: boolean; log_tail: string }> => get('/api/logs'),
  /** 实时 Agent 行动轨迹（OBS-04）：独立轻量轮询端点 */
  activity: (p: { project?: string; include_recent?: boolean; max_steps?: number } = {}): Promise<ActivitySnapshotT> => {
    const qs = new URLSearchParams()
    if (p.project) qs.set('project', p.project)
    if (p.include_recent) qs.set('include_recent', '1')
    if (p.max_steps) qs.set('max_steps', String(p.max_steps))
    const suffix = qs.toString()
    return get(`/api/activity${suffix ? `?${suffix}` : ''}`) as Promise<ActivitySnapshotT>
  },
  /** 本机外部 CLI 预设（只读探测；用于可视化注册表一键填入） */
  harnessPresets: () => get('/api/harness/presets') as Promise<{
    ok: boolean; presets: HarnessPresetT[]; message?: string
  }>,
  /** 鉴权状态：enabled=是否配置了登录密码；authed=当前会话是否有效 */
  authStatus: () => get('/api/auth') as Promise<{
    ok: boolean; enabled: boolean; authed: boolean
  }>,
  login: (password: string, rememberMe = false) =>
    post('/api/login', { password, remember_me: rememberMe }) as Promise<{
      ok: boolean; token?: string; expires_in?: number
    }>,
  logout: () => post('/api/logout', {}),
  scan: () => post('/api/scan', {}),
  /** 清理 Windows 沙箱痕迹（ACL/临时目录/AppContainer profile/低权限本地用户） */
  execSandboxCleanup: () => post('/api/exec-sandbox/cleanup', {}) as Promise<{
    ok: boolean
    report?: {
      supported: boolean; acls_removed: number; work_dirs_removed: number
      profile_deleted: boolean; localuser_deleted: boolean; errors: string[]
    }
  }>,
  taskFull: (project: string, id: string) =>
    get(`/api/task?project=${encodeURIComponent(project)}&id=${encodeURIComponent(id)}`) as Promise<{
      ok: boolean
      id: string
      title: string
      priority: string
      status: string
      labels: string[]
      assignee: string
      depends_on: string[]
      dep_tasks?: TaskDepT[]
      parent_id: string
      qa_round: number
      /** 执行前人工审批标注（null = 未标注，跟随全局开关） */
      requires_human_approval?: boolean | null
      comments?: { count: number; last_at: string }
      description: string
      archived: boolean
      version_token: string
      error?: string
    }>,
  /** 运行台账：某项目/某任务的 run 列表（只读回放） */
  runs: (p: { project?: string; task_id?: string; role?: string; limit?: number }) => {
    const qs = new URLSearchParams()
    if (p.project) qs.set('project', p.project)
    if (p.task_id) qs.set('task_id', p.task_id)
    if (p.limit) qs.set('limit', String(p.limit))
    return get(`/api/runs?${qs.toString()}`) as Promise<{ ok: boolean; runs: RunSummaryT[] }>
  },
  /** 某角色的用量明细（与「按 Agent 角色用量」聚合行同源同口径） */
  /** 起步评测清单模板（ECO-03）：复制后保存为项目根目录的 eval.yaml */
  evalTemplate: (): Promise<{ ok: boolean; template: string }> =>
    get('/api/eval/template') as Promise<{ ok: boolean; template: string }>,
  evalPreview: (project: string, path: string) =>
    get(`/api/eval/preview?project=${encodeURIComponent(project)}`
        + `&path=${encodeURIComponent(path)}`) as Promise<{
      ok: boolean; manifest: EvalManifestSummaryT
    }>,
  evalRun: (project: string, path: string) =>
    post('/api/eval/run', { project, path }) as Promise<{
      ok: boolean; job: EvalJobT
    }>,
  evalJob: (id: string) =>
    get(`/api/eval/job?id=${encodeURIComponent(id)}`) as Promise<{
      ok: boolean; job: EvalJobT
    }>,
  evalExport: async (id: string): Promise<Blob> => {
    const r = await fetch(`/api/eval/export?id=${encodeURIComponent(id)}`,
                          { headers: authHeaders() })
    handle401(r, '/api/eval/export')
    if (!r.ok) {
      const j = await r.json().catch(() => ({}))
      throw new Error(j.message || j.error || `HTTP ${r.status}`)
    }
    return r.blob()
  },
  metrics: (days = 30, compare = true, project = '') => {
    const qs = new URLSearchParams({ days: String(days) })
    if (compare) qs.set('compare', '1')
    if (project) qs.set('project', project)
    return get(`/api/metrics?${qs.toString()}`) as Promise<{ ok: boolean; metrics: MetricsT }>
  },
  replanHistory: (project = '', limit = 100) => {
    const qs = new URLSearchParams({ limit: String(limit) })
    if (project) qs.set('project', project)
    return get(`/api/replan?${qs.toString()}`) as Promise<{
      ok: boolean; project: string; plans: ReplanHistoryT[]
    }>
  },
  usageRoleEntries: (role: string, limit = 30) =>
    get(`/api/usage/role?role=${encodeURIComponent(role)}&limit=${limit}`) as Promise<{
      ok: boolean; role: string; entries: UsageRoleEntryT[]
    }>,
  runDetail: (project: string, runId: string, offset = 0, limit = 2000) =>
    get(`/api/runs/detail?project=${encodeURIComponent(project)}`
      + `&run_id=${encodeURIComponent(runId)}&offset=${offset}&limit=${limit}`) as Promise<RunDetailT>,
  runArtifact: async (project: string, runId: string, name: string): Promise<string> => {
    const path = `/api/runs/artifact?project=${encodeURIComponent(project)}`
      + `&run_id=${encodeURIComponent(runId)}&name=${encodeURIComponent(name)}`
    const r = await fetch(path, { headers: authHeaders() })
    handle401(r, path)
    if (!r.ok) throw new Error(`HTTP ${r.status}`)
    return r.text()
  },
  /** 运行台账目录迁移进度（迁移中每秒轮询） */
  runlogMigration: () =>
    get('/api/runlog/migration') as Promise<{ ok: boolean; migration: RunLogMigrationT }>,
  retryRunlogMigration: () =>
    post('/api/runlog/migration/retry', {}) as Promise<{ ok: boolean; migration: RunLogMigrationT }>,
  /** 统一出口白名单：当前策略与运行计数（只读） */
  egress: () => get('/api/egress') as Promise<{ ok: boolean; egress: EgressStatusT }>,
  /** 写操作审计（V1-R5）：最近记录，支持 action/actor 过滤 */
  audit: (p: { limit?: number; action?: string; actor?: string } = {}) => {
    const qs = new URLSearchParams()
    if (p.limit) qs.set('limit', String(p.limit))
    if (p.action) qs.set('action', p.action)
    if (p.actor) qs.set('actor', p.actor)
    return get(`/api/audit?${qs.toString()}`) as Promise<{ ok: boolean; entries: AuditEntryT[] }>
  },
  taskSave: (p: {
    project: string; id: string; title: string; priority: string; status: string
    labels: string[]; assignee: string; description: string; depends_on?: string[]
    /** 执行前人工审批三态：true 必等 / false 必不等 / null 或省略 = 清除标注跟随全局 */
    requires_human_approval?: boolean | null
    /** 乐观锁比对基准（编辑已有任务时必带）：与磁盘版本不符返回 409 Conflict */
    base_version?: string
    /** true=409 冲突后用户明确选择「保留我的修改」：强制覆盖落盘 */
    force_overwrite?: boolean
  }) => post('/api/task', p) as Promise<{ ok: boolean; id: string; version_token?: string }>,
  /** 任务源 M1：批量添加（逐行 {title, priority}；text 为旧版纯文本入口） */
  taskBatchCreate: (p: {
    project: string; text?: string
    items?: { title: string; priority: string; description?: string; source?: string }[]
    defaults?: { priority?: string; assignee?: string; labels?: string[] }
    skip_duplicates?: boolean; include_archived?: boolean; dry_run?: boolean
  }) => post('/api/task/batch-create', p) as Promise<BatchCreateResultT>,
  /** 任务源 M1：导入 .md / .markdown 文档（dry_run=true 只解析预览） */
  taskMarkdownImport: (p: {
    project: string
    files: { name: string; content: string }[]
    defaults?: { priority?: string; assignee?: string; labels?: string[] }
    skip_duplicates?: boolean; include_archived?: boolean; dry_run?: boolean
  }) => post('/api/task/import-markdown', p) as Promise<BatchCreateResultT>,
  commitProject: (p: {
    name: string; message: string; push?: boolean
    /** 旧格式：主仓库排除列表；新格式：{仓库路径: [相对该仓库的路径]} */
    exclude?: string[] | Record<string, string[]>
  }) =>
    post('/api/project/commit', p) as Promise<{
      ok: boolean; committed: boolean; commit: string; pushed: boolean
      skipped?: string[]; message: string; push_note?: string
      repos?: {
        repo: string; label: string; commit: string; branch?: string
        pushed: boolean; push_note?: string; skipped: string[]
      }[]
    }>,
  /** 人工把关提交页：查看单个文件的未提交改动 diff（新文件返回全文预览） */
  projectFileDiff: (p: { name: string; file: string; repo?: string }) =>
    post('/api/project/diff', p) as Promise<{
      ok: boolean; repo?: string; file: string; diff: string
      truncated?: boolean; total_chars?: number; lines?: number
    }>,
  /** 人工把关提交页：丢弃指定文件的未提交改动（未跟踪→删除，已跟踪→还原到 HEAD） */
  discardProjectFiles: (p: { name: string; files: string[]; repo?: string }) =>
    post('/api/project/discard', p) as Promise<{
      ok: boolean; repo?: string; deleted: string[]; restored: string[]
      skipped: string[]; message: string
    }>,
  gitInitProject: (p: { name: string }) =>
    post('/api/project/git-init', p) as Promise<{ ok: boolean; message: string }>,
  /** 人工恢复熔断暂停的项目（V1-R4） */
  resumeProject: (name: string) =>
    post('/api/project/resume', { project: name }) as Promise<{ ok: boolean; health: Record<string, any> }>,
  taskStatus: (project: string, id: string, status: string) =>
    post('/api/task/status', { project, id, status }),
  /** 拖拽排序落盘：ids 为拖拽后该项目的完整任务顺序 */
  taskReorder: (project: string, ids: string[]) =>
    post('/api/task/reorder', { project, ids }) as Promise<{ ok: boolean; updated: number }>,
  /** 强制停止执行中的任务（工具边界收尾为 cancelled，可重新入队） */
  taskStop: (project: string, id: string) =>
    post('/api/task/stop', { project, id }) as Promise<{ ok: boolean; message: string }>,
  /** SEC-01 任务事务预览（最近一次或指定 run） */
  taskTransaction: (p: { project: string; id: string; run_id?: string }) => {
    const q = new URLSearchParams({ project: p.project, id: p.id })
    if (p.run_id) q.set('run_id', p.run_id)
    return get(`/api/task/transaction?${q.toString()}`) as Promise<TaskTransactionInfoT>
  },
  /** SEC-01 人工回滚到事务基线（仅看板登录会话） */
  taskRollback: (p: { project: string; id: string; run_id?: string }) =>
    post('/api/task/rollback', p) as Promise<{
      ok: boolean; run_id: string; message: string
      transaction: TaskTransactionRecordT
    }>,
  /** 人工逐条接受/驳回 AI 审查意见（仅看板登录会话） */
  reviewDisposition: (p: {
    project: string; id: string; run_id: string; issue_id: string
    action: 'accept' | 'reject'; reason?: string
  }) => post('/api/task/review/disposition', p) as Promise<{
    ok: boolean; issue: RunReviewIssueT; blocking_remaining: number
    rejected: number; all_blocking_rejected: boolean
  }>,
  taskDelete: (project: string, id: string) => post('/api/task/delete', { project, id }),
  taskDeleteBatch: (project: string, ids: string[]) =>
    post('/api/task/delete-batch', { project, ids }) as Promise<{
      ok: boolean; message: string; deleted: number; failed: string[]
    }>,
  taskClear: (project: string) => post('/api/task/clear', { project }) as Promise<{
    ok: boolean; message: string; cleared: number
  }>,
  models: (p: { provider: string; base_url: string; api_key: string; model?: string }) =>
    post('/api/models', p) as Promise<{ models: ModelInfo[] }>,
  testModel: (p: { provider: string; base_url: string; api_key: string; model: string }) =>
    post('/api/llm/test', p) as Promise<{
      ok: boolean; message: string; reply: string; elapsed_seconds: number
    }>,
  /** 人工把关提交页「AI 生成」：按项目生效模型读工作区 diff 生成一条提交说明；
   *  exclude 与提交接口同格式，生成时跳过页面已排除的文件 */
  generateCommitMessage: (name: string, exclude?: Record<string, string[]>) =>
    post('/api/commit-message', { name, ...(exclude ? { exclude } : {}) }) as Promise<{
      ok: boolean; message?: string; elapsed_seconds?: number
    }>,
  browse: (path: string) => post('/api/browse', { path }) as Promise<DirListing>,

  probe: (path: string) =>
    post('/api/probe', { path }) as Promise<{ ok: boolean; stack: string; run: string; test: string }>,
  mkdir: (path: string) => post('/api/mkdir', { path }) as Promise<{ ok: boolean; path: string }>,
  projectSave: (p: Record<string, unknown>) => post('/api/project', p),
  projectDelete: (name: string) => post('/api/project/delete', { name }),
  projectOpenFolder: (name: string) => post('/api/project/open-folder', { name }),
  issuesSync: (name: string) => post('/api/project/issues-sync', { name }) as Promise<{
    ok: boolean; message: string; imported: number; skipped: number
  }>,
  /** 任务源：草稿配置测试连通性（credential 留空时后端对已保存来源回查已存凭据） */
  taskSourceTest: (project: string, source: Record<string, unknown>, credential = '') =>
    post('/api/project/task-sources/test', { project, source, credential }) as Promise<{
      ok: boolean; message: string; [key: string]: unknown
    }>,
  /** 任务源：列出可选面板/项目（草稿配置 + 草稿凭据） */
  taskSourceScopes: (project: string, source: Record<string, unknown>, credential = '') =>
    post('/api/project/task-sources/scopes', { project, source, credential }) as Promise<{
      ok: boolean; scopes: TaskSourceScopeT[]
    }>,
  /** 任务源：手动同步（preview 只预览不落盘；item_ids 勾选导入） */
  taskSourceSync: (project: string, source_id: string,
                   opts: { preview?: boolean; item_ids?: string[] } = {}) =>
    post('/api/project/task-sources/sync', { project, source_id, ...opts }) as Promise<TaskSourceSyncResultT>,
  guide: (project: string) =>
    get(`/api/guide?project=${encodeURIComponent(project)}`) as Promise<{ file: string; content: string }>,
  guideSave: (project: string, content: string) => post('/api/guide', { project, content }),
  skillGet: (name: string) =>
    get(`/api/skill?name=${encodeURIComponent(name)}`) as Promise<SkillT & { body: string }>,
  skillSave: (p: {
    original_name?: string; name: string; description: string
    scope: string; enabled: boolean; body: string
  }) => post('/api/skill', p),
  skillRemove: (names: string[]) => post('/api/skill/remove', { names }) as Promise<{
    ok: boolean; message: string; removed: string[]
    skipped: { name: string; reason: string }[]
  }>,
  skillEnabled: (name: string, enabled: boolean) => post('/api/skill/enabled', { name, enabled }),
  skillImport: (path: string) =>
    post('/api/skill/import', { path }) as Promise<{ ok: boolean; message: string; skill: SkillT }>,
  skillScan: () => get('/api/skill/scan') as Promise<{
    ok: boolean
    sources: {
      tool: string; path: string
      skills: { name: string; description: string; path: string; exists: boolean }[]
    }[]
  }>,
  skillImportBatch: (paths: string[]) => post('/api/skill/import-batch', { paths }) as Promise<{
    ok: boolean; message: string; imported: string[]
    skipped: { path: string; reason: string }[]
  }>,
  skillOpenFolder: (name: string) => post('/api/skill/open-folder', { name }),
  testBrowser: (data: { browser?: string; browser_executable?: string }) =>
    post('/api/debug/browser-test', data) as Promise<{
      ok: boolean
      engine?: string
      path?: string
      version?: string
      message: string
      error?: string
    }>,
  config: (p: Record<string, unknown>) => post('/api/config', p),
  /** 配置场景预设（T-04）：3 档只读模板元信息与开关差异 */
  settingsProfiles: () => get('/api/settings/profiles') as Promise<{
    ok: boolean; recommended: string; message?: string
    profiles: {
      name: string; title: string; description: string; recommended: boolean
      toggles: Record<string, boolean>; enabled: string[]; disabled: string[]
      budget_defaults: Record<string, number>; project_defaults: Record<string, any>
    }[]
  }>,
  /** 应用配置场景预设：保留已有 API Key / 凭据引用与 projects 列表，写审计 */
  applySettingsProfile: (profile: string) => post('/api/settings/apply-profile', { profile }) as Promise<{
    ok: boolean; profile: string; message?: string; applied?: Record<string, any>
  }>,
  /** 预算汇率「立即更新」：自动模式下强制重新获取，返回当前生效汇率 */
  budgetRefreshExchangeRate: () => post('/api/budget/exchange-rate/refresh', {}) as Promise<{
    ok: boolean; refreshed?: boolean; message?: string;
    rate_info?: { rate: number; source: string; label: string; stale: boolean; fetched_at?: number | null }
  }>,
  /** 外部告警通道测试：绕过规则/冷却同步发一条测试告警 */
  alertTest: (channel: 'email' | 'webhook') =>
    post('/api/alerts/test', { channel }) as Promise<{
      ok: boolean; channel: string; error: string
    }>,
  /** 手动触发一次配置备份（按 backup.target 落地） */
  backup: () => post('/api/backup', {}) as Promise<{
    ok: boolean; path: string; handle: string; kind: string
  }>,
  /** 手动触发一次项目归档（按 archive.target 落地） */
  archive: (project: string) => post('/api/archive', { project }) as Promise<{
    ok: boolean; path: string; handle: string; kind: string
  }>,
  /** 测试一个存储目标（WebDAV 会列子目录供发现挂载路径） */
  storageProbe: (t: Record<string, unknown>) =>
    post('/api/storage/probe', { target: t }) as Promise<{
      ok: boolean; status: number; message: string; children: string[]
    }>,
  /** 响应一条挂起的审批：approved=批准/拒绝；always=本任务内始终允许该工具（仅批准时有意义） */
  approvalRespond: (id: string, approved: boolean, always = false) =>
    post('/api/approval', { id, approved, always }),
  /** 响应一条合入前风险审批（仅看板登录会话可批，API Key 会被后端拒绝） */
  riskApprovalRespond: (id: string, approved: boolean, comment = '') =>
    post('/api/risk-approval', { id, approved, comment }),
  /** 任务评论列表 + 可 @ 成员 + 在途 @ 状态（任务弹窗打开/轮询时拉取） */
  taskComments: (project: string, id: string) =>
    get(`/api/task/comments?project=${encodeURIComponent(project)}&id=${encodeURIComponent(id)}`) as Promise<TaskCommentsRespT>,
  /** 发表任务评论；正文含 @成员 时后端入队征求只读意见（未知成员 400） */
  taskCommentAdd: (p: { project: string; id: string; body: string; reply_to?: string }) =>
    post('/api/task/comments', p) as Promise<{ ok: boolean; comment: TaskCommentT; queued: string[] }>,
  /** 人工对 open 任务发起执行前审批（挂起等人决定） */
  taskApprovalRequest: (project: string, id: string) =>
    post('/api/task/approval/request', { project, id }) as Promise<{ ok: boolean; id: string }>,
  /** 同意/拒绝任务审批：意见必填；仅看板登录会话可批，API Key 会被后端拒绝 */
  taskApprovalRespond: (p: { project: string; ids: string[]; approved: boolean; comment: string }) =>
    post('/api/task/approval', p) as Promise<{ ok: boolean; decided: string[]; failed: { id: string; reason: string }[] }>,
  /** 把评论采纳进任务正文「补充需求」节（open/awaiting/blocked 可用；awaiting 采纳即编辑，重新触发审批） */
  taskAdoptComments: (p: { project: string; id: string; comment_ids: string[] }) =>
    post('/api/task/adopt-comments', p) as Promise<{ ok: boolean; adopted: string[]; status: string }>,
  /** 项目群聊消息列表 + 可 @ 成员 + 最后一条摘要 */
  projectChat: (project: string) =>
    get(`/api/project/chat?project=${encodeURIComponent(project)}`) as Promise<ProjectChatRespT>,
  /** 群聊发消息：解析 @ → 建任务 + 指派（0/1/多个 @ 语义见后端）；/进度 命令返回 kind=progress */
  projectChatSend: (p: { project: string; body: string }) =>
    post('/api/project/chat', p) as Promise<{
      ok: boolean; kind?: 'progress'; id?: string; title?: string; assignee?: string
      mentions: string[]; message: ProjectChatMessageT
    }>,
  /** 镜像源测速（category 缺省测全部）：HTTP 直连探测（绕过系统代理），结果存服务端边车 */
  mirrorTest: (category?: string) => post('/api/mirror/test', { category: category ?? '' }) as Promise<{
    ok: boolean; message: string
    results: Record<string, number | null>
    speeds: { tested_at: string; results: Record<string, number | null> }
  }>,
  /** 应用最快源：代理类（GOPROXY / PIP_INDEX_URL / npm_config_registry）最快源写入 env.vars */
  mirrorApply: () => post('/api/mirror/apply', {}) as Promise<{
    ok: boolean; message: string; applied: Record<string, string>
  }>,
  autostart: (enabled: boolean) => post('/api/app-autostart', { enabled }) as Promise<{
    ok: boolean; enabled: boolean; supported?: boolean; message?: string
  }>,
  /** 手动重启程序：看护脚本等旧进程退出后拉起新进程（仅 Windows 安装版） */
  restartApp: () => post('/api/app-restart', {}) as Promise<{
    ok: boolean; phase: string; message: string
  }>,
  updateCheck: () => post('/api/update/check', {}) as Promise<{
    ok: boolean; phase: string; has_update: boolean; latest: string
    current: string; notes: string; asset_name: string; download_url: string
  }>,
  updateApply: () => post('/api/update/apply', {}) as Promise<{
    ok: boolean; phase: string; message: string
  }>,
  /** 手动导入本地 zip 更新包（服务端本地路径，非上传）；同/异版本均允许 */
  updateInstall: (path: string) => post('/api/update/install', { path }) as Promise<{
    ok: boolean; phase: string; message: string; target: string | null
  }>,
  /** 手机连接向导（免登录白名单）：本机可达 URL 清单 + 鉴权开关。
   * active=false = 该地址未开放（如仅监听 127.0.0.1 时局域网候选不可达）；
   * all_loopback=true + hint = 仅监听回环，前端展示开放操作指引而非二维码 */
  systemEndpoints: () => get('/api/system/endpoints') as Promise<{
    ok: boolean; port: number; auth_required: boolean
    /** 已配置登录密码：一键开放时据此决定沿用现有密码还是生成新密码 */
    password_configured?: boolean
    all_loopback?: boolean; hint?: string
    endpoints: { name: string; url: string; active?: boolean }[]
  }>,
  /** 连接二维码（需登录）：后端 segno 生成 SVG 文本，<img>/v-html 直嵌 */
  systemQr: async (url: string): Promise<string> => {
    const r = await fetch(`/api/system/qr?url=${encodeURIComponent(url)}`,
                          { headers: authHeaders() })
    if (!r.ok) throw new Error(tFmt('二维码生成失败（HTTP {p0}）', { p0: r.status }))
    return r.text()
  },
}
