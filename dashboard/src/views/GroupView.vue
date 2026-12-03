// 项目群聊独立子页（/group?project=xxx）：返回按钮 + 项目名 + 成员数，正文复用 ProjectChat。
// 入口：项目卡片「群聊」→ openGroupChat(project) → /#/group?project=xxx
<script setup lang="ts">
import { NButton, NTag } from 'naive-ui'
import { computed, onActivated } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { refresh, store } from '../store'
import ProjectChat from '../components/ProjectChat.vue'
import { tNow as it } from '../lang'

const route = useRoute()
const router = useRouter()

const projectName = computed(() => String(route.query.project || ''))
const project = computed(() =>
  store.state?.projects.find(p => p.name === projectName.value) ?? null)

function backToProjects(): void {
  void router.push({ name: 'projects' })
}

// KeepAlive 页面：每次进入（含首次挂载）刷新项目列表（成员数等）
onActivated(() => { void refresh(true) })
</script>

<template>
  <div class="gpage">
    <div class="ghead">
      <div class="gleft">
        <NButton size="small" quaternary @click="backToProjects">
          <i class="ms sm">arrow_back</i> {{ it('返回项目') }}
        </NButton>
        <span class="gtitle">{{ it('项目群聊') }} · {{ projectName || it('（未知项目）') }}</span>
        <NTag v-if="project?.team_members_effective?.length" size="small" type="info" :bordered="false">
          <i class="ms sm">group</i> {{ it('成员') }} {{ project.team_members_effective.length }}
        </NTag>
      </div>
      <span class="hint">
        {{ it('发消息派发任务：@ 单个成员定向指派，@ 多个成员征求建议，不 @ 走 PM 拆单') }}
      </span>
    </div>

    <div v-if="!project" class="gempty">
      <div>{{ it('项目不存在或已被移除。') }}</div>
      <NButton size="small" @click="backToProjects">{{ it('返回项目页') }}</NButton>
    </div>
    <ProjectChat v-else :project="projectName" />
  </div>
</template>

<style scoped>
.gpage {
  padding: 0 20px 16px;
  display: flex;
  flex-direction: column;
  height: calc(100vh - 92px);
  min-height: 420px;
}
.ghead {
  display: flex; align-items: center; justify-content: space-between;
  gap: 10px; padding: 2px 0 10px; flex-wrap: wrap;
}
.gleft { display: flex; align-items: center; gap: 10px; min-width: 0; flex-wrap: wrap; }
.gtitle { font-size: 14px; font-weight: 600; color: var(--text); }
.hint { font-size: 12px; color: var(--faint); }
.gempty {
  flex: 1; display: flex; flex-direction: column;
  align-items: center; justify-content: center; gap: 12px;
  color: var(--faint); font-size: 13px;
}
/* 手机端：顶栏 49px + 底部导航 64px，固定高度需按移动端扣减（实测 390×844），
   否则输入行会被底部导航遮挡 */
@media (max-width: 768px) {
  .gpage { height: calc(100vh - 118px); min-height: 380px; }
}
</style>
