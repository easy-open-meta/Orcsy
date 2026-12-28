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
  <!-- 手机连接向导：可达地址清单 + 扫码二维码 + 开放指引 -->
  <NModal v-model:show="cVisible" preset="card" :title="t('手机远程连接')"
          style="width: min(480px, 94vw)">
    <div class="hint">{{ t('手机与电脑连同一 Wi-Fi（或经反代/内网穿透/公网域名），用手机相机扫码直达看板；') }}
      {{ t('首次打开需输入登录密码') }}{{ cAuthRequired ? t('（已开启访问鉴权）') : t('（未开启鉴权可直接访问）') }}。</div>
    <!-- 仅监听 127.0.0.1：不渲染打不开的回环二维码，展示一键开启 + 手动指引 -->
    <div class="ep-guide" v-if="cAllLoopback && !cLoading">
      <div class="ep-guide-title"><i class="ms sm">warning</i> {{ t('手机现在还连不上：看板只监听了本机回环（127.0.0.1）') }}</div>
      <div class="ep-enable">
        <NCheckbox :checked="cEnableChecked" :disabled="cEnableBusy || cEnabled"
                   @update:checked="onEnableToggle">
          {{ t('一键开放手机访问（自动改配置并重启应用）') }}
        </NCheckbox>
        <div class="ep-enable-note" v-if="cEnabled"><i class="ms sm">check_circle</i> {{ t('已开放（配置已保存）') }}{{ cEnableNote ? '——' + cEnableNote : t('，应用重启中，请稍候…') }}</div>
      </div>
      <div class="ep-guide-steps">
        <div>{{ t('手动方式：打开 config.yaml（数据目录下），把') }} <code>web.host</code> {{ t('改为') }} <code>0.0.0.0</code>，
          {{ t('设置') }} <code>web.auth_password</code> {{ t('登录密码后重启。') }}</div>
      </div>
      <div class="ep-guide-hint" v-if="cHint">{{ cHint }}</div>
    </div>
    <NSpin :show="cLoading">
      <div class="qr-wrap" v-if="cSelected">
        <div v-if="cQrSvg" class="qr-svg" v-html="cQrSvg" />
        <div v-else class="qr-empty">{{ t('二维码生成失败，请直接输入下方地址') }}</div>
        <div class="qr-url">{{ cSelected }}</div>
      </div>
      <div class="ep-list">
        <button v-for="e in cEndpoints" :key="e.url" class="ep-item"
                :class="{ on: cSelected === e.url, off: e.active === false }"
                @click="clickEndpoint(e)">
          <span class="ep-name">{{ e.name }}</span>
          <span class="ep-url">{{ e.url }}</span>
        </button>
      </div>
      <div class="dlg-actions">
        <NButton size="small" :disabled="!cSelected" @click="copyEndpoint(cSelected)">{{ t('复制地址') }}</NButton>
        <NButton size="small" type="primary" @click="ui.connectDlg = false">{{ t('完成') }}</NButton>
      </div>
    </NSpin>
  </NModal>
</template>
