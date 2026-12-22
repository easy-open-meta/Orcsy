<script setup lang="ts">
// 实时 Agent 行动轨迹（OBS-04）：独立 2s 轮询 /api/activity，展示所有执行中
// 的主 Agent / 审查 Agent / 子代理的当前动作、轮次、耗时与最近步骤。
import { computed, onActivated, onDeactivated, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { openTaskView, store } from '../store'
import { api, type ActivityAgentT, type ActivityMetricsT, type ActivitySnapshotT, type ActivityStepT } from '../api'
import { tNow as it, tFmt } from '../lang'

const POLL_ACTIVE = 2000
const POLL_IDLE = 6000
const POLL_MAX = 10000

const snap = ref<ActivitySnapshotT | null>(null)
const loadError = ref('')
const loading = ref(false)
const collapsed = ref(false)
const expanded = reactive<Record<string, boolean>>({})
const nowTick = ref(Date.now())
const serverOffset = ref(0)

let pollTimer: number | undefined
let tickTimer: number | undefined
let inflight = false
let reqSeq = 0
let backoff = POLL_ACTIVE
let mounted = false
let active = true
let visible = true

function clearTimers(): void {
  if (pollTimer !== undefined) {
    window.clearTimeout(pollTimer)
    pollTimer = undefined
  }
  if (tickTimer !== undefined) {
    window.clearInterval(tickTimer)
    tickTimer = undefined
  }
}

function schedule(ms: number): void {
  if (pollTimer !== undefined) window.clearTimeout(pollTimer)
  if (!mounted || !active || !visible) {
    pollTimer = undefined
    return
  }
  pollTimer = window.setTimeout(() => {
    pollTimer = undefined
    void load()
  }, ms)
}

function startTimers(): void {
  if (!mounted || !active || !visible) return
  if (tickTimer === undefined) {
    tickTimer = window.setInterval(() => { nowTick.value = Date.now() }, 1000)
  }
  void load()
}

async function load(manual = false): Promise<void> {
  if (!mounted || !active || !visible) return
  if (!store.state && !manual) return
  if (inflight) return
  inflight = true
  loading.value = true
  const my = ++reqSeq
  try {
    const r = await api.activity({ include_recent: true, max_steps: 20 })
    if (my !== reqSeq) return
    snap.value = r
    loadError.value = ''
    backoff = POLL_ACTIVE
    const t = Date.parse(r.server_time || '')
    if (!Number.isNaN(t)) serverOffset.value = Date.now() - t
    schedule(activeAgents.value.length > 0 ? POLL_ACTIVE : POLL_IDLE)
  } catch (e: any) {
    if (my !== reqSeq) return
    loadError.value = e?.message || it('加载失败')
    backoff = Math.min(POLL_MAX, Math.max(POLL_ACTIVE, backoff * 2))
    schedule(backoff)
  } finally {
    if (my === reqSeq) loading.value = false
    inflight = false
  }
}

function onVisibility(): void {
  visible = !document.hidden
  if (visible) startTimers()
  else {
    if (pollTimer !== undefined) {
      window.clearTimeout(pollTimer)
      pollTimer = undefined
    }
  }
}

watch(() => store.state, (s) => {
  if (s && mounted && active && visible) {
    backoff = POLL_ACTIVE
    startTimers()
  }
})

onMounted(() => {
  mounted = true
  visible = !document.hidden
  document.addEventListener('visibilitychange', onVisibility)
  startTimers()
})

onActivated(() => {
  active = true
  visible = !document.hidden
  startTimers()
})

onDeactivated(() => {
  active = false
  clearTimers()
})

onUnmounted(() => {
  mounted = false
  document.removeEventListener('visibilitychange', onVisibility)
  clearTimers()
})

// ---- 数据视图 ----
const agents = computed(() => snap.value?.agents || [])
const activeAgents = computed(() => agents.value.filter(a => !a.is_recent))
const recentAgents = computed(() => agents.value.filter(a => a.is_recent))
const hasAny = computed(() => agents.value.length > 0)
const summary = computed(() => snap.value?.summary)

interface ActivityRow { agent: ActivityAgentT; depth: number }
interface ActivityGroup { project: string; rows: ActivityRow[] }

function groupAgents(list: ActivityAgentT[]): ActivityGroup[] {
  const map = new Map<string, ActivityGroup>()
  const children = new Map<string, ActivityAgentT[]>()
  const ids = new Set(list.map(a => a.agent_id))
  for (const a of list) {
    if (a.agent_kind === 'subagent' && a.parent_agent_id && ids.has(a.parent_agent_id)) {
      const arr = children.get(a.parent_agent_id) || []
      arr.push(a)
      children.set(a.parent_agent_id, arr)
    }
  }
  for (const a of list) {
    if (a.agent_kind === 'subagent' && a.parent_agent_id && ids.has(a.parent_agent_id)) continue
    const proj = a.project || it('未知项目')
    let g = map.get(proj)
    if (!g) {
      g = { project: proj, rows: [] }
      map.set(proj, g)
    }
    g.rows.push({ agent: a, depth: 0 })
    for (const child of children.get(a.agent_id) || []) {
      g.rows.push({ agent: child, depth: 1 })
    }
  }
  // 理论上不会出现孤儿子代理（父不在快照中时已按 root 加入），这里兜底
  for (const g of map.values()) {
    const known = new Set(g.rows.map(r => r.agent.agent_id))
    for (const a of list) {
      if (!known.has(a.agent_id) && (!a.parent_agent_id || !ids.has(a.parent_agent_id))) {
        g.rows.push({ agent: a, depth: 0 })
      }
    }
  }
  return [...map.values()]
}

const activeGroups = computed(() => groupAgents(activeAgents.value))
const recentGroups = computed(() => groupAgents(recentAgents.value))

// ---- 动作与角色展示 ----
const ACTION_LABELS: Record<string, string> = {
  call_model: '请求模型',
  run_test: '运行测试',
  run_build: '构建/类型检查',
  run_lint: '代码检查',
  run_command: '执行命令',
  read_file: '读取文件',
  write_file: '写入文件',
  edit_file: '编辑文件',
  delete_file: '删除文件',
  move_file: '移动文件',
  browse_dir: '浏览目录',
  find_files: '查找文件',
  search_code: '搜索代码',
  code_map: '查询代码图谱',
  read_skill: '读取技能',
  read_knowledge: '读取外部知识',
  plan_tasks: '拆分任务',
  reassign_task: '指派任务',
  report_bug: '登记 Bug',
  post_task_comment: '发表评论',
  read_task_state: '读取任务状态',
  finish: '提交结果',
  delegate_explore: '派生探索子代理',
  session_bus: '共享批次状态',
  project_memory: '更新项目记忆',
  speedtest_mirrors: '测速镜像源',
  web_fetch: '抓取网页',
  http_request: '请求 API',
  dev_server: '开发服务',
  browser_action: '浏览器操作',
  review_code: '审查代码',
  ci_gate: 'CI 门禁',
  quality_gate: '质量门',
  security_review: '安全审查',
  commit_git: '提交代码',
  merge_code: '合入代码',
  land_code: '落地主分支',
  wait_approval: '等待人工审批',
  call_tool: '调用工具',
}

const ACTION_ICONS: Record<string, string> = {
  call_model: 'psychology',
  run_test: 'science',
  run_build: 'build',
  run_lint: 'fact_check',
  run_command: 'terminal',
  read_file: 'visibility',
  write_file: 'edit',
  edit_file: 'edit',
  delete_file: 'delete',
  move_file: 'drive_file_move',
  browse_dir: 'folder',
  find_files: 'search',
  search_code: 'search',
  code_map: 'account_tree',
  read_skill: 'menu_book',
  read_knowledge: 'auto_stories',
  plan_tasks: 'account_tree',
  reassign_task: 'swap_horiz',
  report_bug: 'bug_report',
  post_task_comment: 'comment',
  read_task_state: 'history',
  finish: 'flag',
  delegate_explore: 'group',
  session_bus: 'share',
  project_memory: 'bookmarks',
  speedtest_mirrors: 'speed',
  web_fetch: 'language',
  http_request: 'language',
  dev_server: 'rocket_launch',
  browser_action: 'explore',
  review_code: 'rate_review',
  ci_gate: 'verified_user',
  quality_gate: 'verified_user',
  security_review: 'security',
  commit_git: 'commit',
  merge_code: 'merge',
  land_code: 'download_done',
  wait_approval: 'hourglass_top',
  call_tool: 'build_circle',
}

function actionKey(step: ActivityStepT | null | undefined): string {
  return step?.action || 'call_tool'
}

function actionLabel(step: ActivityStepT | null | undefined, running = false): string {
  const key = actionKey(step)
  if (key === 'call_model') return it(running ? '等待模型响应' : '请求模型')
  const label = ACTION_LABELS[key]
  return label ? it(label) : it('调用工具')
}

function actionIcon(step: ActivityStepT | null | undefined): string {
  return ACTION_ICONS[actionKey(step)] || 'build_circle'
}

// ---- 每轮模型调用的 token 吞吐 / 缓存命中率 ----
function hasMetrics(m?: ActivityMetricsT | null): boolean {
  return !!m && (Number(m.prompt_tokens) > 0 || Number(m.completion_tokens) > 0)
}

function fmtRate(v: number | undefined | null): string {
  const n = Number(v)
  return Number.isFinite(n) ? n.toFixed(1) : '0.0'
}

function metricsText(m?: ActivityMetricsT | null): string {
  if (!hasMetrics(m) || !m) return ''
  return tFmt('输出 {p0} tok/s · 输入 {p1} tok/s · 缓存命中 {p2}', {
    p0: fmtRate(m.output_tps),
    p1: fmtRate(m.input_tps),
    p2: ((Number(m.cache_hit_rate) || 0) * 100).toFixed(1) + '%',
  })
}

function metricsTitle(m?: ActivityMetricsT | null): string {
  if (!m) return ''
  return tFmt('本轮输入 {p0} / 输出 {p1} tokens · 缓存 {p2} · 耗时 {p3}', {
    p0: Math.round(Number(m.prompt_tokens) || 0),
    p1: Math.round(Number(m.completion_tokens) || 0),
    p2: Math.round(Number(m.cached_tokens) || 0),
    p3: fmtDuration(Number(m.duration_ms) || 0),
  })
}

function currentTarget(a: ActivityAgentT): string {
  const c = a.current
  if (!c) return ''
  if (c.target) return c.target
  return c.action === 'call_tool' ? (c.tool || '') : ''
}

const ROLE_LABELS: Record<string, string> = {
  pm: 'PM', architect: '系统架构师', backend: '后端', frontend: '前端', qa: '测试',
  review: '审查', subagent: '子代理',
}
const ROLE_ICONS: Record<string, string> = {
  pm: 'manage_accounts', architect: 'architecture', backend: 'terminal',
  frontend: 'palette', qa: 'science', review: 'rate_review', subagent: 'search',
}

function roleKey(a: ActivityAgentT): string {
  if (a.agent_kind === 'review' || a.role === 'review') return 'review'
  if (a.agent_kind === 'subagent' || a.role === 'subagent') return 'subagent'
  return a.role || ''
}

function roleLabel(a: ActivityAgentT): string {
  const key = roleKey(a)
  const label = ROLE_LABELS[key]
  return label ? it(label) : (key || it('Agent'))
}

function roleIcon(a: ActivityAgentT): string {
  return ROLE_ICONS[roleKey(a)] || 'smart_toy'
}

function displayName(a: ActivityAgentT): string {
  if (a.agent_kind === 'review') return a.display_name || a.agent_name || it('审查 Agent')
  if (a.agent_kind === 'subagent') return a.display_name || a.agent_name || it('探索子代理')
  return a.agent_name || a.display_name || roleLabel(a)
}

function taskTitle(a: ActivityAgentT): string {
  return a.task_title || a.task_id || it('未知任务')
}

function openTask(a: ActivityAgentT): void {
  if (a.project && a.task_id) openTaskView(a.project, a.task_id)
}

function toggle(a: ActivityAgentT): void {
  expanded[a.agent_id] = !expanded[a.agent_id]
}

// ---- 状态 / 时间 ----
function statusLabel(a: ActivityAgentT): string {
  switch (a.status) {
    case 'waiting_approval': return it('等待人工审批')
    case 'running':
      if (a.agent_kind === 'review') return it('审查中')
      if (a.agent_kind === 'subagent') return it('探索中')
      return it('运行中')
    case 'done': return it('已完成')
    case 'blocked': return it('已受阻')
    case 'stopped': return it('已停止')
    case 'error': return it('错误')
    default: return a.status || it('运行中')
  }
}

function statusTone(a: ActivityAgentT): string {
  if (a.status === 'waiting_approval') return 'wait'
  if (a.status === 'running') return 'running'
  if (a.status === 'done') return 'ok'
  if (a.status === 'error') return 'fail'
  if (a.status === 'blocked') return 'blocked'
  if (a.status === 'stopped') return 'stopped'
  return 'running'
}

function serverNow(): number {
  return nowTick.value - serverOffset.value
}

function elapsedBetween(startIso: string, endIso?: string): number {
  const t = Date.parse(startIso || '')
  if (Number.isNaN(t)) return 0
  const end = endIso ? Date.parse(endIso) : NaN
  if (!Number.isNaN(end)) return Math.max(0, end - t)
  return Math.max(0, serverNow() - t)
}

function agentElapsed(a: ActivityAgentT): number {
  if (a.is_recent) {
    return elapsedBetween(a.started_at, a.updated_at)
  }
  return elapsedBetween(a.started_at)
}

function currentElapsed(a: ActivityAgentT): number {
  const c = a.current
  if (!c) return 0
  return Math.max(Number(c.elapsed_ms || 0), elapsedBetween(c.started_at))
}

function fmtDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return '0s'
  if (ms < 1000) return `${Math.max(0, Math.round(ms))}ms`
  const total = Math.floor(ms / 1000)
  if (total < 60) return `${total}s`
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${m}m${String(s).padStart(2, '0')}s`
}

function timeOf(step: ActivityStepT | null | undefined): string {
  const iso = step?.at || step?.started_at || ''
  return iso.length >= 19 ? iso.slice(11, 19) : iso
}

function stepDuration(a: ActivityAgentT, s: ActivityStepT): string {
  if (s.duration_ms != null) return fmtDuration(Number(s.duration_ms))
  if (s.status === 'running' && s === a.current) return fmtDuration(currentElapsed(a))
  return ''
}

function stepStatusTone(s: ActivityStepT): string {
  switch (s.status) {
    case 'ok': return 'ok'
    case 'fail': return 'fail'
    case 'intercepted': return 'blocked'
    case 'stopped': return 'stopped'
    case 'running': return 'running'
    default: return 'running'
  }
}

function stepStatusIcon(s: ActivityStepT): string {
  switch (s.status) {
    case 'ok': return 'check_circle'
    case 'fail': return 'error'
    case 'intercepted': return 'block'
    case 'stopped': return 'stop_circle'
    case 'running': return 'sync'
    default: return 'check_circle'
  }
}

function timeline(a: ActivityAgentT): ActivityStepT[] {
  return [...(a.steps || [])].reverse()
}

function turnText(a: ActivityAgentT): string {
  return a.turn > 0 ? tFmt('第 {p0} 轮', { p0: a.turn }) : ''
}

function currentStatusText(a: ActivityAgentT): string {
  if (!a.current) return statusLabel(a)
  if (a.status === 'waiting_approval') return it('等待审批')
  if (a.current.status === 'running') return it('进行中')
  return statusLabel(a)
}

function agentVisible(a: ActivityAgentT): boolean {
  return !!expanded[a.agent_id]
}
</script>

<template>
  <section v-if="hasAny && !collapsed" class="act-panel">
    <div class="act-head">
      <div class="act-title">
        <i class="ms sm">smart_toy</i>
        <span>{{ it('Agent 行动轨迹') }}</span>
        <span v-if="summary" class="act-stat">
          <b class="act-live-dot" :class="{ on: summary.active_agents > 0 }"></b>
          {{ tFmt('{p0} 个 Agent 正在执行', { p0: summary.active_agents }) }}
          <template v-if="summary.active_tasks"> · {{ tFmt('{p0} 个任务', { p0: summary.active_tasks }) }}</template>
          <template v-if="summary.active_projects"> · {{ tFmt('{p0} 个项目', { p0: summary.active_projects }) }}</template>
        </span>
        <span v-if="summary && summary.waiting_approval > 0" class="act-wait-badge">
          <i class="ms sm">hourglass_top</i>
          {{ tFmt('{p0} 个等待审批', { p0: summary.waiting_approval }) }}
        </span>
      </div>
      <div class="act-head-ops">
        <span v-if="loadError" class="act-err" :title="loadError">{{ it('连接中断，重试中') }}</span>
        <button type="button" class="act-icon-btn" :title="it('立即刷新')" :disabled="loading" @click="load(true)">
          <i class="ms sm" :class="{ spin: loading }">refresh</i>
        </button>
        <button type="button" class="act-icon-btn" :title="it('收起')" @click="collapsed = true">
          <i class="ms sm">expand_less</i>
        </button>
      </div>
    </div>

    <div class="act-body">
      <div v-for="g in activeGroups" :key="'active-' + g.project" class="act-group">
        <div class="act-project">
          <i class="ms sm">folder</i>
          <span class="act-project-name">{{ g.project }}</span>
          <span class="act-project-count">{{ tFmt('{p0} 个 Agent', { p0: g.rows.length }) }}</span>
        </div>
        <div v-for="row in g.rows" :key="row.agent.agent_id" class="act-row"
             :class="['act-row', { 'act-sub': row.depth > 0 }, 'tone-' + statusTone(row.agent)]">
          <div class="act-row-head">
            <span class="act-status-dot" :class="'tone-' + statusTone(row.agent)">
              <i v-if="row.agent.status === 'running'" class="ms sm spin">sync</i>
              <i v-else-if="row.agent.status === 'waiting_approval'" class="ms sm">hourglass_top</i>
              <i v-else-if="row.agent.status === 'done'" class="ms sm">check_circle</i>
              <i v-else class="ms sm">error</i>
            </span>
            <span class="act-role" :class="{ review: roleKey(row.agent) === 'review', sub: roleKey(row.agent) === 'subagent' }">
              <i class="ms sm">{{ roleIcon(row.agent) }}</i>
              {{ roleLabel(row.agent) }}
            </span>
            <span class="act-name">{{ displayName(row.agent) }}</span>
            <span v-if="row.agent.model" class="act-model" :title="row.agent.model">{{ row.agent.model }}</span>
            <span class="act-spacer"></span>
            <span v-if="turnText(row.agent)" class="act-turn">{{ turnText(row.agent) }}</span>
            <span class="act-elapsed">{{ fmtDuration(agentElapsed(row.agent)) }}</span>
            <button type="button" class="act-icon-btn act-toggle" :title="it('展开步骤')"
                    :aria-expanded="agentVisible(row.agent)" @click="toggle(row.agent)">
              <i class="ms sm">{{ agentVisible(row.agent) ? 'expand_less' : 'expand_more' }}</i>
            </button>
          </div>
          <div class="act-task-line">
            <button type="button" class="act-task-link" :title="it('查看任务详情')" @click="openTask(row.agent)">
              {{ taskTitle(row.agent) }}
            </button>
            <span v-if="row.agent.agent_kind === 'review'" class="act-kind-tag review">{{ it('审查 Agent') }}</span>
            <span v-else-if="row.agent.agent_kind === 'subagent'" class="act-kind-tag sub">{{ it('子代理') }}</span>
            <span v-if="row.agent.focus" class="act-focus" :title="row.agent.focus">{{ row.agent.focus }}</span>
          </div>
          <div class="act-current-line">
            <template v-if="row.agent.current">
              <span class="act-action-icon"><i class="ms sm">{{ actionIcon(row.agent.current) }}</i></span>
              <span class="act-action">{{ actionLabel(row.agent.current, row.agent.current.status === 'running') }}</span>
              <span v-if="currentTarget(row.agent)" class="act-target" :title="currentTarget(row.agent)">{{ currentTarget(row.agent) }}</span>
              <span class="act-spacer"></span>
              <span class="act-current-status" :class="'tone-' + statusTone(row.agent)">
                {{ currentStatusText(row.agent) }}
                <template v-if="row.agent.current.status === 'running'"> · {{ fmtDuration(currentElapsed(row.agent)) }}</template>
              </span>
            </template>
            <template v-else>
              <span class="act-current-status" :class="'tone-' + statusTone(row.agent)">
                {{ statusLabel(row.agent) }}
                <template v-if="row.agent.last_result?.summary"> · {{ row.agent.last_result.summary }}</template>
              </span>
            </template>
          </div>
          <div v-if="hasMetrics(row.agent.last_model_metrics)" class="act-metrics-line"
               :title="metricsTitle(row.agent.last_model_metrics)">
            <i class="ms sm">speed</i>
            <span>{{ metricsText(row.agent.last_model_metrics) }}</span>
          </div>
          <div v-if="agentVisible(row.agent)" class="act-detail">
            <div v-if="!row.agent.steps?.length" class="act-empty-steps">{{ it('尚无已完成步骤') }}</div>
            <ol v-else class="act-steps">
              <li v-for="s in timeline(row.agent)" :key="s.id || s.seq" class="act-step">
                <span class="act-step-time">{{ timeOf(s) }}</span>
                <span class="act-step-icon" :class="'tone-' + stepStatusTone(s)">
                  <i class="ms sm">{{ stepStatusIcon(s) }}</i>
                </span>
                <span class="act-step-action">{{ actionLabel(s, s.status === 'running') }}</span>
                <span v-if="s.target || (s.action === 'call_tool' && s.tool)" class="act-step-target"
                      :title="s.target || s.tool">{{ s.target || s.tool }}</span>
                <span class="act-spacer"></span>
                <span class="act-step-dur">{{ stepDuration(row.agent, s) }}</span>
                <span v-if="s.summary" class="act-step-sum" :title="s.summary">{{ s.summary }}</span>
                <div v-if="hasMetrics(s.metrics)" class="act-step-metrics" :title="metricsTitle(s.metrics)">
                  <i class="ms sm">speed</i>
                  <span>{{ metricsText(s.metrics) }}</span>
                </div>
              </li>
            </ol>
          </div>
        </div>
      </div>

      <div v-if="recentGroups.length" class="act-recent-section">
        <div class="act-recent-title">{{ it('刚刚完成') }}</div>
        <div v-for="g in recentGroups" :key="'recent-' + g.project" class="act-group">
          <div v-for="row in g.rows" :key="'r-' + row.agent.agent_id" class="act-row act-recent"
               :class="['act-row', 'act-recent', { 'act-sub': row.depth > 0 }, 'tone-' + statusTone(row.agent)]">
            <div class="act-row-head">
              <span class="act-status-dot" :class="'tone-' + statusTone(row.agent)">
                <i class="ms sm">{{ row.agent.status === 'done' ? 'check_circle' : 'error' }}</i>
              </span>
              <span class="act-role" :class="{ review: roleKey(row.agent) === 'review', sub: roleKey(row.agent) === 'subagent' }">
                <i class="ms sm">{{ roleIcon(row.agent) }}</i>
                {{ roleLabel(row.agent) }}
              </span>
              <span class="act-name">{{ displayName(row.agent) }}</span>
              <span class="act-spacer"></span>
              <span class="act-current-status" :class="'tone-' + statusTone(row.agent)">{{ statusLabel(row.agent) }}</span>
              <span class="act-elapsed">{{ fmtDuration(agentElapsed(row.agent)) }}</span>
            </div>
            <div class="act-task-line">
              <button type="button" class="act-task-link" @click="openTask(row.agent)">{{ taskTitle(row.agent) }}</button>
              <span v-if="row.agent.focus" class="act-focus">{{ row.agent.focus }}</span>
            </div>
            <div v-if="row.agent.last_result?.summary" class="act-current-line">
              <span class="act-current-status" :class="'tone-' + statusTone(row.agent)">{{ row.agent.last_result.summary }}</span>
            </div>
            <div v-if="hasMetrics(row.agent.last_model_metrics)" class="act-metrics-line"
                 :title="metricsTitle(row.agent.last_model_metrics)">
              <i class="ms sm">speed</i>
              <span>{{ metricsText(row.agent.last_model_metrics) }}</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  </section>

  <section v-else-if="hasAny && collapsed" class="act-collapsed">
    <button type="button" class="act-collapsed-btn" @click="collapsed = false">
      <span class="act-live-dot" :class="{ on: (summary?.active_agents || 0) > 0 }"></span>
      <i class="ms sm">smart_toy</i>
      {{ it('Agent 行动轨迹') }}
      <span v-if="summary">{{ tFmt('{p0} 个 Agent 正在执行', { p0: summary.active_agents }) }}</span>
      <i class="ms sm">expand_more</i>
    </button>
  </section>
</template>

<style scoped>
.act-panel {
  background: var(--card); border: 1px solid var(--line); border-radius: 8px;
  margin-bottom: 14px; padding: 10px 14px 12px; min-width: 0;
}
.act-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
.act-title { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; font-size: 13px; font-weight: 600; color: var(--text); min-width: 0; }
.act-title > .ms { color: var(--acc, #5b8cff); }
.act-stat { display: inline-flex; align-items: center; gap: 5px; font-weight: 400; font-size: 12px; color: var(--dim); }
.act-stat b { font-weight: 600; color: var(--text); }
.act-live-dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; background: var(--faint); flex: none; }
.act-live-dot.on { background: #39ad5a; box-shadow: 0 0 0 2px color-mix(in srgb, #39ad5a 22%, transparent); }
.act-wait-badge { display: inline-flex; align-items: center; gap: 3px; font-size: 11px; font-weight: 500;
  color: #b7791f; background: rgba(240, 160, 32, .12); border-radius: 10px; padding: 1px 7px; }
.act-head-ops { display: flex; align-items: center; gap: 4px; margin-left: auto; }
.act-err { font-size: 11px; color: #d97706; margin-right: 4px; }
.act-icon-btn { border: 0; background: transparent; color: var(--dim); cursor: pointer; display: inline-flex;
  align-items: center; justify-content: center; min-width: 24px; min-height: 24px; border-radius: 6px; padding: 2px; }
.act-icon-btn:hover { background: color-mix(in srgb, var(--acc, #5b8cff) 10%, transparent); color: var(--text); }
.act-icon-btn:disabled { opacity: .5; cursor: default; }
.act-body { display: flex; flex-direction: column; gap: 10px; max-height: 48vh; overflow-y: auto; min-width: 0; }
.act-group { flex: 0 0 auto; min-width: 0; }
.act-project { display: flex; align-items: center; gap: 5px; font-size: 11.5px; color: var(--dim); margin-bottom: 5px; }
.act-project-name { font-weight: 600; color: var(--text); }
.act-project-count { font-size: 11px; color: var(--faint); margin-left: auto; }
.act-row { border: 1px solid var(--line); border-radius: 7px; padding: 7px 9px; margin-bottom: 6px;
  background: var(--panel, var(--card)); min-width: 0; }
.act-row:last-child { margin-bottom: 0; }
.act-row.act-sub { margin-left: 18px; border-left: 2px solid color-mix(in srgb, var(--acc, #5b8cff) 35%, var(--line));
  background: color-mix(in srgb, var(--acc, #5b8cff) 4%, var(--panel, var(--card))); }
.act-row.act-recent { opacity: .82; }
.act-row-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0; }
.act-status-dot { display: inline-flex; align-items: center; justify-content: center; flex: none; color: var(--dim); font-size: 15px; line-height: 1; }
.act-status-dot.tone-running { color: #5b8cff; }
.act-status-dot.tone-wait { color: #f0a020; }
.act-status-dot.tone-ok { color: #39ad5a; }
.act-status-dot.tone-fail, .act-status-dot.tone-blocked { color: #e05a4e; }
.act-status-dot.tone-stopped { color: #9aa3b2; }
.act-role { display: inline-flex; align-items: center; gap: 3px; font-size: 11px; padding: 1px 6px; border-radius: 10px;
  background: color-mix(in srgb, var(--acc, #5b8cff) 12%, transparent); color: var(--acc, #5b8cff); flex: none; }
.act-role.review { background: rgba(167, 139, 250, .15); color: #7c3aed; }
.act-role.sub { background: rgba(57, 173, 90, .13); color: #2f855a; }
.act-name { font-size: 12.5px; font-weight: 600; color: var(--text); min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.act-model { font-size: 11px; color: var(--faint); max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.act-spacer { flex: 1 1 auto; min-width: 0; }
.act-turn, .act-elapsed { font-size: 11px; color: var(--dim); flex: none; font-variant-numeric: tabular-nums; }
.act-toggle { margin-left: -2px; }
.act-task-line { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-top: 3px; min-width: 0; }
.act-task-link { border: 0; background: transparent; padding: 0; cursor: pointer; font: inherit; font-size: 12px;
  color: var(--text); text-align: left; min-width: 0; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.act-task-link:hover { color: var(--acc, #5b8cff); text-decoration: underline; }
.act-kind-tag { font-size: 10.5px; padding: 0 5px; border-radius: 9px; flex: none; }
.act-kind-tag.review { background: rgba(167, 139, 250, .15); color: #7c3aed; }
.act-kind-tag.sub { background: rgba(57, 173, 90, .13); color: #2f855a; }
.act-focus { font-size: 11px; color: var(--dim); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 100%; }
.act-current-line { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; margin-top: 4px; min-width: 0; font-size: 12px; }
.act-action-icon { display: inline-flex; color: var(--dim); flex: none; }
.act-action { font-weight: 600; color: var(--text); flex: none; }
.act-target { color: var(--dim); font-family: Consolas, "Cascadia Mono", monospace; font-size: 11.5px;
  min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; word-break: break-all; }
.act-current-status { font-size: 11.5px; color: var(--dim); flex: none; display: inline-flex; align-items: center; gap: 3px; }
.act-current-status.tone-running { color: #5b8cff; }
.act-current-status.tone-wait { color: #b7791f; }
.act-current-status.tone-ok { color: #2f855a; }
.act-current-status.tone-fail, .act-current-status.tone-blocked { color: #d03050; }
.act-current-status.tone-stopped { color: var(--dim); }
.act-metrics-line { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; margin-top: 3px;
  font-size: 11px; color: var(--dim); font-variant-numeric: tabular-nums; }
.act-metrics-line .ms { color: var(--acc, #5b8cff); flex: none; }
.act-detail { margin-top: 7px; padding-top: 6px; border-top: 1px dashed var(--line); }
.act-empty-steps { font-size: 11px; color: var(--faint); padding: 2px 0; }
.act-steps { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 3px; }
.act-step { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; font-size: 11px; min-width: 0; line-height: 1.5; }
.act-step-time { color: var(--faint); font-variant-numeric: tabular-nums; flex: none; font-family: Consolas, "Cascadia Mono", monospace; }
.act-step-icon { display: inline-flex; flex: none; font-size: 13px; }
.act-step-icon.tone-ok { color: #39ad5a; }
.act-step-icon.tone-fail { color: #e05a4e; }
.act-step-icon.tone-blocked { color: #d97706; }
.act-step-icon.tone-stopped { color: #9aa3b2; }
.act-step-icon.tone-running { color: #5b8cff; }
.act-step-action { color: var(--text); font-weight: 500; flex: none; }
.act-step-target { color: var(--dim); font-family: Consolas, "Cascadia Mono", monospace; font-size: 10.5px;
  min-width: 0; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.act-step-dur { color: var(--faint); flex: none; font-variant-numeric: tabular-nums; }
.act-step-sum { color: var(--dim); flex: 0 1 100%; min-width: 0; overflow: hidden;
  text-overflow: ellipsis; white-space: nowrap; padding-left: 0; }
.act-step-metrics { flex: 0 1 100%; display: flex; align-items: center; gap: 4px; flex-wrap: wrap;
  padding-left: 54px; font-size: 11px; color: var(--dim); font-variant-numeric: tabular-nums; }
.act-step-metrics .ms { color: var(--acc, #5b8cff); flex: none; }
.act-recent-section { flex: 0 0 auto; border-top: 1px dashed var(--line); padding-top: 8px; margin-top: 2px; }
.act-recent-title { font-size: 11px; color: var(--faint); margin-bottom: 5px; }
.act-collapsed { margin-bottom: 14px; }
.act-collapsed-btn { display: inline-flex; align-items: center; gap: 6px; border: 1px solid var(--line);
  background: var(--card); color: var(--dim); border-radius: 8px; padding: 6px 10px; font: inherit; font-size: 12px; cursor: pointer; }
.act-collapsed-btn:hover { color: var(--text); border-color: color-mix(in srgb, var(--acc, #5b8cff) 45%, var(--line)); }
.spin { animation: act-spin 1s linear infinite; }
@keyframes act-spin { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }
@media (max-width: 768px) {
  .act-panel { padding: 8px 10px 10px; }
  .act-body { max-height: none; }
  .act-row.act-sub { margin-left: 8px; }
  .act-model { display: none; }
  .act-target { white-space: normal; overflow-wrap: anywhere; }
}
</style>
