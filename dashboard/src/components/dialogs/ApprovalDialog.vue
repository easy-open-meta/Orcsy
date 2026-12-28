<script setup lang="ts">
import { NButton, NCheckbox, NDropdown, NInput, NInputNumber, NModal, NSelect, NSpin, NSwitch, NTag } from 'naive-ui'
import {
  message, fetchedTierCaps, pDraft, teamMemberKeyTouched, expandedTeamMemberId, gitIniting, pGit,
  roleSelectOptions, runnerOptions, knowledgeKindOptions, harnessOptions, externalHarnessBlockReason,
  memberProducesCode, memberExternalBlockReason, memberRunnerOptions, getMemberRoleIcon,
  globalProfileOptions, globalProfileAddOptions, nextTeamMemberId, addTeamMemberFromProfile,
  onMemberProfileChange, addTeamMember, defaultTeamMembers, removeTeamMember, onGitInitProject,
  browserToolNames, devServerToolNames, pBrowserGroupEnabled, pDevServerGroupEnabled,
  defaultProjectToolCategories, projectToolCategories, pToggleToolsGroup, pGetGroupToolsCount,
  pMutatingToolsSet, pRiskyToolsSet, pGetToolRiskTag, pGetToolDesc, llKeyTouched, repoTokenTouched,
  repoPassTouched, reviewKeyTouched, editingProject, llKeyPlaceholder, repoTokenPlaceholder,
  repoPassPlaceholder, PERM_LABEL, permOptions, approvalVisible, approvals, alwaysAllow, responding,
  fmtWaited, respondApproval, riskApprovals, riskComments, riskResponding, riskLevelLabel,
  riskLevelType, respondRiskApproval, taskApprovals, taskApprovalComments, taskApprovalBusy,
  taskApprovalWaited, respondTaskApproval, pVisible, pModels, pFetching, pTesting, pModelOptions,
  savedTierCaps, mainThinkingEnabled, reviewThinkingEnabled, effectiveProjectBase,
  effectiveProjectReviewBase, projectTierCap, reviewTierCap, memberTierCap, validTierFor,
  llProviderOptions, effLlm, fetchProjectModels, repoPlatform, repoProviderOptions, repoAutoPullHint,
  testProjectModel, rModels, rFetching, rModelOptions, availableTeamModelOptions,
  getMemberModelPlaceholder, memberFetchingId, fetchMemberModels, getMemberRoleTemplate,
  loadMemberTemplate, effTaskModel, effReviewModel, reviewModelConflict, reviewKeyPlaceholder,
  fetchReviewModels, reviewIssues, probeTimer, browsePath, parsePremergeTestCommand, addCiStep,
  removeCiStep, parseCiSteps, qualityExcludeList, _tsListText, _tsSplitList, taskSourceToDraft,
  knowledgeRefToDraft, addKnowledgeRef, knowledgeRefPayload, validateKnowledgeRefs, addTaskSource,
  taskSourcePayload, taskSourceTypeOptions, taskSourceObjectOptions, taskSourceBasePlaceholder,
  taskSourceCredentialLabel, taskSourceCredentialPlaceholder, taskSourceScopeButton,
  taskSourceScopeLabel, taskSourceScopePlaceholder, onTaskSourceObjectChange, taskSourceScopeOptions,
  _taskSourceProjectName, testTaskSource, loadTaskSourceScopes, validateTaskSources, syncVisible,
  syncItems, syncSelected, syncLoading, syncImporting, syncError, syncResult, syncAllChecked,
  syncSelectedCount, tsFmtTime, importSyncSelected, saveProject, tVisible, batchVisible, batchRows,
  batchOptions, batchResult, batchBusy, batchImportBusy, batchImportInput, batchImportInfo,
  batchImportIssues, batchBodyOpen, BATCH_IMPORT_MAX_FILES, BATCH_IMPORT_MAX_BYTES, _blankBatchRow,
  resetBatchRows, addBatchRow, removeBatchRow, toggleBatchBody, batchPriorityOptions, batchRowItem,
  batchItemLabel, triggerBatchImport, onBatchFiles, runBatch, tReadonly, tTitle, tDraft,
  tForceOverwrite, depTasks, tStatus, commentsReadonly, approvalOptions, onTaskStatusChange,
  canRequeueDialog, requeueFromDialog, depTag, depSummary, openDependency, runList, runLoading,
  runOpen, runDetail, runDetailLoading, runArtifact, runArtifactName, runError, txInfo, txLoading,
  txRollbacking, runlogBusy, loadRuns, toggleRun, viewRunArtifact, loadTransaction, txIsolationLabel,
  rollbackRunTx, reviewIssueActing, reviewRejectId, reviewRejectReason, reviewRequeueing,
  reviewBlockingRemaining, reviewAllBlockingRejected, reloadRunDetail, disposeReviewIssue,
  startRejectReviewIssue, confirmRejectReviewIssue, requeueAfterReject, runEventLine, PRI_OPTIONS,
  priOptions, activeTaskProject, projectTaskOptions, projectAssigneeOptions, DRAFT_PREFIX, draftKey,
  draftAvailable, draftTimer, saveDraft, clearDraft, restoreDraft, discardDraft, draftPaused,
  descInputRef, mdInsert, saveTask, cVisible, cEndpoints, cAuthRequired, cAllLoopback, cHint,
  cLoading, cQrSvg, cSelected, cEnableChecked, selectEndpoint, clickEndpoint, cEnableBusy, cEnabled,
  cPasswordConfigured, cEnableNote, genPassword, onEnableToggle, doEnable, copyEndpoint, gVisible,
  gDraft, saveGuide, kVisible, kDraft, scopeOptions, saveSkill, scanVisible, scanSources,
  scanChecked, scanning, importing, scanErr, allScanSkills, checkedPaths, checkAll, invertChecked,
  importChecked, bVisible, bStack, bManual, bNewFolder, bErr, browseTo, pickPath, pickFile,
  newFolder, api, PRI_COLOR, isMobile, viewportHeight, miIcon, beginRestartWait, navigateTo,
  openTaskView, refresh, ui, store, t, tFmt, lookupTierCapability, recordModelTierCaps, tierHintText,
  tierSelectOptions, ProjectFormSection, ProviderHelp, TaskComments, initDialogsState,
} from './dialogsState'
</script>

<template>
  <!-- 人工审批面板：列表绑定 store.state.approvals，5s 轮询自动刷新；
       本面板故意不暂停轮询（store.anyModal 不含 approvalDlg），处理结果即时可见 -->
  <NModal v-model:show="approvalVisible" preset="card" :title="t('待人工审批')"
          style="width: min(640px, 92vw)">
    <div class="hint">
      {{ t('Agent 按访问权限模式（变更前询问 / 自主模式）挂起了以下操作，等待你的决定；') }}
      {{ t('批准后任务继续执行。超过配置的时限无人响应将自动拒绝。') }}
    </div>
    <div class="hint">
      {{ t('风险合入审批由合入前风险策略触发，与工具访问权限无关；批准后才会合入，拒绝或超时保留任务分支。') }}
    </div>
    <div class="hint">
      {{ t('任务执行前审批决定「做不做」（高风险或需求待定的任务），同意后才派发给 Agent；意见必填。') }}
    </div>
    <div v-if="!approvals.length && !riskApprovals.length && !taskApprovals.length" class="appr-empty">
      {{ t('当前没有挂起的审批请求（已处理或超时的条目会自动消失）。') }}
    </div>
    <div v-for="a in approvals" :key="a.id" class="appr">
      <div class="appr-head">
        <NTag size="small" :bordered="false" type="info">{{ a.project }}</NTag>
        <NTag size="small" :bordered="false">{{ a.task_id }}</NTag>
        <NTag size="small" :bordered="false" type="warning">{{ a.tool }}</NTag>
        <span class="hint appr-wait">{{ t('已等待') }} {{ fmtWaited(a.waited_seconds) }} ·
          {{ PERM_LABEL[a.mode] || a.mode }}</span>
      </div>
      <pre class="appr-args">{{ a.args_preview }}</pre>
      <div class="appr-ops">
        <NCheckbox v-model:checked="alwaysAllow[a.id]">{{ t('本任务内始终允许') }} {{ a.tool }}</NCheckbox>
        <div class="btnrow">
          <NButton size="small" :disabled="responding === a.id"
                   @click="respondApproval(a.id, false)">{{ t('拒绝') }}</NButton>
          <NButton size="small" type="primary" :loading="responding === a.id"
                   @click="respondApproval(a.id, true)">{{ t('批准') }}</NButton>
        </div>
      </div>
    </div>
    <div v-if="riskApprovals.length" class="appr-sec">
      <div class="appr-sec-title">{{ t('风险合入审批') }}</div>
      <div v-for="r in riskApprovals" :key="r.id" class="appr risk">
        <div class="appr-head">
          <NTag size="small" :bordered="false" :type="riskLevelType(r.risk_level)">
            {{ riskLevelLabel(r.risk_level) }}
          </NTag>
          <NTag size="small" :bordered="false" type="info">{{ r.project }}</NTag>
          <NTag size="small" :bordered="false">{{ r.task_id }}</NTag>
          <NTag v-if="r.mode === 'quorum'" size="small" :bordered="false" type="warning">
            {{ r.provider || t('会签') }} · {{ r.approved_count || 0 }}/{{ r.required || 0 }}
          </NTag>
          <span class="hint appr-wait">{{ t('已等待') }} {{ fmtWaited(r.waited_seconds) }}</span>
        </div>
        <div class="appr-title">{{ r.title }}</div>
        <div class="risk-reasons">
          <div v-for="(reason, ri) in r.reasons" :key="ri">• {{ reason }}</div>
        </div>
        <div class="hint">
          {{ r.files.length }} {{ t('个文件') }} ·
          <span class="risk-add">+{{ r.additions }}</span>/<span class="risk-del">-{{ r.deletions }}</span>
          · {{ r.branch }}@{{ r.commit }}
        </div>
        <template v-if="r.mode === 'quorum'">
          <div v-if="r.approvers?.length" class="risk-reasons">
            <div v-for="a in r.approvers" :key="a.email">• {{ a.email }} · {{ a.name || a.id }}</div>
          </div>
          <div class="hint" style="display:flex; align-items:center; gap:6px;">
            {{ t('会签由外部 Provider 完成；这里只查看进度，不在本页批准。') }}
            <ProviderHelp />
          </div>
          <div class="btnrow" style="justify-content:flex-end; margin-top:8px">
            <a v-if="r.external_url" :href="r.external_url" target="_blank" rel="noopener">
              <NButton size="small">{{ t('打开审批') }}</NButton>
            </a>
            <NButton size="small" @click="refresh(true)">{{ t('刷新状态') }}</NButton>
          </div>
        </template>
        <template v-else>
          <NInput v-model:value="riskComments[r.id]" type="textarea" :rows="2"
                  :placeholder="t('审批意见（可选）')" />
          <div class="btnrow" style="justify-content:flex-end; margin-top:8px">
            <NButton size="small" :disabled="riskResponding === r.id"
                     @click="respondRiskApproval(r.id, false)">{{ t('拒绝合入') }}</NButton>
            <NButton size="small" type="primary" :loading="riskResponding === r.id"
                     @click="respondRiskApproval(r.id, true)">{{ t('批准合入') }}</NButton>
          </div>
        </template>
      </div>
    </div>
    <!-- 任务级人工审批（执行前）：决定「做不做」；意见必填 -->
    <div v-if="taskApprovals.length" class="appr-sec">
      <div class="appr-sec-title">{{ t('任务执行前审批') }}</div>
      <div v-for="a in taskApprovals" :key="`${a.project}/${a.id}`" class="appr task">
        <div class="appr-head">
          <NTag size="small" :bordered="false" type="warning"><i class="ms sm">pending_actions</i> {{ t('待审批') }}</NTag>
          <NTag size="small" :bordered="false" :color="{ color: PRI_COLOR[a.priority] || '#64748f', textColor: '#fff' }">{{ a.priority }}</NTag>
          <NTag size="small" :bordered="false" type="info">{{ a.project }}</NTag>
          <NTag v-if="a.assignee" size="small" :bordered="false">{{ a.assignee }}</NTag>
          <span v-if="taskApprovalWaited(a.requested_at)" class="hint appr-wait">{{ t('已等待') }} {{ taskApprovalWaited(a.requested_at) }}</span>
        </div>
        <div class="appr-title">{{ a.title }}</div>
        <div class="hint">{{ t('触发依据') }}：{{ a.source }}<template v-if="a.timeout_at"> · {{ t('超时时刻') }} {{ a.timeout_at.slice(5, 16).replace('T', ' ') }}</template></div>
        <NInput v-model:value="taskApprovalComments[a.id]" type="textarea" :rows="2"
                :placeholder="t('审批意见（必填）：说明同意或拒绝的理由')" />
        <div class="btnrow" style="justify-content:flex-end; margin-top:8px">
          <NButton size="small" quaternary @click="ui.approvalDlg = false; openTaskView(a.project, a.id)">
            {{ t('打开任务看讨论') }}
          </NButton>
          <NButton size="small" :disabled="taskApprovalBusy === a.id || !(taskApprovalComments[a.id] || '').trim()"
                   @click="respondTaskApproval(a, false)">{{ t('拒绝执行') }}</NButton>
          <NButton size="small" type="primary" :loading="taskApprovalBusy === a.id"
                  :disabled="!(taskApprovalComments[a.id] || '').trim()"
                  @click="respondTaskApproval(a, true)">{{ t('同意执行') }}</NButton>
        </div>
      </div>
    </div>
  </NModal>
</template>
