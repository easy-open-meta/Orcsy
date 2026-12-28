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
  <!-- 项目 新建/编辑 -->
  <NModal v-model:show="pVisible" preset="card" :title="ui.projectDlg?.original ? t('编辑项目') : t('新建项目')"
          class="project-dialog" :class="{ 'project-dialog-mobile': isMobile }"
          :style="isMobile
            ? { width: '100vw', height: viewportHeight + 'px', maxHeight: viewportHeight + 'px' }
            : { width: 'min(800px, calc(100vw - 48px))', maxHeight: 'min(880px, calc(100dvh - 48px))' }"
          :header-style="{ flexShrink: 0 }"
          :content-style="{ flex: '1 1 auto', padding: '0', minHeight: '0', overflowY: 'auto', overscrollBehavior: 'contain' }"
          :footer-style="{ padding: '0', flexShrink: 0 }">
    <div class="project-content">
    <section class="project-basics">
    <h3 class="project-basics-title">{{ t('基础信息') }}</h3>
    <div class="duo">
      <div class="f1"><label>{{ t('项目名（字母/数字/连字符）') }}</label><NInput v-model:value="pDraft.name" placeholder="my-app" /></div>
      <div class="f1"><label>{{ t('每轮最多任务数') }}</label><NInputNumber v-model:value="pDraft.max_tasks" :min="1" :max="50" /></div>
    </div>
    <label>{{ t('项目路径（本地目录）') }}</label>
    <div class="pathline">
      <NInput v-model:value="pDraft.path" placeholder="D:\Repos\my-app" />
      <NButton @click="browsePath">{{ t('选择…') }}</NButton>
    </div>
    <div class="duo">
      <div class="f1"><label>{{ t('任务目录（相对项目根）') }}</label><NInput v-model:value="pDraft.tasks_dir" /></div>
      <div class="f1"><label>{{ t('指引文件') }}</label><NInput v-model:value="pDraft.guide_file" /></div>
    </div>
    </section>
    <ProjectFormSection :title="t('执行设置')" icon="tune" :summary="pDraft.branch || t('工作分支（可选，默认当前分支）')">
    <div class="duo">
      <div class="f1"><label>{{ t('工具循环轮数上限（-1 = 不设上限）') }}</label>
        <NInputNumber v-model:value="pDraft.max_turns" :min="-1" :max="200"
                      :placeholder="t('40；填 -1 不设上限（靠 finish/强制停止兜底）')" /></div>
      <div class="f1"><label>{{ t('工作分支（可选，默认当前分支）') }}</label><NInput v-model:value="pDraft.branch" placeholder="main" /></div>
    </div>
    <label>{{ t('命令白名单（逗号分隔，留空用默认：python/pytest/node/npm/git…）') }}</label>
    <NInput v-model:value="pDraft.cmds" placeholder="python, pytest, npm, dotnet" />
    <template v-if="!ui.projectDlg?.original">
      <label style="margin-top:10px">
        {{ t('技术栈（按路径自动探测预填，可修改；保存时写入 AGENT.md 的 Project 节，留空不填）') }}
      </label>
      <div class="duo">
        <div class="f1"><label>{{ t('技术栈 Stack') }}</label><NInput v-model:value="pDraft.stack" placeholder="Node.js (Vue)" /></div>
        <div class="f1"><label>{{ t('本地运行 Run') }}</label><NInput v-model:value="pDraft.run" placeholder="npm run dev" /></div>
        <div class="f1"><label>{{ t('测试 Test') }}</label><NInput v-model:value="pDraft.test" placeholder="npm test" /></div>
      </div>
    </template>
    <div class="premerge-test" style="margin-top:12px; padding:10px; border:1px solid var(--line); border-radius:6px">
      <div class="duo">
        <div class="f1">
          <label>{{ t('编码执行器') }}</label>
          <NSelect v-model:value="pDraft.runner" :options="runnerOptions" />
        </div>
        <div class="f1" v-if="pDraft.runner === 'external'">
          <label>{{ t('外部 Harness（config.yaml → harnesses）') }}</label>
          <NSelect v-model:value="pDraft.harness" :options="harnessOptions" clearable
                   :placeholder="harnessOptions.length ? '' : t('尚未注册任何 Harness')" />
        </div>
      </div>
      <div class="hint" style="margin-top:6px">
        {{ t('builtin = 内置 Agent 工具循环；external = 使用 config.yaml 注册的本机可信 CLI。外部 Harness 仅用于已启用 Git worktree 的代码任务，PM/QA 仍走 builtin；开启审查时必须配置 model_identity，硬预算需要 reports_usage。') }}
      </div>
      <div v-if="externalHarnessBlockReason" class="hint" style="margin-top:2px;">
        {{ t('外部 Harness 不可用：') + externalHarnessBlockReason }}
      </div>
      <div class="hint" style="margin-top:2px">
        {{ t('成员级可在「项目小组」名册中单独覆盖执行器；规划/测试/审查角色运行期强制 builtin。') }}
      </div>
    </div>
    <div class="premerge-test" style="margin-top:12px; padding:10px; border:1px solid var(--line); border-radius:6px">
      <label class="checkline">
        <NCheckbox v-model:checked="pDraft.premerge_test_enabled" />
        {{ t('启用合并前复测（项目级 opt-in）') }}
      </label>
      <div class="hint" style="margin-top:6px">
        {{ t('启用后，在隔离候选工作区合入最新已验收基线后重测；主工作区须干净，或仅包含与 stage 一致的已落地增量。测试失败将保留任务分支，等待人工检查与重新入队。') }}
      </div>
      <div v-if="pDraft.premerge_test_enabled || pDraft.premerge_test_command.trim()" style="margin-top:8px">
        <label>{{ t('复测命令 argv（JSON 字符串数组，不使用 shell 解析）') }}</label>
        <NInput v-model:value="pDraft.premerge_test_command" type="textarea" :rows="2"
                placeholder="[&quot;npm&quot;, &quot;test&quot;]" />
      </div>
    </div>
    <div class="premerge-test" style="margin-top:12px; padding:10px; border:1px solid var(--line); border-radius:6px">
      <label class="checkline">
        <NCheckbox v-model:checked="pDraft.ci_enabled" />
        {{ t('启用合入前 CI 门禁（lint / 类型 / 构建 / 测试）') }}
      </label>
      <div class="hint" style="margin-top:6px">
        {{ t('步骤在任务 worktree 的已提交成果上按顺序执行；必需步骤失败会跳过 AI 审查并转返工，可选步骤失败只记录告警。命令为 argv JSON 数组、不经 shell，且须在命令白名单内。') }}
      </div>
      <div v-if="pDraft.ci_enabled || pDraft.ci_steps.length" style="margin-top:8px">
        <div v-for="(s, i) in pDraft.ci_steps" :key="i"
             style="display:flex; gap:8px; align-items:flex-end; flex-wrap:wrap; margin-bottom:8px">
          <div style="width:130px">
            <label>{{ t('名称') }}</label>
            <NInput v-model:value="s.name" size="small" placeholder="lint" />
          </div>
          <div style="flex:1; min-width:220px">
            <label>{{ t('命令 argv（JSON）') }}</label>
            <NInput v-model:value="s.command" size="small" placeholder="[&quot;npm&quot;, &quot;run&quot;, &quot;lint&quot;]" />
          </div>
          <div style="width:96px">
            <label>{{ t('超时（秒）') }}</label>
            <NInputNumber v-model:value="s.timeout" size="small" :min="1" :max="3600" />
          </div>
          <label class="checkline" style="margin-bottom:4px">
            <NCheckbox v-model:checked="s.required" size="small" />
            {{ t('必需') }}
          </label>
          <NButton size="small" quaternary type="error" @click="removeCiStep(i)">{{ t('删除') }}</NButton>
        </div>
        <NButton size="small" dashed @click="addCiStep">{{ t('+ 添加步骤') }}</NButton>
      </div>
      <hr style="margin:12px 0; border:none; border-top:1px solid var(--line)" />
      <label class="checkline">
        <NCheckbox v-model:checked="pDraft.quality_enabled" />
        {{ t('启用确定性质量门（幻觉依赖 / 未处理异步 / 退化产物）') }}
      </label>
      <div class="hint" style="margin-top:6px">
        {{ t('在 LLM 审查前执行内建规则；重要问题（blocker/major）阻断并转返工，次要提示只落档。只检查本次新增的导入与异步调用；首版支持 Python 与 JS/TS。') }}
      </div>
      <div v-if="pDraft.quality_enabled || pDraft.quality_exclude.trim()" style="margin-top:8px">
        <div class="frow">
          <div class="f1">
            <label>{{ t('阻断级别') }}</label>
            <NSelect v-model:value="pDraft.quality_fail_on" size="small" :options="[
              { label: t('重要问题（blocker/major）'), value: 'major' },
              { label: t('仅 blocker'), value: 'blocker' },
            ]" />
          </div>
          <div class="f1">
            <label>{{ t('跳过路径 glob（每行一个）') }}</label>
            <NInput v-model:value="pDraft.quality_exclude" type="textarea" :rows="2"
                    placeholder="**/migrations/**" />
          </div>
        </div>
        <div class="frow" style="margin-top:8px">
          <div class="f1">
            <label>{{ t('依赖 CVE 审计') }}</label>
            <NSelect v-model:value="pDraft.quality_cve_mode" size="small" :options="[
              { label: t('关闭 CVE 审计'), value: 'off' },
              { label: t('自动（联网，失败不阻断）'), value: 'auto' },
              { label: t('仅联网 OSV'), value: 'online' },
              { label: t('仅离线快照'), value: 'offline' },
            ]" />
          </div>
          <div class="f1" v-if="pDraft.quality_cve_mode === 'offline'">
            <label>{{ t('离线 CVE 快照（项目内相对路径）') }}</label>
            <NInput v-model:value="pDraft.quality_cve_snapshot" size="small"
                    placeholder="security/cve-snapshot.json" />
          </div>
        </div>
      </div>
    </div>
    <div class="frow" style="margin-top:12px">
      <div class="f1">
        <label>{{ t('代码图谱（项目级覆盖）') }}</label>
        <NSelect v-model:value="pDraft.code_graph_mode" size="small" :options="[
          { label: t('跟随全局'), value: 'inherit' },
          { label: t('启用'), value: 'on' },
          { label: t('关闭'), value: 'off' },
        ]" />
      </div>
      <div class="f1" v-if="pDraft.code_graph_mode !== 'inherit'">
        <label>{{ t('索引文件上限（留空 = 跟随全局）') }}</label>
        <NInputNumber v-model:value="pDraft.code_graph_max_files" :min="100" :max="20000"
                      size="small" style="width:100%" />
      </div>
    </div>
    <div class="frow" style="margin-top:8px">
      <div class="f1">
        <label>{{ t('动态重规划（项目级覆盖）') }}</label>
        <NSelect v-model:value="pDraft.replan_mode" size="small" :options="[
          { label: t('跟随全局'), value: 'inherit' },
          { label: t('启用'), value: 'on' },
          { label: t('关闭'), value: 'off' },
        ]" />
      </div>
      <div class="f1" v-if="pDraft.replan_mode !== 'inherit'">
        <label>{{ t('每计划最大重规划次数（留空 = 跟随全局）') }}</label>
        <NInputNumber v-model:value="pDraft.replan_max_replans" :min="1" :max="10"
                      size="small" style="width:100%" />
      </div>
    </div>
    <label class="checkline" style="margin-top:12px">
      <NSwitch v-model:value="pDraft.use_cam" />
      {{ t('覆盖 Git 代码提交与合并策略') }}（{{ t('关闭 = 跟随全局设置') }}{{ store.state?.git_cfg?.commit_and_merge ? t('开启') : t('关闭') }}）
    </label>
    <template v-if="pDraft.use_cam">
      <label class="checkline" style="margin-top:6px">
        <NSwitch size="small" v-model:value="pDraft.cam_enabled" />
        {{ t('任务完成后自动提交并合并代码（开启 = worktree 分支提交合并；关闭 = 直接保留在工作区）') }}
      </label>
      <div class="frow" style="margin-top:8px">
        <div class="f1"><label>{{ t('提交作者名（留空 = 跟随全局）') }}</label>
          <NInput v-model:value="pDraft.git_author_name" :placeholder="store.state?.git_cfg?.author_name || 'Orcsy Agent'" /></div>
        <div class="f1"><label>{{ t('提交作者邮箱（留空 = 跟随全局）') }}</label>
          <NInput v-model:value="pDraft.git_author_email" :placeholder="store.state?.git_cfg?.author_email || 'orcsy@example.com'" /></div>
      </div>
    </template>
    </ProjectFormSection>
    <ProjectFormSection :title="t('多模型 Agent 项目小组模式 (Team)')" icon="group"
                        :summary="pDraft.team.enabled ? t('小组协同模式已启用') : t('传统单兵模式')">
      <label class="checkline">
        <NSwitch v-model:value="pDraft.team.enabled" />
        {{ t('多模型 Agent 项目小组模式 (Team)') }}
      </label>
        <div v-if="!pDraft.team.enabled" class="hint" style="margin-top:8px">
          {{ t('小组模式当前关闭；开启上方开关后可配置并发策略、QA 回归轮数与成员名册。收起不影响已保存的配置。') }}
        </div>
        <template v-if="pDraft.team.enabled">
        <div style="margin-top:8px; font-size:12px; color:var(--dim); line-height:1.6">
          <i class="ms sm">security</i> <b>{{ t('工作区沙盒已强制启用') }}</b>：{{ t('所有写代码角色按任务在独立 Worktree 沙盒中编码，通过审查后安全合入主分支工作区（未提交状态）') }}，<b>{{ t('默认不自动 commit 与 push') }}</b>，{{ t('最后提交完全由人工把关！') }}
        </div>

        <div v-if="editingProject && !editingProject.is_git_repo" style="margin-top:6px; display:flex; align-items:center; gap:8px;">
          <NTag size="small" type="warning">{{ t('非 Git 目录') }}</NTag>
          <span style="font-size:12px; color:var(--text)">{{ t('Worktree 沙盒隔离需在 Git 仓库运行：') }}</span>
          <NButton size="tiny" type="primary" secondary :loading="gitIniting" @click="onGitInitProject">{{ t('一键初始化 Git 仓库') }}</NButton>
        </div>

        <div class="duo" style="margin-top:8px">
          <div class="f1"><label>{{ t('并发策略') }}</label>
            <NSelect v-model:value="pDraft.team.execution_mode" :options="[
              { label: t('按任务独立 Worktree 安全并发 (推荐)'), value: 'parallel_worktree' },
              { label: t('项目内单任务串行互斥'), value: 'sequential' },
            ]" />
          </div>
          <div class="f1"><label>{{ t('无 PM 时未指派任务兜底角色') }}</label>
            <NSelect v-model:value="pDraft.team.fallback_role" :options="pDraft.team.members.map(m => ({ label: `${m.name || m.id} (${m.role || m.id})`, value: m.id }))" clearable :placeholder="t('留空则需手动指派')" />
          </div>
        </div>

        <div class="duo" style="margin-top:6px">
          <div class="f1"><label>{{ t('QA 最大回归轮数（防死循环熔断）') }}</label>
            <NInputNumber v-model:value="pDraft.team.max_qa_rounds" :min="-1" :max="100" />
            <div class="hint">{{ t('保存后立即生效；-1 = 不设上限；调高会自动重新入队因轮次超限受阻的任务。') }}</div>
          </div>
          <div class="f1" style="display:flex; flex-direction:column; justify-content:center;">
            <label class="checkline" style="margin-top:14px">
              <NSwitch size="small" v-model:value="pDraft.team.chain_within_cycle" />
              <span style="font-size:12px">{{ t('同周期链式推进（前置完成立即接棒下一阶段）') }}</span>
            </label>
          </div>
        </div>

        <!-- 小组成员列表 -->
        <div style="margin-top:10px;">
          <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px; gap:8px; flex-wrap:wrap;">
            <span style="font-weight:600; font-size:12px; color:var(--text)">{{ t('小组成员名册与专属模型配置：') }}</span>
            <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
              <NDropdown trigger="click" :options="globalProfileAddOptions"
                         :disabled="!globalProfileAddOptions.length"
                         @select="addTeamMemberFromProfile">
                <NButton size="tiny" quaternary type="primary" :disabled="!globalProfileAddOptions.length">{{ t('+ 从全局预设添加') }}</NButton>
              </NDropdown>
              <NButton size="tiny" quaternary type="primary" @click="addTeamMember">{{ t('+ 添加成员') }}</NButton>
            </div>
          </div>
          <div class="hint" style="margin-bottom:6px">{{ t('全局预设池新增角色后，可用「从全局预设添加」手动加入本项目小组成员。') }}</div>

          <div style="display:flex; flex-direction:column; gap:8px;">
            <div v-for="(m, mIdx) in pDraft.team.members" :key="m.id" style="border:1px solid var(--line); border-radius:6px; padding:8px 10px; background:var(--card);">
              <div class="tm-head" style="display:flex; justify-content:space-between; align-items:center; cursor:pointer;"
                   @click="m.enabled && (expandedTeamMemberId = expandedTeamMemberId === m.id ? null : m.id)">
                <div style="display:flex; align-items:center; gap:6px;">
                  <span @click.stop><NSwitch size="small" v-model:value="m.enabled" /></span>
                  <span style="font-weight:600; font-size:12px; display:inline-flex; align-items:center;"><i class="ms sm">{{ getMemberRoleIcon(m.role || m.id) }}</i> {{ m.name || m.id }}</span>
                  <NTag size="tiny" round type="info">{{ (m.role || m.id).toUpperCase() }}</NTag>
                  <NTag size="tiny" round :bordered="false" style="font-family:Consolas, monospace; font-size:10.5px; background:rgba(128,128,160,0.12); color:var(--dim);">id: {{ m.id }}</NTag>
                </div>
                <div style="display:flex; align-items:center; gap:6px;" @click.stop>
                  <NButton size="tiny" quaternary type="error" @click="removeTeamMember(mIdx)">{{ t('删除') }}</NButton>
                  <span v-if="m.enabled" style="font-size:11px; color:var(--dim); display:inline-flex; align-items:center; gap:2px;">
                    <i class="ms sm">{{ expandedTeamMemberId === m.id ? 'expand_less' : 'edit' }}</i>
                    {{ expandedTeamMemberId === m.id ? t('收起') : t('编辑') }}
                  </span>
                </div>
              </div>

              <template v-if="m.enabled && expandedTeamMemberId === m.id">
              <div v-if="m.enabled" class="tm-grid" style="margin-top:8px; display:grid; grid-template-columns: 1fr 1fr; gap:8px;">
                <div>
                  <label style="font-size:11px">{{ t('引用全局预设') }}</label>
                  <NSelect size="small" v-model:value="m.profile" :options="globalProfileOptions" clearable :placeholder="t('自定义配置')"
                           @update:value="(v: string | null) => onMemberProfileChange(m, v)" />
                </div>
                <div>
                  <label style="font-size:11px">{{ t('角色类型') }}</label>
                  <NSelect size="small" v-model:value="m.role" :options="roleSelectOptions" />
                </div>
                <div>
                  <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:2px;">
                    <label style="font-size:11px; margin:0">{{ t('专属模型覆盖 (留空继承预设/全局)') }}</label>
                    <NButton size="tiny" quaternary type="primary" :loading="memberFetchingId === m.id" @click="fetchMemberModels(m)" style="font-size:10px; padding:0 2px">{{ t('获取模型列表') }}</NButton>
                  </div>
                  <NSelect size="small" v-model:value="m.ll_model"
                           :options="availableTeamModelOptions"
                           filterable tag clearable
                           :placeholder="getMemberModelPlaceholder(m)"
                           @update:value="(v: string | null) => { m.ll_model = v || '' }" />
                </div>
                <div>
                  <label style="font-size:11px">{{ t('接口 base_url（留空继承预设/项目/全局）') }}</label>
                  <NInput size="small" v-model:value="m.ll_base" placeholder="https://..." />
                </div>
                <div>
                  <label style="font-size:11px">{{ t('API Key 覆盖') }}</label>
                  <NInput size="small" v-model:value="m.ll_key" type="password"
                          :show-password-on="m.ll_key ? 'click' : undefined"
                          :placeholder="m.ll_key_masked ? tFmt('已配置({p0})', { p0: m.ll_key_masked }) : t('留空继承')"
                          @update:value="teamMemberKeyTouched[m.id] = true" />
                </div>
              </div>
              <div v-if="m.enabled" style="margin-top:6px; display:grid; grid-template-columns:1fr 1fr; gap:8px;">
                <div>
                  <label style="font-size:11px">{{ t('成员级编码执行器（留空继承项目）') }}</label>
                  <NSelect size="small" v-model:value="m.runner" :options="memberRunnerOptions(m)" />
                </div>
                <div v-if="m.runner === 'external'">
                  <label style="font-size:11px">{{ t('外部 Harness（config.yaml → harnesses）') }}</label>
                  <NSelect size="small" v-model:value="m.harness" :options="harnessOptions" clearable
                           :placeholder="harnessOptions.length ? '' : t('尚未注册任何 Harness')" />
                </div>
              </div>
              <div v-if="m.enabled && (m.runner === 'external' || (m.runner === '' && pDraft.runner === 'external')) && memberExternalBlockReason(m)"
                   class="hint" :style="{ marginTop: '4px', color: m.runner === 'external' ? '#d03050' : 'var(--dim)' }">
                {{ tFmt('外部 Harness 不可用：{p0}；该成员将使用 builtin', { p0: memberExternalBlockReason(m) }) }}
              </div>
              <div style="margin-top:6px">
                <label style="font-size:11px">{{ t('工具调用协议（留空 = 跟随全局）') }}</label>
                <NSelect size="small" v-model:value="m.ll_protocol" :options="[
                  { label: t('跟随全局'), value: '' },
                  { label: 'native — 原生 function calling', value: 'native' },
                  { label: 'text — 文本协议兜底（解析器互斥的中转用）', value: 'text' },
                ]" />
              </div>
              <div v-if="memberTierCap(m).supported" style="margin-top:6px">
                <label style="font-size:11px">{{ t('模型推理档位（留空 = 继承预设/项目/全局）') }}</label>
                <NSelect size="small" v-model:value="m.ll_reasoning_effort" :options="tierSelectOptions(memberTierCap(m), t('继承上级（留空）'))"
                         :disabled="memberTierCap(m).needsThinking && !mainThinkingEnabled" />
                <div class="hint">{{ tierHintText(memberTierCap(m)) }}</div>
              </div>

              <div v-if="m.enabled" style="margin-top:6px;">
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:2px;">
                  <label style="font-size:11px; margin:0; color:var(--dim)">{{ t('角色专属提示词覆盖 (选填)') }}</label>
                  <NButton size="tiny" quaternary type="primary" @click="loadMemberTemplate(m)" style="font-size:10px; padding:0 2px"><i class="ms sm">description</i> {{ t('载入内置模版') }}</NButton>
                </div>
                <NInput size="small" v-model:value="m.extra_prompt" type="textarea" :rows="2" :autosize="{ minRows: 2, maxRows: 6 }"
                        :placeholder="t('留空继承全局预设提示词；亦可载入内置模版或填入本项目特定规范')" />
              </div>

              <div v-if="m.enabled && (m.role === 'qa' || m.id === 'qa')" style="margin-top:6px;">
                <label class="checkline" style="margin:0">
                  <NSwitch size="small" v-model:value="m.allow_test_scripts" />
                  <span style="font-size:11.5px">{{ t('允许 QA 编写自动化测试脚本并纳入提交') }}</span>
                </label>
              </div>
              </template>
            </div>
          </div>
        </div>
        </template>
    </ProjectFormSection>
    <ProjectFormSection :title="t('专属模型')" icon="smart_toy"
                        :summary="pDraft.use_llm ? (pDraft.ll_model || t('项目覆盖')) : t('跟随全局')">
    <label class="checkline">
      <NSwitch v-model:value="pDraft.use_llm" />
      {{ t('绑定专属模型（仅该模型处理本项目任务；关闭=跟随全局大模型配置）') }}
    </label>
    <template v-if="pDraft.use_llm">
      <div class="duo" style="margin-top:6px">
        <div class="f1"><label>{{ t('协议 provider') }}</label>
          <NSelect v-model:value="pDraft.ll_provider" :options="llProviderOptions" /></div>
        <div class="f2"><label>{{ t('模型 model') }}</label>
          <NSelect v-model:value="pDraft.ll_model" :options="pModelOptions" filterable tag clearable
                   :placeholder="t('留空继承全局（当前 ') + (store.state?.llm.model || '-') + t('）')"
                   @update:value="(v: string | null) => { pDraft.ll_model = v || '' }" /></div>
      </div>
      <div class="duo">
        <div class="f1"><label>{{ t('接口 base_url') }}</label>
          <NInput v-model:value="pDraft.ll_base" :placeholder="(pDraft.ll_provider === 'anthropic' ? t('填官方根地址即可（自动补 /v1)；') : '') + t('留空继承全局（当前 ') + (store.state?.llm.base_url || '-') + t('）')" /></div>
                <div class="f1"><label>{{ t('工具调用协议（留空继承全局）') }}</label>
                  <NSelect v-model:value="pDraft.ll_protocol" :options="[
                    { label: t('跟随全局'), value: '' },
                    { label: 'native — 原生 function calling', value: 'native' },
                    { label: 'text — 文本协议兜底', value: 'text' },
                  ]" /></div>

        <div class="f1"><label>{{ t('密钥 api_key') }}</label>
          <NInput v-model:value="pDraft.ll_key" type="password"
                  :show-password-on="pDraft.ll_key ? 'click' : undefined"
                  :placeholder="llKeyPlaceholder" @update:value="llKeyTouched = true" /></div>
      </div>
      <div class="duo" v-if="projectTierCap.supported">
        <div class="f1">
          <label>{{ t('模型推理档位（留空继承全局）') }}</label>
          <NSelect v-model:value="pDraft.ll_reasoning_effort" :options="tierSelectOptions(projectTierCap, t('继承上级（留空）'))"
                   :disabled="projectTierCap.needsThinking && !mainThinkingEnabled" />
          <div class="hint">{{ tierHintText(projectTierCap) }}</div>
        </div>
      </div>
      <div class="hint" v-if="pDraft.ll_provider === 'anthropic'">
        {{ t('Anthropic 协议：程序自动补 /v1（已含 /v1 则不重复）；多数兼容服务不提供 /models 列表端点，拉取 404 时直接手填模型名即可。') }}
      </div>
      <div class="btnrow" style="margin-top:6px">
        <NButton size="small" :loading="pFetching" @click="fetchProjectModels">{{ t('获取模型列表') }}</NButton>
        <NButton size="small" :loading="pTesting" @click="testProjectModel">{{ t('测试连接') }}</NButton>
        <span class="hint">{{ t('未填写的字段自动继承全局「大模型接入」配置') }}</span>
      </div>
    </template>
    </ProjectFormSection>
    <ProjectFormSection :title="t('审查 Agent')" icon="fact_check"
                        :summary="pDraft.use_review ? (pDraft.review_ll_model || t('项目覆盖')) : t('跟随全局')">
    <label class="checkline">
      <NSwitch v-model:value="pDraft.use_review" />
      {{ t('审查 Agent（任务合并前由独立模型审查，通过才归档；关闭=跟随全局开关）') }}
    </label>
    <template v-if="pDraft.use_review">
      <div class="duo" style="margin-top:6px">
        <div class="f1"><label>{{ t('协议 provider') }}</label>
          <NSelect v-model:value="pDraft.review_ll_provider" :options="llProviderOptions" /></div>
        <div class="f2"><label>{{ t('审查模型 model') }}</label>
          <NSelect v-model:value="pDraft.review_ll_model" :options="rModelOptions" filterable tag clearable
                   :placeholder="t('留空继承全局（当前 ') + (store.state?.review_cfg?.model || t('未配置')) + t('）')"
                   @update:value="(v: string | null) => { pDraft.review_ll_model = v || '' }" /></div>
      </div>
      <div class="duo">
        <div class="f1"><label>{{ t('接口 base_url') }}</label>
          <NInput v-model:value="pDraft.review_ll_base" :placeholder="t('留空继承全局审查模型配置')" /></div>
                <div class="f1"><label>{{ t('工具调用协议（留空继承全局）') }}</label>
                  <NSelect v-model:value="pDraft.review_ll_protocol" :options="[
                    { label: t('跟随全局'), value: '' },
                    { label: 'native — 原生 function calling', value: 'native' },
                    { label: 'text — 文本协议兜底', value: 'text' },
                  ]" /></div>

        <div class="f1"><label>{{ t('密钥 api_key') }}</label>
          <NInput v-model:value="pDraft.review_ll_key" type="password"
                  :show-password-on="pDraft.review_ll_key ? 'click' : undefined"
                  :placeholder="reviewKeyPlaceholder" @update:value="reviewKeyTouched = true" /></div>
      </div>
      <div class="duo" v-if="reviewTierCap.supported">
        <div class="f1">
          <label>{{ t('模型推理档位（留空继承全局）') }}</label>
          <NSelect v-model:value="pDraft.review_ll_reasoning_effort" :options="tierSelectOptions(reviewTierCap, t('继承上级（留空）'))"
                   :disabled="reviewTierCap.needsThinking && !reviewThinkingEnabled" />
          <div class="hint">{{ tierHintText(reviewTierCap) }}</div>
        </div>
      </div>
      <div class="duo">
        <div class="f1"><label>{{ t('返工审查轮数上限（-1 表示不上限）') }}</label>
          <NInputNumber v-model:value="pDraft.review_rounds" :min="-1" :max="10"
                        :placeholder="t('留空跟随全局（输入 -1 不设上限）')" clearable /></div>
        <div class="f1 btnrow" style="align-items:flex-end">
          <NButton size="small" :loading="rFetching" @click="fetchReviewModels" style="margin-bottom:2px">{{ t('获取模型列表') }}</NButton>
        </div>
      </div>
      <div class="hint" v-if="reviewModelConflict" style="color:#d03050"><i class="ms sm">warning</i> {{ reviewModelConflict }}</div>
      <div class="hint" v-else>{{ t('审查模型必须与任务模型不同；返工轮数留空 = 跟随全局') }}（{{ t('当前') }} {{ store.state?.review_cfg?.max_review_rounds === -1 ? t('不上限') : (store.state?.review_cfg?.max_review_rounds ?? 2) + t(' 次') }}）。{{ t('输入 -1 表示不设上限持续返工。') }}</div>
    </template>
    </ProjectFormSection>
    <ProjectFormSection :title="t('工具与权限')" icon="security"
                        :summary="pDraft.use_tools || pDraft.perm_mode || pDraft.debug_hosts_text.trim() ? t('项目覆盖') : t('跟随全局')">
    <label>{{ t('访问权限（人工审批模式）') }}</label>
    <NSelect v-model:value="pDraft.perm_mode" :options="permOptions" />
    <div class="hint">{{ t('询问 = 任务挂起等待看板顶栏「待审批」批准/拒绝；超时自动拒绝，任务不会永久挂起。') }}</div>
    <label class="checkline" style="margin-top:12px">
      <NSwitch v-model:value="pDraft.use_tools" />
      {{ t('覆盖 Agent 工具开关（关闭=跟随全局「Agent 工具能力」配置）') }}
    </label>
    <template v-if="pDraft.use_tools">
      <div style="margin:8px 0;padding:8px 10px;background:rgba(0,128,255,0.06);border-radius:6px;border:1px solid rgba(0,128,255,0.2)">
        <div style="font-weight:600;font-size:12px;margin-bottom:6px">{{ t('本地调试工具组快捷开关：') }}</div>
        <div style="display:flex;flex-wrap:wrap;gap:12px">
          <label class="checkline" style="display:inline-flex;align-items:center;gap:6px">
            <NSwitch size="small" v-model:value="pBrowserGroupEnabled" />
            <span style="font-size:12px">{{ t('浏览器调试 (browser)') }}</span>
          </label>
          <label class="checkline" style="display:inline-flex;align-items:center;gap:6px">
            <NSwitch size="small" v-model:value="pDevServerGroupEnabled" />
            <span style="font-size:12px">{{ t('开发服务 (dev_server)') }}</span>
          </label>
          <label class="checkline" style="display:inline-flex;align-items:center;gap:6px">
            <NSwitch size="small" v-model:value="pDraft.tools['http_request']" />
            <span style="font-size:12px">{{ t('本地 API (http_request)') }}</span>
          </label>
        </div>
      </div>
      <div class="ptools-grouped" style="margin-top:6px; border:1px solid var(--line); border-radius:8px; padding:6px 10px;">
        <div v-for="cat in projectToolCategories" :key="cat.key" class="pcat-group">
          <div class="pcat-head">
            <div style="display:flex;align-items:center;gap:6px">
              <span><i class="ms sm">{{ miIcon(cat.icon) || cat.icon }}</i></span>
              <span style="font-weight:600;font-size:12px;color:var(--text)">{{ cat.label }}</span>
            </div>
            <div style="display:flex;align-items:center;gap:6px">
              <NTag size="tiny" round :type="pGetGroupToolsCount(cat.tools).enabled === pGetGroupToolsCount(cat.tools).total ? 'success' : 'warning'">
                {{ pGetGroupToolsCount(cat.tools).enabled }}/{{ pGetGroupToolsCount(cat.tools).total }}
              </NTag>
              <NButton size="tiny" quaternary @click="pToggleToolsGroup(cat.tools, true)">{{ t('全选') }}</NButton>
              <NButton size="tiny" quaternary @click="pToggleToolsGroup(cat.tools, false)">{{ t('全关') }}</NButton>
            </div>
          </div>
          <div class="pcat-items">
            <label v-for="name in cat.tools" :key="name" class="checkline ptool-line">
              <NSwitch v-if="name === 'finish'" size="small" :value="true" disabled />
              <NSwitch v-else size="small" v-model:value="pDraft.tools[name]" />
              <span class="ptool-name">{{ name }}</span>
              <NTag size="tiny" :bordered="false" :type="pGetToolRiskTag(name).type" style="font-size:10px;padding:0 3px">
                {{ pGetToolRiskTag(name).label }}
              </NTag>
              <span class="hint ptool-desc">{{ pGetToolDesc(name) }}</span>
            </label>
          </div>
        </div>
      </div>
      <div class="hint" style="margin-top:4px">{{ t('finish 为协议工具始终可用；其余开关保存后立即生效（下一轮任务按此执行）。') }}</div>
    </template>
    <div style="margin-top:10px">
      <label style="font-size:12px;font-weight:bold"><i class="ms sm">language</i> {{ t('额外允许的调试主机（局域网测试机 / 内部域名）') }}</label>
      <NInput v-model:value="pDraft.debug_hosts_text" type="textarea" :rows="2"
              :placeholder="t('每行一个主机名或IP（如 192.168.1.50 或 dev.local，只追加，全局回环地址默认放行）')" />
      <div class="hint">{{ t('该项目测试时允许额外访问的主机白名单；链路本地与云元数据等硬禁区强制拦截。') }}</div>
    </div>
    </ProjectFormSection>
    <ProjectFormSection :title="t('远程仓库 Issues')" icon="cloud_sync"
                        :summary="pDraft.use_repo ? (repoPlatform || t('已绑定')) : t('未绑定')">
    <label class="checkline">
      <NSwitch v-model:value="pDraft.use_repo" />
      {{ t('绑定远程仓库 Issues（把 open Issue 拉取为任务；单向导入，状态不回写）') }}
    </label>
    <template v-if="pDraft.use_repo">
      <div class="duo" style="margin-top:6px">
        <div class="f2"><label>{{ t('仓库 URL') }}{{ repoPlatform ? ' · ' + repoPlatform : '' }}</label>
          <NInput v-model:value="pDraft.repo_url" placeholder="https://github.com/owner/repo" /></div>
        <div class="f1"><label>{{ t('平台（自托管必选）') }}</label>
          <NSelect v-model:value="pDraft.repo_provider" :options="repoProviderOptions" /></div>
      </div>
      <div class="duo">
        <div class="f1"><label>{{ t('访问 token（与账号密码二选一）') }}</label>
          <NInput v-model:value="pDraft.repo_token" type="password" show-password-on="click"
                  :placeholder="repoTokenPlaceholder" @update:value="repoTokenTouched = true" /></div>
        <div class="f1"><label>{{ t('账号 + 密码（可选，GitLab / Gitee / Gitea 支持）') }}</label>
          <div class="duo">
            <NInput v-model:value="pDraft.repo_user" placeholder="username" />
            <NInput v-model:value="pDraft.repo_pass" type="password" show-password-on="click"
                    :placeholder="repoPassPlaceholder" @update:value="repoPassTouched = true" />
          </div></div>
      </div>
      <div class="hint" style="margin-top:6px">
        {{ t('认证二选一：token 优先；GitHub 只支持 token。自托管 Gitea / GitLab 请在「平台」里显式选择。绑定后在项目卡片点「拉取 Issues」导入任务，优先级默认 P2（带 P0~P4 标签按标签）。') }}
      </div>
      <div class="duo" style="margin-top:6px">
        <div class="f1"><label>{{ t('自动拉取间隔（分钟，0 = 仅手动）') }}</label>
          <NInputNumber v-model:value="pDraft.repo_auto_pull" :min="0" :step="5"
                        :disabled="!pDraft.repo_url.trim()"
                        :placeholder="t('0 表示只在点「拉取 Issues」时拉取')" /></div>
        <div class="f2"><label>{{ t('上次自动拉取') }}</label>
          <div class="hint" style="padding-top:6px">
            {{ repoAutoPullHint }}</div></div>
      </div>
      <div class="hint">
        {{ t('填写间隔后后台线程每 N 分钟自动把 open Issue 拉取为任务（去重规则与手动拉取相同）。') }}
      </div>
    </template>
    </ProjectFormSection>
    <ProjectFormSection :title="t('任务来源（第三方面板）')" icon="sync_alt"
                        :summary="pDraft.task_sources.length ? tFmt('{p0} 个来源', { p0: pDraft.task_sources.length }) : t('未配置')">
      <div class="hint">
        {{ t('从 Azure DevOps / 禅道等第三方面板单向拉取未完成工作项为任务（不回写外部面板）。凭据保存时写入系统凭据库，配置文件只存引用。') }}
      </div>
      <div v-if="!ui.projectDlg?.original" class="hint" style="margin-top:6px">
        {{ t('新建项目请先保存，再在「设置」里配置任务来源。') }}
      </div>
      <template v-else>
        <div v-for="(s, i) in pDraft.task_sources" :key="i" class="tsrc-card">
          <div class="tsrc-head">
            <span class="tsrc-title">#{{ i + 1 }} {{ s.label || s.id || t('新来源') }}</span>
            <label class="checkline" style="margin:0">
              <NSwitch v-model:value="s.enabled" size="small" />
              <span>{{ t('启用（自动拉取与手动同步）') }}</span>
            </label>
            <NButton size="tiny" quaternary type="error" @click="pDraft.task_sources.splice(i, 1)">
              <i class="ms sm">delete</i>
            </NButton>
          </div>
          <div class="duo">
            <div class="f1"><label>{{ t('来源 ID（进任务文件名，保存后不可改）') }}</label>
              <NInput v-model:value="s.id" size="small" :disabled="s.saved" /></div>
            <div class="f1"><label>{{ t('类型') }}</label>
              <NSelect v-model:value="s.type" size="small" :options="taskSourceTypeOptions" /></div>
            <div class="f1"><label>{{ t('显示名') }}</label>
              <NInput v-model:value="s.label" size="small" :placeholder="t('如：研发看板')" /></div>
          </div>
          <div class="duo" style="margin-top:6px">
            <div class="f2"><label>{{ t('面板地址（base_url）') }}</label>
              <NInput v-model:value="s.base_url" size="small" :placeholder="taskSourceBasePlaceholder(s)" /></div>
            <div class="f1"><label>{{ taskSourceCredentialLabel(s) }}</label>
              <NInput v-model:value="s.credential" size="small" type="password" show-password-on="click"
                      :placeholder="taskSourceCredentialPlaceholder(s)" /></div>
          </div>
          <div class="tsrc-testrow">
            <NButton size="small" :loading="s.testing" @click="testTaskSource(s)">{{ t('测试连接') }}</NButton>
            <span v-if="s.test_result" class="tsrc-result" :class="s.test_ok ? 'ok' : 'bad'">{{ s.test_result }}</span>
          </div>
          <div class="duo" style="margin-top:6px; align-items:flex-end">
            <div v-if="s.type === 'zentao'" class="f1"><label>{{ t('禅道对象') }}</label>
              <NSelect v-model:value="s.scope_object" size="small" :options="taskSourceObjectOptions"
                       @update:value="onTaskSourceObjectChange(s)" /></div>
            <div class="f2"><label>{{ taskSourceScopeLabel(s) }}</label>
              <div class="tsrc-scope-row">
                <NSelect v-model:value="s.scope_project" size="small" filterable clearable
                         :options="taskSourceScopeOptions(s)"
                         :placeholder="taskSourceScopePlaceholder(s)" style="flex:1" />
                <NButton size="small" :loading="s.loading_scopes" @click="loadTaskSourceScopes(s)">{{ taskSourceScopeButton(s) }}</NButton>
              </div>
            </div>
          </div>
          <div v-if="s.scope_error" class="tsrc-result bad">{{ s.scope_error }}</div>
          <div class="duo" style="margin-top:6px">
            <div class="f1"><label>{{ t('状态白名单（逗号分隔，留空排除已关闭）') }}</label>
              <NInput v-model:value="s.statuses_text" size="small" :placeholder="s.type === 'zentao' ? 'wait, doing' : 'Active, New'" /></div>
            <div v-if="s.type !== 'zentao'" class="f1"><label>{{ t('类型白名单（逗号分隔，留空不限）') }}</label>
              <NInput v-model:value="s.types_text" size="small" placeholder="Bug, Task" /></div>
            <div v-else class="f1"><label>{{ t('负责人（可选，@Me 表示当前用户）') }}</label>
              <NInput v-model:value="s.assigned_to" size="small" placeholder="admin" /></div>
          </div>
          <div v-if="s.type !== 'zentao'" class="duo" style="margin-top:6px">
            <div class="f1"><label>{{ t('区域路径 Area Path（可选）') }}</label>
              <NInput v-model:value="s.area_path" size="small" /></div>
            <div class="f1"><label>{{ t('迭代路径 Iteration Path（可选）') }}</label>
              <NInput v-model:value="s.iteration_path" size="small" /></div>
            <div class="f1"><label>{{ t('负责人（可选，@Me 表示当前用户）') }}</label>
              <NInput v-model:value="s.assigned_to" size="small" placeholder="@Me" /></div>
          </div>
          <div class="duo" style="margin-top:6px">
            <div class="f1"><label>{{ t('自动拉取间隔（分钟，0 = 仅手动）') }}</label>
              <NInputNumber v-model:value="s.interval_min" size="small" :min="0" :step="5" /></div>
            <div class="f1"><label>{{ t('单次拉取上限（1~200）') }}</label>
              <NInputNumber v-model:value="s.limit" size="small" :min="1" :max="200" /></div>
            <div v-if="s.type !== 'zentao'" class="f1"><label>{{ t('API 版本（可选，留空自动）') }}</label>
              <NInput v-model:value="s.api_version" size="small" placeholder="7.1" /></div>
          </div>
          <label class="checkline" style="margin-top:6px">
            <NSwitch v-model:value="s.require_human_approval" size="small" />
            <span>{{ t('导入的任务执行前需人工审批') }}</span>
          </label>
        </div>
        <div v-if="!pDraft.task_sources.length" class="hint" style="margin-top:6px">{{ t('尚未配置任务来源') }}</div>
        <NButton size="small" secondary style="margin-top:8px" @click="addTaskSource">
          <i class="ms sm">add</i> {{ t('添加任务来源') }}
        </NButton>
      </template>
    </ProjectFormSection>
    <ProjectFormSection :title="t('外部知识引用')" icon="menu_book"
                        :summary="pDraft.knowledge_refs.length ? tFmt('{p0} 条引用', { p0: pDraft.knowledge_refs.length }) : t('未配置')">
      <div class="hint">
        {{ t('轻量引用注入：系统提示词只注入条目索引（ID/标题/描述/位置），Agent 需要时调用 read_knowledge 按需读取全文。支持项目内相对路径（文件/目录）与公网 http(s) URL（按需经出网白名单与 SSRF 校验抓取）。') }}
      </div>
      <div v-for="(r, i) in pDraft.knowledge_refs" :key="i" class="tsrc-card">
        <div class="tsrc-head">
          <span class="tsrc-title">#{{ i + 1 }} {{ r.title || r.id || t('新引用') }}</span>
          <label class="checkline" style="margin:0">
            <NSwitch v-model:value="r.enabled" size="small" />
            <span>{{ t('启用') }}</span>
          </label>
          <NButton size="tiny" quaternary type="error" @click="pDraft.knowledge_refs.splice(i, 1)">
            <i class="ms sm">delete</i>
          </NButton>
        </div>
        <div class="duo">
          <div class="f1"><label>{{ t('ID（工具按此读取）') }}</label>
            <NInput v-model:value="r.id" size="small" /></div>
          <div class="f1"><label>{{ t('标题') }}</label>
            <NInput v-model:value="r.title" size="small" :placeholder="t('如：接口规范')" /></div>
          <div class="f1"><label>{{ t('类型') }}</label>
            <NSelect v-model:value="r.kind" size="small" :options="knowledgeKindOptions" /></div>
        </div>
        <div class="duo" style="margin-top:6px">
          <div v-if="r.kind === 'url'" class="f2"><label>{{ t('URL（仅公网 http/https）') }}</label>
            <NInput v-model:value="r.url" size="small" placeholder="https://example.com/docs" /></div>
          <div v-else class="f2"><label>{{ r.kind === 'dir' ? t('目录路径（相对项目根）') : t('文件路径（相对项目根）') }}</label>
            <NInput v-model:value="r.path" size="small" placeholder="docs/api.md" /></div>
        </div>
        <div class="duo" style="margin-top:6px">
          <div class="f2"><label>{{ t('描述（注入索引的简短说明）') }}</label>
            <NInput v-model:value="r.description" size="small" :placeholder="t('如：REST 接口、认证与错误码说明')" /></div>
        </div>
      </div>
      <div v-if="!pDraft.knowledge_refs.length" class="hint" style="margin-top:6px">{{ t('尚未配置外部知识引用') }}</div>
      <NButton size="small" secondary style="margin-top:8px" @click="addKnowledgeRef">
        <i class="ms sm">add</i> {{ t('添加知识引用') }}
      </NButton>
    </ProjectFormSection>
    </div>
    <template #footer>
      <div v-if="pDraft.err" class="err project-error" role="alert">{{ pDraft.err }}</div>
      <div class="project-footer">
        <label class="checkline project-enabled" :title="t('启用该项目（停用后调度器跳过，配置保留）')">
          <NSwitch v-model:value="pDraft.enabled" :aria-label="t('启用项目')" />
          <span>{{ t('启用项目') }}</span>
        </label>
        <div class="project-actions">
          <NButton @click="ui.projectDlg = null">{{ t('取消') }}</NButton>
          <NButton type="primary" @click="saveProject">{{ t('保存') }}</NButton>
        </div>
      </div>
    </template>
  </NModal>
</template>
