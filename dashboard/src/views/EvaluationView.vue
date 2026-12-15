<script setup lang="ts">
// 盲测评测（ECO-01/02）：清单预览 → 后台生成报告 → 查看结果/导出工件包。
import { NButton, NCard, NInput, NSelect, NTag } from 'naive-ui'
import { computed, onMounted, onUnmounted, ref, shallowRef, watch, watchEffect } from 'vue'
import { api, type EvalJobT, type EvalManifestSummaryT, type EvalReportT } from '../api'
import { store } from '../store'
import { tNow as t } from '../lang'

const project = ref('')
const manifestPath = ref('eval.yaml')
const manifest = shallowRef<EvalManifestSummaryT | null>(null)
const job = shallowRef<EvalJobT | null>(null)
const report = shallowRef<EvalReportT | null>(null)
const loading = shallowRef(false)
const running = shallowRef(false)
const error = shallowRef('')
let timer: number | undefined

const projectOptions = computed(() =>
  (store.state?.projects ?? []).map(p => ({ label: p.name, value: p.name })))
const statusLabel = computed(() => {
  const s = job.value?.status
  return s === 'done' ? t('已完成') : s === 'error' ? t('失败') : s === 'running' ? t('运行中') : ''
})
const successPct = computed(() =>
  report.value ? `${(report.value.summary.success_rate * 100).toFixed(1)}%` : '—')

function stopPolling(): void {
  if (timer !== undefined) {
    window.clearInterval(timer)
    timer = undefined
  }
}
function fail(e: any): void {
  error.value = e?.message || String(e)
}

async function preview(): Promise<void> {
  if (!project.value) return
  loading.value = true
  error.value = ''
  manifest.value = null
  report.value = null
  job.value = null
  try {
    const r = await api.evalPreview(project.value, manifestPath.value.trim() || 'eval.yaml')
    manifest.value = r.manifest
  } catch (e) { fail(e) }
  finally { loading.value = false }
}

// 复制起步清单模板（ECO-03）：写进剪贴板后由用户存为项目根 eval.yaml。
async function copyTemplate(): Promise<void> {
  try {
    const r = await api.evalTemplate()
    await window.navigator.clipboard.writeText(r.template)
    window.$message?.(t('模板已复制，保存为项目根目录的 eval.yaml 即可'))
  } catch {
    window.$message?.(t('复制失败'))
  }
}

async function poll(jobId: string): Promise<void> {
  try {
    const r = await api.evalJob(jobId)
    job.value = r.job
    if (r.job.status === 'done') {
      report.value = r.job.report ?? null
      running.value = false
      stopPolling()
    } else if (r.job.status === 'error') {
      error.value = r.job.error || t('评测失败')
      running.value = false
      stopPolling()
    }
  } catch (e) { fail(e); running.value = false; stopPolling() }
}

async function run(): Promise<void> {
  if (!project.value) return
  running.value = true
  error.value = ''
  report.value = null
  job.value = null
  try {
    const r = await api.evalRun(project.value, manifestPath.value.trim() || 'eval.yaml')
    job.value = r.job
    stopPolling()
    timer = window.setInterval(() => { void poll(r.job.id) }, 1500)
  } catch (e) { fail(e); running.value = false }
}

async function downloadReport(): Promise<void> {
  if (!report.value) return
  const blob = new Blob([JSON.stringify(report.value, null, 2)], {
    type: 'application/json',
  })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `${report.value.eval}-report.json`
  a.click()
  URL.revokeObjectURL(a.href)
}

async function exportBundle(): Promise<void> {
  if (!job.value) return
  loading.value = true
  error.value = ''
  try {
    const blob = await api.evalExport(job.value.id)
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `${job.value.id}.zip`
    a.click()
    URL.revokeObjectURL(a.href)
  } catch (e) { fail(e) }
  finally { loading.value = false }
}

onMounted(() => {
  const first = store.state?.projects?.[0]?.name
  if (first) project.value = first
})
watch(() => store.state?.projects?.[0]?.name, (first) => {
  if (!project.value && first) project.value = first
})
watchEffect(() => {
  if (!project.value) {
    const first = store.state?.projects?.[0]?.name
    if (first) project.value = first
  }
})
onUnmounted(stopPolling)
</script>

<template>
  <div class="eval">
    <NCard size="small" class="scard">
      <template #header><i class="ms">science</i> {{ t('盲测评测') }}</template>
      <div class="hint" style="margin-bottom:10px">
        {{ t('选择项目内的评测清单（如 eval.yaml），在后台执行验收命令并生成报告。验收命令受项目命令白名单约束；报告可查看，工件包可导出。') }}
      </div>
      <div class="hint" style="margin-bottom:10px;display:flex;align-items:center;gap:8px;flex-wrap:wrap">
        <NButton size="small" tertiary @click="copyTemplate">{{ t('复制起步模板') }}</NButton>
        <span>{{ t('同一清单至少完整执行 2 次再下结论：一过一败按失败处理，先排查间歇性因素再改提示词或工具。') }}</span>
      </div>
      <div class="efrow">
        <div class="ef1"><label>{{ t('项目') }}</label>
          <NSelect v-model:value="project" :options="projectOptions" /></div>
        <div class="ef2"><label>{{ t('清单路径（相对项目根）') }}</label>
          <NInput v-model:value="manifestPath" placeholder="eval.yaml" /></div>
        <NButton :loading="loading" @click="preview">{{ t('预览清单') }}</NButton>
        <NButton type="primary" :loading="running" :disabled="!manifest" @click="run">
          {{ t('生成报告') }}
        </NButton>
      </div>
      <div v-if="manifest" class="hint" style="margin-top:10px">
        <NTag size="small" type="success">{{ manifest.name }}</NTag>
        <span style="margin-left:10px">{{ t('基线') }} {{ manifest.baseline.slice(0, 12) }}</span>
        <span style="margin-left:10px">{{ t('任务') }} {{ manifest.tasks }}</span>
        <span style="margin-left:10px">blind {{ manifest.blind }} / heldout {{ manifest.heldout }}</span>
      </div>
      <div v-if="error" class="hint" style="margin-top:10px;color:#d97706">{{ error }}</div>
    </NCard>

    <NCard v-if="job" size="small" class="scard" style="margin-top:12px">
      <template #header><i class="ms">fact_check</i> {{ t('评测结果') }}
        <NTag size="small" :type="job.status === 'done' ? 'success' : job.status === 'error' ? 'error' : 'info'"
              style="margin-left:8px">{{ statusLabel }}</NTag>
      </template>
      <div v-if="job.status === 'running'" class="hint">
        {{ t('正在后台执行验收命令，完成前请保持页面打开…') }}
      </div>
      <template v-if="report">
        <div class="efcards">
          <div class="efcard"><div class="eflabel">{{ t('成功率') }}</div>
            <div class="efval">{{ successPct }}</div>
            <div class="efsub">{{ report.summary.success }} / {{ report.summary.tasks }}</div></div>
          <div class="efcard"><div class="eflabel">{{ t('盲测集') }}</div>
            <div class="efval">{{ (report.summary.blind.success_rate * 100).toFixed(1) }}%</div>
            <div class="efsub">{{ report.summary.blind.success }} / {{ report.summary.blind.tasks }}</div></div>
          <div class="efcard"><div class="eflabel">{{ t('留出集') }}</div>
            <div class="efval">{{ (report.summary.heldout.success_rate * 100).toFixed(1) }}%</div>
            <div class="efsub">{{ report.summary.heldout.success }} / {{ report.summary.heldout.tasks }}</div></div>
          <div class="efcard"><div class="eflabel">{{ t('人工修订合计') }}</div>
            <div class="efval">{{ report.summary.manual_revision_minutes_total }}m</div>
            <div class="efsub">{{ t('清单填报') }}</div></div>
        </div>
        <div v-if="report.warnings.length" class="hint" style="margin-top:8px;color:#d97706">
          <i class="ms sm">warning</i> {{ report.warnings.join('；') }}
        </div>
        <div class="eftablewrap" style="margin-top:10px">
        <table class="eftable">
          <thead><tr>
            <th>{{ t('任务') }}</th><th>{{ t('类型') }}</th><th>{{ t('划分') }}</th>
            <th>{{ t('结果') }}</th><th>{{ t('通过') }}</th><th>{{ t('原因') }}</th>
          </tr></thead>
          <tbody>
            <tr v-for="r in report.tasks" :key="r.id">
              <td class="efname">{{ r.id }}<span v-if="r.task_id" class="efdim"> · {{ r.task_id }}</span></td>
              <td>{{ r.kind }}</td><td>{{ r.split }}</td><td>{{ r.outcome || '—' }}</td>
              <td><NTag size="small" :type="r.success ? 'success' : 'error'">{{ r.success ? t('通过') : t('未通过') }}</NTag></td>
              <td class="efdim">{{ r.reason || '—' }}</td>
            </tr>
          </tbody>
        </table>
        </div>
        <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:12px">
          <NButton size="small" @click="downloadReport">{{ t('下载报告 JSON') }}</NButton>
          <NButton size="small" type="primary" :loading="loading" @click="exportBundle">
            {{ t('导出工件包') }}
          </NButton>
        </div>
      </template>
    </NCard>
  </div>
</template>

<style scoped>
.eval { display: flex; flex-direction: column; gap: 0; }
.efrow { display: flex; gap: 10px; align-items: flex-end; flex-wrap: wrap; }
.ef1 { width: 180px; }
.ef2 { flex: 1; min-width: 220px; }
.efcards { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; }
.efcard { background: var(--card); border: 1px solid var(--line); border-radius: 8px; padding: 10px; }
.eflabel { font-size: 11px; color: var(--dim); }
.efval { font-size: 20px; font-weight: 700; margin: 2px 0; }
.efsub { font-size: 11px; color: var(--faint); }
.eftablewrap { overflow-x: auto; }
.eftable { width: 100%; min-width: 560px; border-collapse: collapse; font-size: 12px; }
.eftable th, .eftable td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--line); vertical-align: top; }
.eftable th { color: var(--dim); font-weight: 600; }
.efname { font-weight: 600; }
.efdim { color: var(--dim); }
@media (max-width: 760px) { .efcards { grid-template-columns: repeat(2, 1fr); } }
</style>
