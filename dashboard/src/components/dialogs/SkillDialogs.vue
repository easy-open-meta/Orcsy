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
  <!-- 技能 新建/编辑 -->
  <NModal v-model:show="kVisible" preset="card"
          :title="ui.skillDlg?.original ? tFmt('编辑技能 · {p0}', { p0: ui.skillDlg.original }) : t('新建技能')"
          style="width: min(760px, 94vw)">
    <div class="hint">{{ t('技能存放在 Orcsy 技能库（不落项目目录）；正文为 SKILL.md 的 Markdown 正文，frontmatter 由系统维护。') }}</div>
    <div class="err" v-if="kDraft.err">{{ kDraft.err }}</div>
    <div class="duo">
      <div class="f1"><label>{{ t('技能名（字母数字/下划线/连字符）') }}</label><NInput v-model:value="kDraft.name" placeholder="vue-best-practices" /></div>
      <div class="f1"><label>{{ t('适用范围') }}</label>
        <NSelect v-model:value="kDraft.scope" :options="scopeOptions" /></div>
    </div>
    <label>{{ t('描述（进入 Agent 系统提示词的索引，写清何时该用这个技能）') }}</label>
    <NInput v-model:value="kDraft.description" :placeholder="t('一句话说明技能的用途与适用场景')" />
    <label class="checkline" style="margin-top:4px">
      <NSwitch v-model:value="kDraft.enabled" />
      {{ t('启用（停用后不注入索引，内容保留）') }}
    </label>
    <label>{{ t('技能内容（Markdown 正文，Agent 通过 read_skill 工具按需读取）') }}</label>
    <NInput v-model:value="kDraft.body" type="textarea" class="keditor"
            :autosize="false" :input-props="{ spellcheck: false }"
            style="height: 38vh" :placeholder="t('# 何时使用 / # 步骤与规范 / # 注意事项 …')" />
    <div class="dlg-actions">
      <NButton @click="ui.skillDlg = null">{{ t('取消') }}</NButton>
      <NButton type="primary" @click="saveSkill">{{ t('保存技能') }}</NButton>
    </div>
  </NModal>
  <!-- 扫描 AI 工具技能 -->
  <NModal v-model:show="scanVisible" preset="card" :title="t('扫描 AI 工具的本地技能')"
          style="width: min(660px, 94vw)">
    <div class="hint">{{ t('扫描常见 AI 工具的用户级技能目录（ZCode / 通用 Agent / Claude Code / Codex / OpenCode 等），勾选后整目录复制进 Orcsy 技能库；同一技能在多个工具里重复部署时只显示一次。找不到想要的可点「导入本地技能」手工选目录。') }}</div>
    <div class="err" v-if="scanErr">{{ scanErr }}</div>
    <div v-if="scanning" class="hint">{{ t('扫描中…') }}</div>
    <template v-else>
      <div v-if="!scanSources.length" class="hint">
        {{ t('没有发现常见 AI 工具的技能目录。可手工选择目录导入，或在上述工具里先安装技能。') }}
      </div>
      <div v-if="scanSources.length" class="scan-toolbar">
        <span class="hint">{{ t('共') }} {{ allScanSkills.length }} {{ t('个技能，已选') }} {{ checkedPaths.length }} {{ t('个') }}</span>
        <NButton size="tiny" @click="checkAll">{{ t('全选') }}</NButton>
        <NButton size="tiny" @click="invertChecked">{{ t('反选') }}</NButton>
      </div>
      <div v-for="src in scanSources" :key="src.path" class="scan-group">
        <div class="scan-tool">{{ src.tool }} <span class="scan-path">{{ src.path }}</span></div>
        <label v-for="k in src.skills" :key="k.path" class="scan-item">
          <input type="checkbox" v-model="scanChecked[k.path]" />
          <span class="scan-name">{{ k.name }}</span>
          <span class="scan-desc">{{ k.description || t('（无描述）') }}</span>
          <NTag v-if="k.exists" size="small" :bordered="false">{{ t('已导入') }}</NTag>
        </label>
      </div>
    </template>
    <div class="dlg-actions">
      <NButton @click="ui.skillScanDlg = false">{{ t('取消') }}</NButton>
      <NButton type="primary" :loading="importing" :disabled="!checkedPaths.length" @click="importChecked">
        {{ t('导入选中') }}（{{ checkedPaths.length }}）
      </NButton>
    </div>
  </NModal>
</template>
