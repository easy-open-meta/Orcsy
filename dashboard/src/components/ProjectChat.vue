// 项目群聊（可复用组件）：聊天消息流 + @ 成员补全 + 发消息建任务。
// 由 GroupView（独立子页）与 ProjectsView（聊天式布局右栏）共用。
// 语义（与后端 orcsy/project_chat.py 一致，确定性无 LLM 意图分类）：
//   0 个 @ = 无指派（PM 拆单）；1 个 @ = 定向指派；≥2 个 @ = 建任务 + 逐成员征求建议；
//   /进度 @成员 = 查询该成员进度。
<script setup lang="ts">
import { NButton, NInput, NTag } from 'naive-ui'
import { computed, nextTick, onActivated, ref, shallowRef, watch } from 'vue'
import { api, type MentionMemberT, type ProjectChatMessageT } from '../api'
import { refresh } from '../store'
import { tNow as it } from '../lang'
import TaskPanel from './TaskPanel.vue'

const props = defineProps<{ project: string }>()

const messages = ref<ProjectChatMessageT[]>([])
const members = ref<MentionMemberT[]>([])
const loading = shallowRef(false)
const sending = shallowRef(false)
const draft = shallowRef('')
const err = shallowRef('')
const listEl = ref<HTMLElement | null>(null)
const inputEl = ref<any>(null)

// 右上角任务面板开关（查看待办/执行中/受阻/归档任务，复用现有任务弹窗）
const panelOpen = shallowRef(false)
function togglePanel(): void { panelOpen.value = !panelOpen.value }

// @ 补全状态（须在 watch 之前声明：watch 的 immediate 回调会重置 atOpen）
const atOpen = shallowRef(false)
const atIndex = shallowRef(-1)
const atQuery = shallowRef('')
const atAnchor = shallowRef(0)

async function load(scrollToEnd = false): Promise<void> {
  if (!props.project) return
  loading.value = true
  try {
    const r = await api.projectChat(props.project)
    messages.value = r.messages || []
    members.value = r.members || []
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

// 初次挂载 / 项目切换：重置并加载
watch(() => props.project, () => {
  messages.value = []
  draft.value = ''
  err.value = ''
  atOpen.value = false
  if (props.project) void load(true)
}, { immediate: true })

// KeepAlive 复用时（/group 子页返回）重载最新
onActivated(() => { if (props.project) void load() })

// ---- @ 补全（与后端 task_comments._MENTION_RE 同规则，改动须同步）----
const atOptions = computed(() => {
  const q = atQuery.value.toLowerCase()
  const list = members.value.filter(m =>
    !q || m.id.toLowerCase().includes(q) || (m.name || '').toLowerCase().includes(q))
  return list.slice(0, 8)
})

function textareaEl(): HTMLTextAreaElement | undefined {
  return inputEl.value?.textareaElRef ?? inputEl.value?.$el?.querySelector?.('textarea')
}
function onInput(v: string): void {
  draft.value = v
  const el = textareaEl()
  const caret = el?.selectionStart ?? v.length
  const before = v.slice(0, caret)
  // @ 前面不能是字母/数字/下划线/@（避免把邮箱 a@b 当提及），其余一律触发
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

async function send(): Promise<void> {
  const body = draft.value.trim()
  if (!body || sending.value) return
  sending.value = true
  err.value = ''
  try {
    await api.projectChatSend({ project: props.project, body })
    draft.value = ''
    atOpen.value = false
    atQuery.value = ''
    atIndex.value = -1
    await load(true)
    void refresh(true)
  } catch (e: any) {
    err.value = String(e?.message || e)
  } finally {
    sending.value = false
  }
}

function authorLabel(c: ProjectChatMessageT): string {
  const a = c.author || { type: 'system', id: '', name: '' }
  if (a.type === 'agent') return a.name || a.id
  if (a.type === 'system') return it('系统')
  return a.name || it('用户')
}
function authorType(c: ProjectChatMessageT): 'default' | 'info' | 'success' | 'warning' | 'error' {
  if (c.kind === 'task_created') return 'success'
  if (c.author?.type === 'agent') return 'info'
  if (c.author?.type === 'system') return 'default'
  return 'success'
}
function fmtTime(iso: string): string {
  const d = new Date(iso)
  if (isNaN(d.getTime())) return iso
  const p = (n: number) => String(n).padStart(2, '0')
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}
</script>

<template>
  <div class="pc">
    <div class="pc-head">
      <NButton size="tiny" :type="panelOpen ? 'primary' : 'default'" @click="togglePanel">
        <i class="ms sm">checklist</i> {{ it('任务') }}
      </NButton>
    </div>
    <div class="pc-main">
      <div class="pc-chat">
        <div ref="listEl" class="pc-list" :class="{ empty: !messages.length }">
      <div v-if="!messages.length && !loading" class="pc-empty">
        {{ it('还没有消息。发一条任务，例如「帮我完成任务编辑框的高度优化。@frontend」') }}
      </div>
      <div v-for="c in messages" :key="c.id" class="pc-item" :class="`k-${c.kind}`">
        <div class="pc-item-head">
          <NTag size="tiny" :bordered="false" :type="authorType(c)">{{ authorLabel(c) }}</NTag>
          <span class="pc-time">{{ fmtTime(c.created_at) }}</span>
          <span v-if="c.task_id" class="pc-mono">{{ c.task_id }}</span>
        </div>
        <div class="pc-body">{{ c.body }}</div>
        <div v-if="c.mentions?.length" class="pc-mentions">
          <span v-for="mid in c.mentions" :key="mid" class="pc-mention">
            @{{ (members.find(m => m.id === mid)?.name) || mid }}
          </span>
        </div>
      </div>
    </div>

    <div v-if="err" class="pc-err" role="alert">{{ err }}</div>

    <div class="pc-compose">
      <div class="pc-input-wrap">
        <NInput ref="inputEl" :value="draft" type="textarea"
                :autosize="{ minRows: 2, maxRows: 5 }"
                :placeholder="it('发任务…输入 @ 点名成员（可 @ 多个）')"
                @update:value="onInput" @keydown="onKeydown" />
        <div v-if="atOpen" class="pc-at">
          <div v-if="!atOptions.length" class="hint" style="padding:4px 8px">
            {{ it('没有匹配的成员') }}
          </div>
          <button v-for="(m, i) in atOptions" :key="m.id" type="button" class="pc-at-item"
                  :class="{ on: i === atIndex }" @mousedown.prevent="pickMention(m)">
            <i v-if="m.icon" class="ms sm">{{ m.icon }}</i>
            <span class="pc-at-id">@{{ m.id }}</span>
            <span class="hint">{{ m.name }}<template v-if="m.role"> · {{ m.role }}</template></span>
          </button>
        </div>
      </div>
      <NButton size="small" type="primary" :loading="sending" :disabled="!draft.trim()"
               @click="send">{{ it('发送') }}</NButton>
      </div>
      </div>
      <TaskPanel v-if="panelOpen" :project="project" class="pc-panel" />
    </div>
  </div>
</template>

<style scoped>
.pc { display: flex; flex-direction: column; flex: 1; min-height: 0; min-width: 0; }
.pc-head { display: flex; justify-content: flex-end; gap: 8px; flex: none; margin-bottom: 6px; }
.pc-main { display: flex; gap: 10px; flex: 1; min-height: 0; min-width: 0; }
.pc-chat { display: flex; flex-direction: column; flex: 1; min-height: 0; min-width: 0; }
.pc-panel { width: 240px; flex: none; overflow-y: auto; min-height: 0;
  border: 1px solid var(--line); border-radius: 8px; background: var(--panel); padding: 10px 12px; }
@media (max-width: 768px) {
  .pc-main { position: relative; }
  .pc-panel { position: absolute; right: 0; top: 0; bottom: 0; z-index: 6;
    width: min(240px, 82vw); box-shadow: 0 8px 24px rgba(0,0,0,.3); }
}
.pc-list {
  flex: 1; overflow-y: auto; min-height: 0;
  border: 1px solid var(--line); border-radius: 8px;
  background: var(--panel); padding: 8px 10px;
}
.pc-list.empty { border-style: dashed; }
.pc-empty { padding: 28px 16px; text-align: center; color: var(--faint); font-size: 13px; line-height: 1.7; }
.pc-item { padding: 8px 10px; border-bottom: 1px solid var(--line); min-width: 0; }
.pc-item:last-child { border-bottom: 0; }
.pc-item.k-task_created { background: color-mix(in srgb, var(--acc, #5b8cff) 5%, transparent); }
.pc-item-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-bottom: 3px; }
.pc-time { font-size: 11px; color: var(--faint); }
.pc-mono { font-family: Consolas, monospace; font-size: 11px; color: var(--acc, #5b8cff); }
.pc-body { font-size: 13px; line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere; color: var(--text); }
.pc-mentions { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 4px; }
.pc-mention { font-size: 11px; padding: 1px 6px; border-radius: 10px;
  background: color-mix(in srgb, var(--acc, #5b8cff) 14%, transparent); color: var(--acc, #5b8cff); }
.pc-err { font-size: 12px; color: #e05a4e; margin-top: 6px; overflow-wrap: anywhere; }
.pc-compose { margin-top: 8px; display: flex; align-items: flex-end; gap: 8px; min-width: 0; }
.pc-input-wrap { position: relative; flex: 1; min-width: 0; }
.pc-at {
  position: absolute; left: 0; right: 0; bottom: calc(100% + 4px); z-index: 5;
  max-height: 220px; overflow: auto; background: var(--panel);
  border: 1px solid var(--line2, var(--line)); border-radius: 6px;
  box-shadow: 0 6px 20px rgba(0,0,0,.25);
}
.pc-at-item { display: flex; align-items: center; gap: 8px; width: 100%; border: 0;
  background: none; padding: 6px 10px; cursor: pointer; color: var(--text); text-align: left; min-width: 0; }
.pc-at-item.on, .pc-at-item:hover { background: color-mix(in srgb, var(--acc, #5b8cff) 14%, transparent); }
.pc-at-id { font-size: 13px; color: var(--acc, #5b8cff); flex: none; }
.pc-at-item .hint { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hint { font-size: 12px; color: var(--faint); }
</style>
