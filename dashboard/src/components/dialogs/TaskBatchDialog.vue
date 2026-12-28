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
  <!-- 任务源 M1：批量添加（逐行填写标题 + 优先级） -->
  <NModal v-model:show="batchVisible" preset="card"
          :title="t('批量添加任务') + (ui.batchDlg ? ` · ${ui.batchDlg.project}` : '')"
          :style="isMobile
            ? { width: '100vw', height: viewportHeight + 'px' }
            : { width: 'min(720px, calc(100vw - 48px))', maxHeight: 'min(820px, calc(100dvh - 48px))' }">
    <div class="batch-body">
      <div class="hint">
        {{ t('逐行填写任务标题并选择优先级，点 + 新增一行；空行不会创建任务，单行 ≤200 字，一次 ≤200 行。') }}
      </div>
      <div class="hint">
        {{ t('也可以导入 .md / .markdown：优先用 frontmatter title 或首个一级标题作任务标题，其余内容写入正文。') }}
      </div>
      <div class="batch-input-head">
        <span class="h-title">{{ t('任务标题') }}</span>
        <span class="h-pri">{{ t('优先级') }}</span>
        <span class="h-gap"></span>
      </div>
      <div class="batch-rows">
        <div v-for="(row, idx) in batchRows" :key="idx" class="batch-input-item">
          <div class="batch-input-row">
            <NInput v-model:value="row.title" class="batch-title-input"
                    :maxlength="200" :placeholder="t('任务标题')"
                    @keyup.enter="addBatchRow" />
            <NSelect v-model:value="row.priority" class="batch-pri-select"
                     :options="batchPriorityOptions" />
            <span v-if="batchRowItem(idx + 1)" class="batch-status"
                  :class="`s-${batchRowItem(idx + 1)?.status}`">
              {{ batchItemLabel(batchRowItem(idx + 1)!) }}
            </span>
            <span v-else class="batch-status"></span>
            <NButton quaternary size="small" class="batch-row-del"
                     :disabled="batchRows.length <= 1"
                     :title="t('删除这一行')"
                     @click="removeBatchRow(idx)">×</NButton>
          </div>
          <div v-if="row.source" class="batch-doc-line">
            <NButton text size="tiny" type="primary" @click="toggleBatchBody(idx)">
              {{ t('正文') }} · {{ row.description.length }} {{ t('字') }}
            </NButton>
            <span class="hint batch-doc-source" :title="row.source">{{ row.source }}</span>
          </div>
          <NInput v-if="batchBodyOpen === idx" v-model:value="row.description"
                  type="textarea" :rows="5" class="batch-body-edit"
                  :placeholder="t('任务正文（Markdown）')" />
        </div>
      </div>
      <div class="batch-add-rowline">
        <NButton dashed class="batch-add-row" :disabled="batchRows.length >= 200"
                 @click="addBatchRow">
          + {{ t('添加一行') }}
        </NButton>
        <NButton dashed :loading="batchImportBusy" :disabled="batchImportBusy"
                 @click="triggerBatchImport">
          {{ t('导入 MD 文档') }}
        </NButton>
        <input ref="batchImportInput" class="batch-file-input" type="file"
               accept=".md,.markdown,text/markdown" multiple @change="onBatchFiles" />
      </div>
      <div v-if="batchImportInfo" class="hint">{{ batchImportInfo }}</div>
      <div v-if="batchImportIssues.length" class="batch-preview">
        <div v-for="item in batchImportIssues.slice(0, 50)"
             :key="`${item.line}-${item.source || item.title}`" class="batch-row">
          <span class="batch-line">#{{ item.line }}</span>
          <span class="batch-title">{{ item.source || item.title }}</span>
          <span class="batch-status" :class="`s-${item.status}`">{{ batchItemLabel(item) }}</span>
          <span v-if="item.error" class="hint batch-error">{{ item.error }}</span>
        </div>
      </div>
      <div class="batch-checks">
        <NCheckbox v-model:checked="batchOptions.skip_duplicates">{{ t('跳过重复标题（现有任务与批内重复）') }}</NCheckbox>
        <NCheckbox v-model:checked="batchOptions.include_archived">{{ t('包含已归档任务一起查重') }}</NCheckbox>
      </div>
      <div v-if="batchResult" class="batch-preview">
        <div class="hint">
          {{ tFmt('创建 {p0}，跳过 {p1}，失败 {p2}', { p0: batchResult.created_count, p1: batchResult.skipped_count, p2: batchResult.error_count }) }}
        </div>
        <div v-for="item in (batchResult.items || []).filter(x => x.status !== 'created').slice(0, 50)"
             :key="`${item.line}-${item.title}`" class="batch-row">
          <span class="batch-line">#{{ item.line }}</span>
          <span class="batch-pri">{{ item.priority || '-' }}</span>
          <span class="batch-title">{{ item.title || t('（空标题）') }}</span>
          <span class="batch-status" :class="`s-${item.status}`">{{ batchItemLabel(item) }}</span>
          <span v-if="item.error" class="hint batch-error">{{ item.error }}</span>
        </div>
        <div v-if="batchResult.items.length > 50" class="hint">
          {{ t('仅显示前 50 条') }}
        </div>
      </div>
    </div>
    <template #footer>
      <div class="batch-footer">
        <span class="hint">{{ t('创建按行返回结果，单行失败不影响其他行。') }}</span>
        <div class="batch-actions">
          <NButton @click="batchVisible = false">{{ t('取消') }}</NButton>
          <NButton type="primary" :loading="batchBusy" :disabled="batchBusy"
                   @click="runBatch">{{ t('批量添加') }}</NButton>
        </div>
      </div>
    </template>
  </NModal>
</template>
