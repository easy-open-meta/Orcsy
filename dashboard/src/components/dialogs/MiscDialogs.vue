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
  <!-- AGENT.md 编辑 -->
  <NModal v-model:show="gVisible" preset="card" class="gdlg"
          :title="ui.guideDlg ? tFmt('编辑指引 · {p0}', { p0: ui.guideDlg.project }) : t('编辑指引')"
          style="width: min(860px, 94vw)">
    <div class="hint" v-if="gDraft.file">{{ gDraft.file }}</div>
    <div class="err" v-if="gDraft.err">{{ gDraft.err }}</div>
    <NInput v-model:value="gDraft.content" type="textarea" class="geditor"
            :autosize="false" :input-props="{ spellcheck: false }"
            style="height: 55vh" />
    <div class="dlg-actions">
      <NButton @click="ui.guideDlg = null">{{ t('取消') }}</NButton>
      <NButton type="primary" @click="saveGuide">{{ t('保存指引') }}</NButton>
    </div>
  </NModal>
  <!-- 目录/文件选择器（browserMode='file' 时点文件即选中，如手动导入更新包） -->
  <NModal v-model:show="bVisible" preset="card"
          :title="ui.browserMode === 'file' ? t('选择本地文件') : t('选择本地目录')"
          style="width: min(560px, 92vw)">
    <div class="brow-crumb">
      <!-- parent=="" 是盘符列表根入口（可点）；仅 null/undefined 才禁用 -->
      <NButton size="small" @click="browseTo(bStack?.parent ?? '')"
               :disabled="bStack?.parent == null"><i class="ms sm">arrow_upward</i> {{ t('上一级') }}</NButton>
      <span class="bcur">{{ bStack?.path || t('（请选择盘符 / 常用目录）') }}</span>
    </div>
    <div class="blist">
      <div v-for="d in bStack?.dirs || []" :key="d" class="bitem" @click="browseTo(d)">{{ d }}</div>
      <template v-if="ui.browserMode === 'file'">
        <div v-for="f in bStack?.files || []" :key="f" class="bitem bfile" @click="pickFile(f)">
          {{ f.split('\\').pop()?.split('/').pop() }}
        </div>
        <div v-if="bStack && !bStack.files?.length" class="bempty">{{ t('（当前目录没有文件）') }}</div>
      </template>
      <div v-else-if="bStack && !bStack.dirs.length" class="bempty">{{ bStack.note || t('（没有子目录，可直接用下面的路径框）') }}</div>
    </div>
    <div class="pathline" style="margin-bottom:8px">
      <NInput v-model:value="bNewFolder" size="small" :placeholder="t('在当前目录下新建文件夹，输入名称')"
              @keydown.enter="newFolder" />
      <NButton size="small" @click="newFolder">{{ t('＋ 新建文件夹') }}</NButton>
    </div>
    <div class="pathline">
      <NInput v-model:value="bManual" :placeholder="t('或直接粘贴完整路径')" @keydown.enter="pickPath" />
      <NButton type="primary" @click="pickPath">{{ ui.browserMode === 'file' ? t('使用此文件') : t('使用此目录') }}</NButton>
    </div>
    <div class="dlg-actions"><NButton @click="ui.browserDlg = false">{{ t('取消') }}</NButton></div>
  </NModal>
</template>
