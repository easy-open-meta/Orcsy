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
  <!-- 任务 编辑/新建/只读查看。
       移动端（≤768px）切换为全屏抽屉（Sheet）：吸顶操作条（取消/保存常驻可视区，
       软键盘顶起时仍可触达）+ Markdown 快捷工具条 + 草稿恢复提示；高度跟随
       visualViewport（键盘弹起自动压缩滚动区，杜绝遮挡） -->
  <NModal v-model:show="tVisible" preset="card" :title="tTitle"
          :class="isMobile ? 'tsheet' : 'tdlg'"
          :style="isMobile
            ? { width: '100vw', height: viewportHeight + 'px', maxHeight: viewportHeight + 'px' }
            : { width: 'min(560px, 92vw)', maxHeight: 'min(92vh, 880px)',
                display: 'flex', flexDirection: 'column' }">
    <!-- 移动端吸顶操作条：保存/取消永远固定在最顶端 -->
    <div class="tsheet-bar" v-if="isMobile">
      <NButton size="small" quaternary @click="ui.taskDlg = null">{{ tReadonly ? t('关闭') : t('取消') }}</NButton>
      <span class="tsheet-title">{{ tTitle }}</span>
      <NButton v-if="canRequeueDialog" size="small" type="primary"
               @click="requeueFromDialog">{{ t('重新入队') }}</NButton>
      <NButton v-else-if="!tReadonly" size="small" type="primary"
               @click="saveTask(tForceOverwrite)">{{ t('保存') }}</NButton>
    </div>
    <!-- 未保存草稿恢复提示：来电/切后台被杀后重开不丢输入 -->
    <div class="draftbar" v-if="draftAvailable">
      <span class="draftbar-msg">{{ t('检测到未保存的草稿') }}</span>
      <NButton size="tiny" type="primary" @click="restoreDraft">{{ t('恢复') }}</NButton>
      <NButton size="tiny" quaternary @click="discardDraft">{{ t('丢弃') }}</NButton>
    </div>
    <div class="hint" v-if="tReadonly && tStatus === 'awaiting_approval'">{{ t('任务正在等待人工审批：正文只读，可在下方评论区填写意见并同意或拒绝。') }}</div>
    <div class="hint" v-else-if="tReadonly && tStatus === 'open'">{{ t('任务已回到待办，下个调度周期会执行；关闭后重新打开即可编辑正文。') }}</div>
    <div class="hint" v-else-if="tReadonly && tStatus === 'cancelled'">{{ t('任务已取消；点下方「重新入队」改回待办后即可编辑。') }}</div>
    <div class="hint" v-else-if="tReadonly">{{ t('该任务不在待办状态（已归档/执行中/受阻），只读查看；重新入队后再编辑。') }}</div>
    <div class="hint" v-else>{{ t('仅待办（open）状态的任务可编辑；执行中/受阻的任务请等本轮结束后再改。') }}</div>
    <div class="err" v-if="tDraft.err">{{ tDraft.err }}</div>
    <div class="duo">
      <div class="f1"><label>{{ t('任务 ID（留空自动生成：优先级-标题）') }}</label><NInput v-model:value="tDraft.id" :disabled="tDraft.idLocked" placeholder="fix-login-timeout" /></div>
      <div class="f1"><label>{{ t('优先级') }}</label>
        <NSelect v-model:value="tDraft.priority" :options="priOptions" :disabled="tReadonly" /></div>
    </div>
    <label>{{ t('标题') }}</label>
    <NInput v-model:value="tDraft.title" :disabled="tReadonly" :placeholder="t('一句话描述要做什么')" />
    <div class="duo">
      <div class="f1"><label>{{ t('标签（逗号分隔）') }}</label><NInput v-model:value="tDraft.labels" :disabled="tReadonly" placeholder="bug, ui" /></div>
      <div class="f1">
        <label>{{ t('指派执行角色') }}</label>
        <NSelect v-model:value="tDraft.assignee" :options="projectAssigneeOptions" :disabled="tReadonly" filterable tag clearable :placeholder="t('留空自动认领')" />
      </div>
    </div>
    <!-- 执行前人工审批（三态）：任务标注优先于全局开关 -->
    <div v-if="!tReadonly" style="margin-bottom: 6px;">
      <label>{{ t('执行前人工审批') }}</label>
      <NSelect v-model:value="tDraft.approval" :options="approvalOptions" />
    </div>
    <div v-else-if="tDraft.approval || tStatus === 'awaiting_approval'" class="hint" style="margin-top: 6px;">
      <i class="ms sm">rule</i>
      <template v-if="tDraft.approval === 'must'">{{ t('此任务执行前必须人工审批') }}</template>
      <template v-else-if="tDraft.approval === 'no'">{{ t('此任务豁免执行前人工审批') }}</template>
      <template v-else>{{ t('此任务按全局设置决定是否需要执行前审批') }}</template>
    </div>
    <div style="margin-bottom: 6px;">
      <label>{{ t('前置依赖任务（全部完成后本任务方可认领执行）') }}</label>
      <NSelect v-model:value="tDraft.depends_on" multiple filterable :options="projectTaskOptions" :disabled="tReadonly" :placeholder="t('选择依赖的前置任务（可选）...')" />
      <div v-if="tDraft.parent_id" class="hint" style="margin-top: 4px;">
        <i class="ms sm">link</i> {{ t('关联父需求/来源任务：') }}
        <button type="button" class="deplink" @click="openDependency(tDraft.parent_id)">
          <i class="ms sm">open_in_new</i>{{ tDraft.parent_id }}
        </button>
        {{ tDraft.qa_round ? tFmt('· 回归轮次 #{p0}', { p0: tDraft.qa_round }) : '' }}
      </div>
      <div v-if="depTasks.length" class="deplist">
        <div class="deplist-head">{{ t('前置任务成果（点击任务打开详情）') }}</div>
        <div v-for="d in depTasks" :key="d.id" class="depitem">
          <NTag size="tiny" :bordered="false" :type="depTag(d).type">{{ depTag(d).label }}</NTag>
          <button type="button" class="deplink" :disabled="d.missing" @click="openDependency(d.id)">
            <i class="ms sm">open_in_new</i>{{ d.id }}<template v-if="d.title"> · {{ d.title }}</template>
          </button>
          <span v-if="d.summary" class="depsum" :title="d.summary">{{ depSummary(d.summary) }}</span>
        </div>
      </div>
    </div>
    <label>{{ t('任务描述（Markdown 正文）') }}</label>
    <!-- 移动端 Markdown 快捷工具条：一键插入标题/待办/加粗/代码块 -->
    <div class="md-bar" v-if="isMobile && !tReadonly">
      <button type="button" @click="mdInsert('# ', '')">H1</button>
      <button type="button" @click="mdInsert('## ', '')">H2</button>
      <button type="button" @click="mdInsert('- [ ] ', '')"><i class="ms sm">check_box</i> {{ t('待办') }}</button>
      <button type="button" @click="mdInsert('- ', '')"><i class="ms sm">format_list_bulleted</i> {{ t('列表') }}</button>
      <button type="button" @click="mdInsert('**', '**')">{{ t('B 粗体') }}</button>
      <button type="button" :title="t('行内代码')" @click="mdInsert('`', '`')"><i class="ms sm">code</i></button>
      <button type="button" :title="t('代码块')" @click="mdInsert('\n```\n', '\n```\n')"><i class="ms sm">integration_instructions</i></button>
    </div>
    <NInput ref="descInputRef" v-model:value="tDraft.description" type="textarea" :disabled="tReadonly" :autosize="{ minRows: 5, maxRows: 14 }" />
    <!-- 评论区（@ 成员征求意见）+ 执行前审批操作：归档/终态只读回看，其余状态可评论 -->
    <TaskComments v-if="ui.taskDlg?.id" :project="ui.taskDlg.project" :task-id="ui.taskDlg.id"
                  :readonly="commentsReadonly" :status="tStatus" @status-change="onTaskStatusChange" />
    <!-- 结构化审查意见（从正文「## 审查结果」节解析）：severity 色标条目列表 -->
    <template v-if="reviewIssues.length">
      <label style="margin-top:10px">{{ t('审查意见（独立审查 Agent 退回的问题清单）') }}</label>
      <div class="review-issues">
        <div v-for="(it, idx) in reviewIssues" :key="idx" class="review-issue">
          <NTag size="tiny" :type="it.severity === 'blocker' ? 'error' : it.severity === 'major' ? 'warning' : 'default'"
                :bordered="false">{{ it.severity }}</NTag>
          <span class="ri-loc">{{ it.loc }}</span>
          <span class="ri-msg">{{ it.message }}</span>
        </div>
      </div>
    </template>
    <!-- 运行台账（V1-R1）：历史 run 列表 + 事件回放 + 工件查看（只读） -->
    <div v-if="ui.taskDlg?.id" class="runsec">
      <div class="runsec-head">
        <label style="margin:0">{{ t('运行记录') }}</label>
        <span class="hint" style="margin:0">{{ runList.length ? tFmt('{p0} 次', { p0: runList.length }) : t('暂无') }}</span>
        <NButton size="tiny" quaternary :loading="runLoading" :disabled="runlogBusy"
                 @click="loadRuns">{{ t('刷新') }}</NButton>
      </div>
      <div v-if="runlogBusy" class="hint">
        {{ t('运行台账正在迁移目录，暂不可回放；迁移完成后自动恢复。') }}
      </div>
      <div v-if="!runLoading && !runList.length" class="hint">
        {{ t('暂无运行记录：任务首次执行后生成；配置 runlog.enabled=false 时不记录。') }}
      </div>
      <div v-for="r in runList" :key="r.run_id" class="runrow">
        <div class="runrow-head clickable" :class="{ disabled: runlogBusy }"
             @click="toggleRun(r)">
          <span class="run-badge" :class="`o-${r.outcome || 'running'}`">{{ r.outcome || 'running' }}</span>
          <span class="run-time">{{ (r.started_at || '').slice(5, 16).replace('T', ' ') }}</span>
          <span class="run-meta">{{ r.role || r.agent_name || 'agent' }} · {{ r.event_count }} {{ t('事件') }}{{ r.review_verdict ? t(' · 审查 ') + r.review_verdict : '' }}</span>
          <span class="run-toggle"><i class="ms sm">{{ runOpen === r.run_id ? 'expand_more' : 'chevron_right' }}</i></span>
        </div>
        <div v-if="runOpen === r.run_id" class="run-detail">
          <div v-if="runDetailLoading" class="hint">{{ t('加载中…') }}</div>
          <template v-else-if="runDetail">
            <div v-if="runError" class="err">{{ runError }}</div>
            <div class="hint">
              exit: {{ runDetail.meta.exit_reason || '-' }} · tokens:
              {{ runDetail.meta.tokens?.prompt_tokens || 0 }}+{{ runDetail.meta.tokens?.completion_tokens || 0 }}
              <template v-if="runDetail.meta.commit"> · commit {{ runDetail.meta.commit }}</template>
            </div>
            <div class="run-actions">
              <NButton v-for="a in runDetail.artifacts" :key="a.name" size="tiny" quaternary
                       :disabled="runlogBusy"
                       :type="runArtifactName === a.name ? 'primary' : 'default'"
                       @click="viewRunArtifact(r, a.name)">{{ a.name }}</NButton>
            </div>
            <div v-if="txLoading" class="hint">{{ t('加载事务记录…') }}</div>
            <div v-else-if="txInfo?.exists && txInfo.run_id === r.run_id" class="tx-row">
              <div class="tx-head">
                <i class="ms sm">history</i>
                <span>{{ t('事务') }} <b>{{ txInfo.status }}</b></span>
                <span class="hint" style="margin:0">
                  base {{ (txInfo.transaction?.base_commit || '').slice(0, 8) || '-' }} ·
                  {{ txIsolationLabel(txInfo.transaction?.isolation) }}
                  <template v-if="txInfo.transaction?.processes_killed !== undefined">
                    · {{ t('进程') }} {{ txInfo.transaction?.processes_killed || 0 }}
                  </template>
                  <template v-if="txInfo.transaction?.ports_released !== undefined">
                    · {{ t('端口') }} {{ txInfo.transaction?.ports_released || 0 }}
                  </template>
                </span>
              </div>
              <div v-if="!txInfo.rollbackable" class="hint">{{ txInfo.reason || t('当前不可回滚') }}</div>
              <NButton v-else size="tiny" type="warning" :loading="txRollbacking"
                       :disabled="runlogBusy" @click="rollbackRunTx(r)">
                {{ t('回滚到此事务基线') }}
              </NButton>
            </div>
            <div v-if="(runDetail.review_issues || []).length" class="run-review-issues">
              <div class="run-review-head">
                <i class="ms sm">rate_review</i>
                {{ t('审查意见裁决') }}
                <span class="hint" style="margin:0">
                  {{ tFmt('阻断项剩余 {p0}', { p0: reviewBlockingRemaining }) }}
                </span>
              </div>
              <div v-for="(issue, idx) in runDetail.review_issues" :key="issue.issue_id || idx"
                   class="run-review-issue">
                <div class="run-ri-head">
                  <span class="run-ri-sev" :class="`sev-${issue.severity || 'minor'}`">{{ issue.severity || 'minor' }}</span>
                  <span class="run-ri-loc">{{ issue.file || t('（门禁输出）') }}<template v-if="issue.line">:{{ issue.line }}</template></span>
                  <span v-if="issue.disposition" class="run-ri-disp" :class="`d-${issue.disposition}`">
                    {{ issue.disposition === 'rejected' ? t('已驳回') : (issue.disposition === 'accepted' ? t('已接受') : t('已撤回')) }}
                  </span>
                  <span v-if="issue.repro_verified === false" class="run-ri-disp d-rejected">{{ t('未复现') }}</span>
                </div>
                <div class="run-ri-msg">{{ issue.message }}</div>
                <div v-if="issue.criterion" class="hint">{{ t('验收标准') }}：{{ issue.criterion }}</div>
                <div v-if="issue.evidence" class="hint">{{ t('证据') }}：{{ issue.evidence }}</div>
                <div v-if="issue.repro_command?.length" class="hint">
                  {{ t('复现命令') }}：<code>{{ issue.repro_command.join(' ') }}</code>
                </div>
                <div v-if="issue.disposition_reason" class="hint">{{ t('驳回理由') }}：{{ issue.disposition_reason }}</div>
                <div v-if="!issue.disposition && !runlogBusy && tStatus !== 'done' && tStatus !== 'in_progress'" class="run-ri-actions">
                  <NButton size="tiny" :loading="reviewIssueActing === issue.issue_id"
                           :disabled="!!reviewIssueActing"
                           @click="disposeReviewIssue(r, issue, 'accept')">{{ t('接受') }}</NButton>
                  <NButton size="tiny" type="warning" :disabled="!!reviewIssueActing"
                           @click="startRejectReviewIssue(issue)">{{ t('驳回') }}</NButton>
                </div>
                <div v-if="reviewRejectId === issue.issue_id" class="run-ri-reject">
                  <NInput v-model:value="reviewRejectReason" type="textarea" :rows="2"
                          :placeholder="t('驳回理由（必填）：为什么该意见不成立或不应修改')" />
                  <NButton size="tiny" type="warning"
                           :loading="reviewIssueActing === issue.issue_id"
                           @click="confirmRejectReviewIssue(r, issue)">{{ t('确认驳回') }}</NButton>
                  <NButton size="tiny" quaternary @click="reviewRejectId = ''">{{ t('取消') }}</NButton>
                </div>
              </div>
              <div v-if="reviewAllBlockingRejected && tStatus !== 'done' && tStatus !== 'in_progress'" class="run-ri-requeue">
                <NButton size="tiny" type="primary" :loading="reviewRequeueing"
                         @click="requeueAfterReject(r)">{{ t('重新入队（应用驳回）') }}</NButton>
                <span class="hint">{{ t('下一轮审查不会再把已驳回项作为阻断；任务会重新执行/复审。') }}</span>
              </div>
            </div>
            <pre v-if="runArtifact" class="run-artifact">{{ runArtifact }}</pre>
            <div v-if="runDetail.event_total > runDetail.events.length" class="hint">
              {{ t('仅显示前') }} {{ runDetail.events.length }} / {{ runDetail.event_total }} {{ t('条事件（可在 meta.json 查看完整计数）') }}
            </div>
            <div class="run-events">
              <div v-for="e in runDetail.events" :key="e.seq" class="run-event">
                <span class="re-seq">{{ e.seq }}</span>
                <span class="re-type">{{ e.type }}</span>
                <span class="re-ts">{{ (e.ts || '').slice(11, 19) }}</span>
                <span class="re-data">{{ runEventLine(e) }}</span>
              </div>
            </div>
          </template>
        </div>
      </div>
    </div>
    <div class="dlg-actions" v-if="!isMobile">
      <NButton @click="ui.taskDlg = null">{{ tReadonly ? t('关闭') : t('取消') }}</NButton>
      <NButton v-if="canRequeueDialog" type="primary" @click="requeueFromDialog">{{ t('重新入队') }}</NButton>
      <NButton v-else-if="!tReadonly" type="primary" @click="saveTask(tForceOverwrite)">{{ t('保存') }}</NButton>
    </div>
  </NModal>
</template>
