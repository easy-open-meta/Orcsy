// 项目群聊右侧「任务」面板：按 待办/执行中/受阻/已取消/已归档 分组列出任务，
// 点击复用现有任务弹窗（open 打开编辑、其余只读查看）。数据来自 /api/state 轮询。
<script setup lang="ts">
import { computed } from 'vue'
import { NButton, NTag } from 'naive-ui'
import { openTaskNew, openTaskView, store, ui } from '../store'
import { PRI_COLOR } from '../theme'
import type { TaskT } from '../api'
import { tNow as it } from '../lang'

const props = defineProps<{ project: string }>()

const projectData = computed(() => store.state?.projects.find(p => p.name === props.project) ?? null)

const groups = computed(() => {
  const p = projectData.value
  if (!p) return []
  const active = p.tasks || []
  const bucket = (statuses: string[]) => active.filter(t => statuses.includes(t.status))
  return [
    { key: 'open', label: it('待办'), tasks: bucket(['open', 'awaiting_approval']) },
    { key: 'running', label: it('执行中'), tasks: bucket(['in_progress']) },
    { key: 'blocked', label: it('受阻'), tasks: bucket(['blocked']) },
    { key: 'cancelled', label: it('已取消'), tasks: bucket(['cancelled']) },
    { key: 'archived', label: it('已归档'), tasks: p.archived || [] },
  ].filter(g => g.tasks.length)
})

function openTask(t: TaskT): void {
  if (t.status === 'open') ui.taskDlg = { project: props.project, id: t.id }
  else openTaskView(props.project, t.id)
}

function roleBadge(role: string): string {
  const map: Record<string, string> = {
    pm: 'PM', backend: it('后端'), frontend: it('前端'), qa: it('测试'),
  }
  return map[role] || role
}
</script>

<template>
  <div class="tp">
    <div class="tp-head">
      <span class="tp-title"><i class="ms sm">checklist</i> {{ it('任务') }}</span>
      <NButton size="tiny" @click="openTaskNew(props.project)">{{ it('新建任务') }}</NButton>
    </div>
    <div v-if="!groups.length" class="tp-empty">{{ it('暂无任务') }}</div>
    <div v-for="g in groups" :key="g.key" class="tp-group">
      <div class="tp-ghead">{{ g.label }}（{{ g.tasks.length }}）</div>
      <button v-for="t in g.tasks" :key="t.id" type="button" class="tp-item" @click="openTask(t)">
        <NTag size="tiny" :bordered="false"
              :color="{ color: PRI_COLOR[t.priority] || '#64748f', textColor: '#fff' }">{{ t.priority }}</NTag>
        <span class="tp-item-title" :title="t.title">{{ t.title }}</span>
        <NTag v-if="t.assignee" size="tiny" :bordered="false" type="info">{{ roleBadge(t.assignee) }}</NTag>
      </button>
    </div>
  </div>
</template>

<style scoped>
.tp { display: flex; flex-direction: column; min-height: 0; }
.tp-head { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; flex: none; }
.tp-title { flex: 1; display: inline-flex; align-items: center; gap: 6px; font-size: 13px; font-weight: 600; color: var(--text); }
.tp-empty { font-size: 12px; color: var(--faint); padding: 10px 2px; }
.tp-group { margin-bottom: 8px; min-height: 0; }
.tp-ghead { font-size: 11px; color: var(--dim); margin-bottom: 4px; font-weight: 600; }
.tp-item { display: flex; align-items: center; gap: 6px; width: 100%; border: 0; background: none;
  padding: 5px 6px; border-radius: 6px; cursor: pointer; text-align: left; color: var(--text); min-width: 0; }
.tp-item:hover { background: color-mix(in srgb, var(--acc, #5b8cff) 10%, transparent); }
.tp-item-title { flex: 1; min-width: 0; font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
