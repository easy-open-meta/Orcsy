<script setup lang="ts">
// 任务评论区（roadmap #11）：任务级持久化评论线程 + @ 成员征求只读意见 + 执行前审批操作。
// 设计见 docs/design-task-comments-approval.md §5/§7。独立于 Dialogs.vue 的任务弹窗，
// 由其在任务详情里引用；数据自行拉取（打开时 + 审批/评论后刷新），不依赖全局轮询。
import { NButton, NInput, NTag } from 'naive-ui'
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { api, type MentionMemberT, type TaskApprovalT, type TaskCommentT } from '../api'
import { isMobile } from '../mobile'
import { refresh } from '../store'
import { tNow as it, tFmt } from '../lang'

const props = defineProps<{
  project: string
  taskId: string
  /** 归档/非待办任务：只读回看，不提供发表与审批 */
  readonly: boolean
  /** 任务当前状态（跟随弹窗里的最新值） */
  status: string
}>()
const emit = defineEmits<{ (e: 'status-change', status: string): void }>()

const comments = ref<TaskCommentT[]>([])
const members = ref<MentionMemberT[]>([])
const inflight = ref<{ comment_id: string; member_id: string }[]>([])
const approval = shallowRef<TaskApprovalT | null>(null)
const taskApprovalCfg = shallowRef<{ enabled: boolean; timeout_minutes: number; timeout_action: string }>(
  { enabled: false, timeout_minutes: 0, timeout_action: 'block' })
const loading = shallowRef(false)
const draft = shallowRef('')
const replyTo = shallowRef<TaskCommentT | null>(null)
const sending = shallowRef(false)
const err = shallowRef('')
const listEl = ref<HTMLElement | null>(null)
const inputEl = ref<any>(null)
const decision = shallowRef('' as '' | 'approved' | 'rejected')
const decisionComment = shallowRef('')
const deciding = shallowRef(false)
const requesting = shallowRef(false)

// 正在征求中的 (评论, 成员)：评论行上显示「征求中」而不是把输入框锁住
function isPending(c: TaskCommentT, memberId: string): boolean {
  return inflight.value.some(x => x.comment_id === c.id && x.member_id === memberId)
}

async function load(scrollToEnd = false): Promise<void> {
  if (!props.taskId) return
  loading.value = true
  try {
    const r = await api.taskComments(props.project, props.taskId)
    comments.value = r.comments || []
    members.value = r.members || []
    inflight.value = r.inflight || []
    approval.value = r.approval || null
    taskApprovalCfg.value = r.task_approval_cfg || taskApprovalCfg.value
    if (r.status !== props.status) emit('status-change', r.status)
    if (scrollToEnd) {
      await nextTick()
      const el = listEl.value
      if (el) el.scrollTop = el.scrollHeight
    }
  } catch (e: any) {
    err.value = String(e?.message || e)
  } finally {
    loading.value = false
  }
}

// 在途 @ 期间轻量轮询（有征求中的 @ 时每 4s 拉一次），避免整页刷新
let pollTimer = 0
function schedulePoll(): void {
  window.clearInterval(pollTimer)
  pollTimer = 0
  if (inflight.value.length) pollTimer = window.setInterval(() => { void load() }, 4000)
}
watch(inflight, schedulePoll)
onBeforeUnmount(() => window.clearInterval(pollTimer))

watch(() => [props.project, props.taskId], () => {
  comments.value = []; inflight.value = []; approval.value = null
  draft.value = ''; replyTo.value = null; err.value = ''
  decision.value = ''; decisionComment.value = ''
  void load(true)
}, { immediate: true })

// ---- @ 补全 ----
const atOpen = shallowRef(false)
const atIndex = shallowRef(-1)
const atQuery = shallowRef('')
const atAnchor = shallowRef(0)
const atOptions = computed(() => {
  const q = atQuery.value.toLowerCase()
  const list = members.value.filter(m =>
    !q || m.id.toLowerCase().includes(q) || (m.name || '').toLowerCase().includes(q))
  return list.slice(0, 8)
})

function onInput(v: string): void {
  draft.value = v
  // 光标前最近一个未闭合的 @ 触发补全
  const el = textareaEl()
  const caret = el?.selectionStart ?? v.length
  const before = v.slice(0, caret)
  // @ 前面不能是字母/数字/下划线/@（避免把邮箱 a@b 当成提及），其余一律触发
  // （行首、空白、标点、CJK——中文没有词间空格，「想听听@张三」最自然）。
  // 与后端 task_comments._MENTION_RE 的否定环视是同一规则；查询段同样在
  // 分隔符（,.:; 等）处截断，与后端 token 一致，改动任一处必须同步另一处
  const m = /(^|[^A-Za-z0-9_@])@([^\s@,.:;，。：；、（）()「」"'`]*)$/u.exec(before)
  if (m) {
    atOpen.value = true
    atQuery.value = m[2]
    atAnchor.value = caret - m[2].length - 1
    atIndex.value = 0
  } else if (atOpen.value) {
    atOpen.value = false
  }
}

function pickMention(m: MentionMemberT): void {
  const v = draft.value
  const el = textareaEl()
  const caret = el?.selectionStart ?? v.length
  const insert = `@${m.id} `
  draft.value = v.slice(0, atAnchor.value) + insert + v.slice(caret)
  atOpen.value = false
  void nextTick(() => {
    el?.focus()
    const pos = atAnchor.value + insert.length
    el?.setSelectionRange(pos, pos)
  })
}

function onKeydown(e: KeyboardEvent): void {
  if (!atOpen.value) return
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault()
    const n = atOptions.value.length
    if (n) atIndex.value = (atIndex.value + (e.key === 'ArrowDown' ? 1 : n - 1)) % n
  } else if (e.key === 'Enter' || e.key === 'Tab') {
    const pick = atOptions.value[atIndex.value]
    if (pick) { e.preventDefault(); pickMention(pick) }
  } else if (e.key === 'Escape') {
    atOpen.value = false
  }
}

// ---- 发表 ----
function textareaEl(): HTMLTextAreaElement | undefined {
  return inputEl.value?.textareaElRef ?? inputEl.value?.$el?.querySelector?.('textarea')
}
function focusInput(): void {
  void nextTick(() => textareaEl()?.focus())
}

async function submit(): Promise<void> {
  const body = draft.value.trim()
  if (!body || sending.value) return
  sending.value = true
  err.value = ''
  try {
    const r = await api.taskCommentAdd({
      project: props.project, id: props.taskId, body,
      reply_to: replyTo.value?.id || '',
    })
    draft.value = ''
    replyTo.value = null
    await load(true)
    if (r.queued?.length) {
      ;(window as any).$message?.info(itFmtQueued(r.queued.length))
    }
  } catch (e: any) {
    err.value = String(e?.message || e)
  } finally {
    sending.value = false
  }
}
function itFmtQueued(n: number): string {
  return tFmt('已发表，正在征求 {p0} 位成员的意见…', { p0: n })
}

// ---- 采纳到正文 ----
// 评论区对执行器不可见（讨论与依据）；正文才是唯一真值。采纳 = 把评论追加进
// 正文「补充需求」节，Agent 下轮执行即见。awaiting 任务采纳即编辑：后端作废
// 批准凭证并写回 open（重新触发审批），状态经 status-change 回传弹窗。
const adoptable = computed(() =>
  !props.readonly && ['open', 'awaiting_approval', 'blocked'].includes(props.status))
const adopting = shallowRef('')
async function adopt(c: TaskCommentT): Promise<void> {
  if (adopting.value) return
  adopting.value = c.id
  err.value = ''
  try {
    const r = await api.taskAdoptComments({
      project: props.project, id: props.taskId, comment_ids: [c.id],
    })
    ;(window as any).$message?.success(it('已采纳进任务正文'))
    if (r.status && r.status !== props.status) emit('status-change', r.status)
    await load(true)
    void refresh(true)
  } catch (e: any) {
    err.value = String(e?.message || e)
  } finally {
    adopting.value = ''
  }
}

// ---- 审批 ----
const canDecide = computed(() => !!approval.value && !props.readonly)
async function decide(approved: boolean): Promise<void> {
  const opinion = decisionComment.value.trim()
  if (!opinion) {
    err.value = it('审批意见必填：请说明同意或拒绝的理由')
    return
  }
  deciding.value = true
  decision.value = approved ? 'approved' : 'rejected'
  err.value = ''
  try {
    const r = await api.taskApprovalRespond({
      project: props.project, ids: [props.taskId], approved, comment: opinion,
    })
    if (r.failed?.length) {
      err.value = r.failed.map(f => `${f.id}：${f.reason}`).join('；')
    } else {
      decisionComment.value = ''
      ;(window as any).$message?.success(approved ? it('已同意，任务重新入队执行') : it('已拒绝，任务转为受阻'))
    }
    await load()
    void refresh(true)
  } catch (e: any) {
    err.value = String(e?.message || e)
  } finally {
    deciding.value = false
    decision.value = ''
  }
}

async function requestApproval(): Promise<void> {
  requesting.value = true
  err.value = ''
  try {
    await api.taskApprovalRequest(props.project, props.taskId)
    ;(window as any).$message?.success(it('已发起审批，任务挂起等待处理'))
    await load()
    void refresh(true)
  } catch (e: any) {
    err.value = String(e?.message || e)
  } finally {
    requesting.value = false
  }
}

// ---- 展示辅助 ----
function authorLabel(c: TaskCommentT): string {
  const a = c.author || { type: 'system', id: '', name: '' }
  if (a.type === 'agent') return a.name || a.id
  if (a.type === 'system') return it('系统')
  return a.name || it('用户')
}
function authorType(c: TaskCommentT): 'default' | 'info' | 'success' | 'warning' | 'error' {
  if (c.kind === 'approval_decision') {
    return c.decision === 'approved' ? 'success' : c.decision === 'timeout' ? 'warning' : 'error'
  }
  if (c.kind === 'approval_request') return 'warning'
  if (c.author?.type === 'agent') return 'info'
  if (c.author?.type === 'system') return 'default'
  return 'success'
}
function fmtTime(iso: string): string {
  // 只显示月-日 时:分（本地时区）
  const d = new Date(iso)
  if (isNaN(d.getTime())) return iso
  const p = (n: number) => String(n).padStart(2, '0')
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}
function replyTarget(c: TaskCommentT): TaskCommentT | null {
  return c.reply_to ? comments.value.find(x => x.id === c.reply_to) || null : null
}
function decisionLabel(c: TaskCommentT): string {
  if (c.decision === 'approved') return it('已同意')
  if (c.decision === 'rejected') return it('已拒绝')
  if (c.decision === 'timeout') return it('超时')
  return ''
}
const pendingApprovalText = computed(() => {
  const a = approval.value
  if (!a) return ''
  const parts = [a.source || '']
  if (a.timeout_at) parts.push(tFmt('超时时刻 {p0}', { p0: fmtTime(a.timeout_at) }))
  return parts.filter(Boolean).join(' · ')
})
</script>

<template>
  <div class="tc">
    <div class="tc-head">
      <label class="tc-title"><i class="ms sm">forum</i> {{ it('评论') }}
        <span v-if="comments.length" class="tc-count">{{ comments.length }}</span>
      </label>
      <span v-if="loading" class="tc-hint">{{ it('加载中…') }}</span>
      <NButton size="tiny" quaternary :loading="loading" @click="load()">{{ it('刷新') }}</NButton>
    </div>

    <!-- 执行前审批：挂起中 → 同意/拒绝（意见必填） -->
    <div v-if="approval" class="tc-approval">
      <div class="tc-approval-head">
        <NTag size="small" type="warning" :bordered="false">
          <i class="ms sm">pending_actions</i> {{ it('等待人工审批') }}
        </NTag>
        <span class="tc-hint">{{ pendingApprovalText }}</span>
      </div>
      <template v-if="canDecide">
        <NInput v-model:value="decisionComment" type="textarea" :autosize="{ minRows: 2, maxRows: 5 }"
                :placeholder="it('审批意见（必填）：说明同意或拒绝的理由')" />
        <div class="tc-approval-actions">
          <NButton size="small" type="primary" :loading="deciding && decision === 'approved'"
                   :disabled="deciding || !decisionComment.trim()" @click="decide(true)">
            <i class="ms sm">check_circle</i> {{ it('同意并执行') }}
          </NButton>
          <NButton size="small" type="error" secondary :loading="deciding && decision === 'rejected'"
                   :disabled="deciding || !decisionComment.trim()" @click="decide(false)">
            <i class="ms sm">cancel</i> {{ it('拒绝') }}
          </NButton>
        </div>
      </template>
      <div v-else class="tc-hint">{{ it('归档任务只读回看，不能在此审批。') }}</div>
    </div>
    <!-- 待办且未挂起：可人工发起审批 -->
    <div v-else-if="!readonly && status === 'open'" class="tc-request">
      <NButton size="tiny" quaternary :loading="requesting" @click="requestApproval">
        <i class="ms sm">rule</i> {{ it('发起执行前审批（挂起等人确认）') }}
      </NButton>
    </div>

    <div ref="listEl" class="tc-list" :class="{ empty: !comments.length }">
      <div v-if="!comments.length && !loading" class="tc-empty">
        {{ it('还没有评论。输入 @ 可点名项目小组成员征求意见（只读，不会改动代码）。') }}
      </div>
      <div v-for="c in comments" :key="c.id" class="tc-item" :class="`k-${c.kind}`">
        <div class="tc-item-head">
          <NTag size="tiny" :bordered="false" :type="authorType(c)">{{ authorLabel(c) }}</NTag>
          <NTag v-if="c.kind === 'approval_decision'" size="tiny" :bordered="false"
                :type="authorType(c)">{{ decisionLabel(c) }}</NTag>
          <span class="tc-time">{{ fmtTime(c.created_at) }}</span>
          <template v-if="replyTarget(c)">
            <span class="tc-hint">↳ {{ it('回复') }}</span>
            <span class="tc-reply-to">{{ authorLabel(replyTarget(c)!) }}</span>
          </template>
          <span v-if="c.run_id && c.author?.type === 'agent'" class="tc-hint" :title="c.run_id">
            <i class="ms sm">history</i>
          </span>
        </div>
        <!-- 正文按纯文本 + 保留换行展示（不渲染 HTML，防注入） -->
        <div class="tc-body">{{ c.body }}</div>
        <!-- 这条评论 @ 了谁、各自是否还在征求中 -->
        <div v-if="c.mentions?.length" class="tc-mentions">
          <span v-for="mid in c.mentions" :key="mid" class="tc-mention"
                :class="{ pending: isPending(c, mid) }">
            @{{ (members.find(m => m.id === mid)?.name) || mid }}
            <template v-if="isPending(c, mid)"> · {{ it('征求中…') }}</template>
          </span>
        </div>
        <div v-if="!readonly && c.kind === 'comment'" class="tc-item-ops">
          <button type="button" class="tc-op" @click="replyTo = c; focusInput()">{{ it('回复') }}</button>
          <button v-if="adoptable && (c.body || '').trim()" type="button" class="tc-op"
                  style="margin-left: 10px" :disabled="adopting !== ''"
                  :title="it('把这条评论追加进任务正文，Agent 下轮执行时可见')"
                  @click="adopt(c)">{{ it('采纳到正文') }}</button>
        </div>
      </div>
    </div>

    <div v-if="err" class="tc-err" role="alert">{{ err }}</div>

    <div v-if="!readonly" class="tc-compose">
      <div v-if="replyTo" class="tc-replying">
        <span class="tc-hint">{{ it('回复') }} {{ authorLabel(replyTo) }}</span>
        <button type="button" class="tc-op" @click="replyTo = null; focusInput()">{{ it('取消') }}</button>
      </div>
      <div class="tc-input-wrap">
        <NInput ref="inputEl" :value="draft" type="textarea" :autosize="{ minRows: 2, maxRows: 6 }"
                :placeholder="it('写评论…输入 @ 点名成员征求意见')"
                @update:value="onInput" @keydown="onKeydown" />
        <!-- @ 补全浮层 -->
        <div v-if="atOpen" class="tc-at">
          <div v-if="!atOptions.length" class="tc-hint" style="padding:4px 8px">
            {{ it('没有匹配的成员') }}
          </div>
          <button v-for="(m, i) in atOptions" :key="m.id" type="button" class="tc-at-item"
                  :class="{ on: i === atIndex }" @mousedown.prevent="pickMention(m)">
            <i v-if="m.icon" class="ms sm">{{ m.icon }}</i>
            <span class="tc-at-id">@{{ m.id }}</span>
            <span class="tc-hint">{{ m.name }}<template v-if="m.role"> · {{ m.role }}</template></span>
          </button>
        </div>
      </div>
      <div class="tc-compose-actions">
        <span class="tc-hint">
          {{ inflight.length ? tFmt('{p0} 位成员正在查看…', { p0: inflight.length })
                            : it('意见仅为建议，不会自动改变任务状态') }}
        </span>
        <NButton size="small" type="primary" :loading="sending" :disabled="!draft.trim()"
                 @click="submit">{{ isMobile ? it('发表') : it('发表评论') }}</NButton>
      </div>
    </div>
  </div>
</template>

<style scoped>
.tc { margin-top: 14px; padding-top: 10px; border-top: 1px solid var(--line); min-width: 0; }
.tc-head { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.tc-title { margin: 0; flex: 1; display: inline-flex; align-items: center; gap: 6px; }
.tc-count { font-size: 11px; color: var(--faint); font-weight: 400; }
.tc-hint { font-size: 12px; color: var(--faint); }
.tc-list { max-height: 280px; overflow: auto; border: 1px solid var(--line); border-radius: 6px; background: var(--card); }
.tc-list.empty { border-style: dashed; }
.tc-empty { padding: 14px 12px; font-size: 12px; color: var(--faint); line-height: 1.6; }
.tc-item { padding: 8px 10px; border-bottom: 1px solid var(--line); min-width: 0; }
.tc-item:last-child { border-bottom: 0; }
.tc-item.k-approval_request, .tc-item.k-approval_decision, .tc-item.k-approval_reminder,
.tc-item.k-mention_status { background: color-mix(in srgb, var(--acc, #5b8cff) 5%, transparent); }
.tc-item-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-bottom: 3px; }
.tc-time { font-size: 11px; color: var(--faint); }
.tc-reply-to { font-size: 12px; color: var(--dim); }
.tc-body { font-size: 13px; line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere; color: var(--text); }
.tc-mentions { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 4px; }
.tc-mention { font-size: 11px; padding: 1px 6px; border-radius: 10px; background: color-mix(in srgb, var(--acc, #5b8cff) 14%, transparent); color: var(--acc, #5b8cff); }
.tc-mention.pending { background: color-mix(in srgb, #f0a020 18%, transparent); color: #f0a020; }
.tc-item-ops { margin-top: 2px; }
.tc-op { border: 0; background: none; padding: 0; font-size: 12px; color: var(--acc, #5b8cff); cursor: pointer; }
.tc-op:hover { text-decoration: underline; }
.tc-approval { border: 1px solid color-mix(in srgb, #f0a020 50%, var(--line)); border-radius: 6px; padding: 10px; margin-bottom: 10px; display: flex; flex-direction: column; gap: 8px; background: color-mix(in srgb, #f0a020 6%, var(--card)); }
.tc-approval-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.tc-approval-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.tc-request { margin-bottom: 8px; }
.tc-err { font-size: 12px; color: #e05a4e; margin-top: 6px; overflow-wrap: anywhere; }
.tc-compose { margin-top: 8px; display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.tc-replying { display: flex; align-items: center; gap: 8px; }
.tc-input-wrap { position: relative; min-width: 0; }
.tc-at { position: absolute; left: 0; right: 0; bottom: calc(100% + 4px); z-index: 5; max-height: 220px; overflow: auto;
  background: var(--panel); border: 1px solid var(--line2, var(--line)); border-radius: 6px; box-shadow: 0 6px 20px rgba(0,0,0,.25); }
.tc-at-item { display: flex; align-items: center; gap: 8px; width: 100%; border: 0; background: none; padding: 6px 10px; cursor: pointer; color: var(--text); text-align: left; min-width: 0; }
.tc-at-item.on, .tc-at-item:hover { background: color-mix(in srgb, var(--acc, #5b8cff) 14%, transparent); }
.tc-at-id { font-size: 13px; color: var(--acc, #5b8cff); flex: none; }
.tc-at-item .tc-hint { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tc-compose-actions { display: flex; align-items: center; gap: 8px; }
.tc-compose-actions .tc-hint { flex: 1; min-width: 0; }
</style>
