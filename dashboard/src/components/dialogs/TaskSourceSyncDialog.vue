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
  <!-- 第三方任务源：同步预览与勾选导入（项目卡片「同步任务」） -->
  <NModal v-model:show="syncVisible" preset="card"
          :title="t('同步任务') + (ui.syncDlg ? ` · ${ui.syncDlg.project} · ${ui.syncDlg.label}` : '')"
          :style="isMobile
            ? { width: '100vw', height: viewportHeight + 'px' }
            : { width: 'min(760px, calc(100vw - 48px))', maxHeight: 'min(820px, calc(100dvh - 48px))' }">
    <div class="sync-body">
      <div class="hint">
        {{ t('勾选要导入的工作项（已导入的默认不勾选）；导入后生成 tasks/*.md 任务文件，已存在的跳过。外部内容按不可信输入处理。') }}
      </div>
      <div v-if="syncError" class="tsrc-result bad">{{ syncError }}</div>
      <div v-if="syncLoading" class="hint" style="padding:10px 0">
        <NSpin size="small" /> {{ t('正在读取外部工作项…') }}
      </div>
      <template v-else-if="syncItems.length && !syncResult">
        <div class="sync-bar">
          <NCheckbox :checked="syncAllChecked" :indeterminate="syncSelectedCount > 0 && !syncAllChecked"
                     @update:checked="(v: boolean) => { syncAllChecked = v }">
            {{ t('全选') }}（{{ syncSelectedCount }} / {{ syncItems.length }}）
          </NCheckbox>
        </div>
        <div class="sync-list">
          <label v-for="it in syncItems" :key="it.external_id" class="sync-item">
            <NCheckbox :checked="!!syncSelected[it.external_id]"
                       @update:checked="(v: boolean) => { syncSelected[it.external_id] = v }" />
            <span class="sync-id">#{{ it.external_id }}</span>
            <span class="sync-title" :title="it.title">{{ it.title }}</span>
            <NTag v-if="it.status" size="tiny" :bordered="false">{{ it.status }}</NTag>
            <NTag v-if="it.exists" size="tiny" :bordered="false">{{ t('已导入') }}</NTag>
            <span v-if="it.assigned_to" class="sync-dim">{{ it.assigned_to }}</span>
            <span v-if="it.updated_at" class="sync-dim">{{ tsFmtTime(it.updated_at) }}</span>
          </label>
        </div>
      </template>
      <div v-else-if="!syncItems.length && !syncError" class="hint" style="padding:10px 0">
        {{ t('没有可导入的未完成工作项（已关闭的不会列出）') }}
      </div>
      <div v-if="syncResult" class="sync-result">
        <div class="sync-summary">
          {{ tFmt('导入 {p0}，跳过 {p1}，失败 {p2}', { p0: syncResult.imported ?? 0, p1: syncResult.skipped ?? 0, p2: syncResult.failed ?? 0 }) }}
        </div>
        <div v-for="err in (syncResult.errors || [])" :key="err.external_id" class="tsrc-result bad">
          #{{ err.external_id }}：{{ err.reason }}
        </div>
      </div>
    </div>
    <template #footer>
      <div class="batch-footer">
        <span class="hint">{{ syncResult ? t('可在项目任务列表查看新导入的任务。') : t('导入按勾选逐条写入，单条失败不影响其他条。') }}</span>
        <div class="batch-actions">
          <NButton @click="syncVisible = false">{{ syncResult ? t('关闭') : t('取消') }}</NButton>
          <NButton v-if="!syncResult" type="primary" :loading="syncImporting"
                   :disabled="syncLoading || !syncSelectedCount"
                   @click="importSyncSelected">
            {{ t('导入选中') }}（{{ syncSelectedCount }}）
          </NButton>
        </div>
      </div>
    </template>
  </NModal>
</template>
