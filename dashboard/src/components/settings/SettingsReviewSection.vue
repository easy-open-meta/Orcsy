<script setup lang="ts">
import { NAutoComplete, NButton, NCard, NCheckbox, NDynamicTags, NInput, NInputNumber, NModal, NProgress, NSelect, NSwitch, NTag, NTabs, NTabPane, NTooltip } from 'naive-ui'
import {
  message, fetchedTierCaps, secretStore, secretStoreLabel, runnerHealth, runnerHealthLabel,
  appSideExecLabel, SETTING_GROUPS, SECTION_GROUP, SECTION_LABEL, openGroups, SETTING_SEARCH_OPTIONS,
  SETTING_SEARCH_INDEX, settingsSearch, settingsSearchOptions, mobileGroup, groupOptions,
  mobileGroupItems, groupOfSection, toggleGroup, selectSection, jumpToSetting, draft, reviewDraft,
  reviewKeyMasked, reviewKeyConfigured, reviewKeyTouched, reviewSaving, reviewModelOptions,
  reviewFetching, apiKeyMasked, apiKeyConfigured, apiKeyTouched, updTokenMasked, updTokenConfigured,
  updTokenTouched, updDraft, backupDraft, targetsDraft, toolsCatalog, toolsDraft, browserTools,
  devServerTools, browserGroupEnabled, devServerGroupEnabled, toolsTab, cmdSearch, toolSearch,
  defaultToolCategories, defaultCommandCategories, toolCategories, commandCategories,
  mutatingToolsSet, riskyToolsSet, getToolRiskTag, getToolDesc, toggleToolsGroup,
  toggleCommandsGroup, toggleAllCommands, getGroupToolsCount, getGroupCommandsCount,
  getFilteredTools, getFilteredCommands, filteredToolCategories, filteredCommandCategories,
  toolsTotalCount, toolsEnabledCount, cmdsTotalCount, cmdsEnabledCount, debugActiveCount,
  commandsCatalog, commandsDraft, envDraft, pathAutofix, toolsSaving, localDebugDraft, subagentDraft,
  subagentLiveLimit, cleanupWindowsSandbox, saveConc, saveRiskApproval, testingBrowser,
  onTestBrowser, permOptions, permDraft, opRiskDefaults, opRiskDraft, opRiskOptions, opRiskLabels,
  execSandboxDraft, txSandboxDraft, harnessDraft, harnessSaving, harnessJsonMode, harnessRowSeq,
  harnessRows, harnessInputOptions, harnessOutputOptions, harnessExample, rowsFromHarnessRegistry,
  harnessRegistryFromRows, addHarnessRow, harnessDetecting, harnessPickVisible, harnessPickRows,
  addHarnessPresets, detectHarnessPresets, confirmHarnessPick, toggleHarnessJsonMode,
  txRollbackOptions, codeGraphDraft, replanDraft, lspDraft, lspLanguageOptions, riskDraft,
  riskApprovers, riskSaving, riskPolicyOptions, riskPolicyOptionsFull, riskProviderOptions,
  providerModal, providerSaving, providerEditing, providerTypeOptions, providerDraft, providerRows,
  providerBasePlaceholder, providerSummary, providerSecretPlaceholder, openProvider,
  providerConfigFromState, saveProvider, deleteProvider, useCurrentDomain, addRiskApprover,
  removeRiskApprover, notifyDraft, notifySaving, ALERT_RULE_META, ALERT_CHANNEL_OPTIONS,
  ALERT_SECURITY_OPTIONS, alertsEnabled, alertScanSeconds, alertMaxPerMinute, alertEmail,
  alertWebhook, alertRules, alertsSaving, alertTesting, alertTestMsg, applyAlertsCfg, saveAlerts,
  testAlertChannel, approvalDraft, approvalSaving, timeoutActionOptions, saveTaskApproval,
  maskingDraft, maskingSaving, mirrorTesting, mirrorTestingCat, mirrorApplying, mirrorsSaving,
  mirrorCustom, mirrorDisabled, mirrorSpeeds, mirrorTestedAt, mirrorTestedAtText, addCat, addUrl,
  inited, profilesDraft, profilesTouchedKeys, profilesSaving, editingProfileId, profileTestingId,
  roleSelectOptions, getRoleIcon, getRoleTemplate, loadRolePromptTemplate, syncProfilesDraft,
  addProfile, fillBuiltinProfiles, removeProfile, profileFetchingId, fetchProfileModelList,
  testProfileModel, saveProfiles, saveLlm, saveNotify, saveMasking, saveReview, fetchReviewModelList,
  effTaskModel, commentsSaving, saveComments, gitSaving, saveGit, webSaving, saveWebSettings,
  saveSched, saveAuthPwd, runlogSaving, saveRunlog, pickRunlogDir, budgetSaving,
  budgetCurrencyOptions, budgetRateSourceOptions, budgetRateLive, budgetRateSourceLabel, fmtRateTime,
  budgetRateRefreshing, refreshExchangeRate, saveBudget, resilienceSaving, saveResilience,
  egressSaving, saveEgress, egressStatus, backupSaving, newTarget, addTarget, removeTarget,
  targetOptions, saveBackup, backupNowSaving, backupNow, archiveNowSaving, archiveProject,
  archiveProjectOptions, archiveNow, probeSaving, testTarget, pausedProjects, resumeProject,
  auditEntries, auditLoading, auditAction, auditActor, loadAudit, mig, runlogBusy, migPercent,
  migTimer, fmtMB, pollMigration, retryRunlogMigration, authPwd, authPwdTouched, authPwdClear,
  onPwdInput, clearAuthPwd, autostartSupported, toggleAutostart, saveHarnessRegistry, saveTools,
  mirrorCategories, catOptions, mirrorRows, mirrorEnabled, toggleMirror, removeCustom, addCustom,
  latencyTag, mirrorsDirty, syncMirrorDraft, saveMirrors, testMirrors, applyMirrors, updSaving,
  saveUpdate, updChecking, checkUpdateNow, localPkg, pkgInstalling, pickPackage, pkgName, pkgVersion,
  pkgTag, installPackage, fetching, testing, modelSpecs, modelOptions, profileModelOptions,
  budgetPriceModelOptions, selectedSpec, fetchModels, testModel, onModelPick, providerOptions,
  protocolOptions, mainThinkingEnabled, savedTierCaps, llmTierCap, reviewTierCap, tierOptions,
  reviewTierOptions, profileTierCap, profileTierOptions, validTierFor, it, tFmt, store,
  settingsSection, beginRestartWait, openDirBrowser, refresh, api, cmpVersion, fmtTokens, fmtVer,
  miIcon, lookupTierCapability, recordModelTierCaps, tierHintText, tierSelectOptions, ProviderHelp,
  ProviderPermissionHelp, profileToggleLabel, settingsProfiles, settingsRecommendedProfile,
  settingsProfilesLoading, applyingProfile, pendingProfile, profileConfirmVisible,
  settingsProfilesError, settingsExpertOpen, toggleExpertSettings, initSettingsProfiles,
  chooseProfile, cancelProfileApply, confirmApplyProfile, disposeSettingsState,
} from './settingsState'
</script>

<template>
        <div v-if="store.state && settingsSection === 'review'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">rate_review</i> {{ it('任务审查（Review Agent）') }}</template>
      <label class="checkline">
        <NSwitch v-model:value="reviewDraft.enabled" />
        {{ it('启用审查（配置审查模型后即对全部项目默认生效；项目可单独关闭）') }}
      </label>
      <template v-if="reviewDraft.enabled">
        <div class="frow" style="margin-top:8px">
          <div class="f1"><label>{{ it('协议 provider') }}</label>
            <NSelect v-model:value="reviewDraft.provider" :options="[
              { label: it('openai（兼容协议）'), value: 'openai' },
              { label: 'anthropic', value: 'anthropic' },
            ]" /></div>
          <div class="f2"><label>{{ it('审查模型 model（必须与任务模型不同）') }}</label>
            <NSelect v-model:value="reviewDraft.model" :options="reviewModelOptions.map(m => ({ label: m.id, value: m.id }))"
                     filterable tag clearable :placeholder="it('如 deepseek-chat / glm-4-flash（可配便宜小模型）')"
                     @update:value="(v: string | null) => { reviewDraft.model = v || '' }" /></div>
        </div>
        <div class="frow">
          <div class="f1"><label>{{ it('接口 base_url') }}</label>
            <NInput v-model:value="reviewDraft.base_url" placeholder="https://api.deepseek.com/v1" /></div>
        <div class="f1"><label>{{ it('工具调用协议（留空继承全局）') }}</label>
          <NSelect v-model:value="reviewDraft.tool_protocol" :options="[
            { label: it('跟随全局'), value: '' },
            { label: 'native — 原生 function calling', value: 'native' },
            { label: 'text — 文本协议兜底', value: 'text' },
          ]" /></div>
          <div class="f1"><label>{{ it('密钥 api_key') }}</label>
            <NInput v-model:value="reviewDraft.api_key" type="password"
                    :show-password-on="reviewDraft.api_key ? 'click' : undefined"
                    :placeholder="reviewKeyConfigured && reviewKeyMasked ? tFmt('已配置（{p0}），留空保持原值', { p0: reviewKeyMasked }) : it('审查模型服务密钥')"
                    @update:value="reviewKeyTouched = true" /></div>
        </div>
        <div v-show="settingsExpertOpen" class="expert-zone">
        <label class="checkline" style="margin-top: 6px">
          <NSwitch v-model:value="reviewDraft.enable_thinking" />
          {{ it('请求侧开启模型思考（审查模型）') }}
          <span class="hint">{{ it('默认关闭：审查模型通常无需开启；Anthropic 审查模型需开启后才返回 thinking 块并应用档位。') }}</span>
        </label>
        <div class="frow" v-if="reviewTierCap.supported" style="margin-bottom: 10px">
          <div class="f1">
            <label>{{ it('模型推理档位 reasoning_effort（仅支持的厂商模型显示）') }}</label>
            <NSelect v-model:value="reviewDraft.reasoning_effort" :options="reviewTierOptions"
                     :disabled="reviewTierCap.needsThinking && !reviewDraft.enable_thinking" />
            <div class="hint">{{ tierHintText(reviewTierCap) }}</div>
          </div>
        </div>
        <div class="frow">
          <div class="f1"><label>{{ it('单次审查轮数上限（max_turns）') }}</label>
            <NInputNumber v-model:value="reviewDraft.max_turns" :min="-1" :max="100" :placeholder="it('-1 为不限')" />
            <div class="hint" style="margin-top:2px">{{ it('单次审查工具交互轮次上限（-1 为不限，默认 10）') }}</div></div>
          <div class="f1"><label>{{ it('返工审查轮数上限（全局默认，-1 为不上限）') }}</label>
            <NInputNumber v-model:value="reviewDraft.max_review_rounds" :min="-1" :max="10" :placeholder="it('-1 为不限')" />
            <div class="hint" style="margin-top:2px">{{ it('不通过累计达到上限转受阻（-1 表示不上限持续返工）') }}</div></div>
        </div>
        <label class="checkline stack">
          <NSwitch v-model:value="reviewDraft.security_enabled" />
          {{ it('独立安全审查轮') }}
          <span class="hint">{{ it('AI 审查前先做确定性密钥扫描与可选依赖 CVE；默认开启，不额外调用模型。') }}</span>
        </label>
        <div class="frow">
          <div class="f1"><label>{{ it('安全审查阻断阈值') }}</label>
            <NSelect v-model:value="reviewDraft.security_fail_on" :options="[
              { label: it('major — 密钥泄露与依赖 CVE 都阻断'), value: 'major' },
              { label: it('blocker — 仅密钥泄露阻断，CVE 只留提示'), value: 'blocker' },
            ]" />
            <div class="hint" style="margin-top:2px">{{ it('独立于项目质量门 fail_on；默认 major 保持「密钥 + CVE」都阻断。') }}</div></div>
            <div class="f1"><label>{{ it('保留问题条数上限（max_issues）') }}</label>
              <NInputNumber v-model:value="reviewDraft.max_issues" :min="1" :max="500" />
              <div class="hint" style="margin-top:2px">{{ it('任务正文与返工输入保留的问题条数（按严重度优先）；完整清单仍在运行台账。') }}</div></div>
          </div>
          <label class="checkline stack">
            <NSwitch v-model:value="reviewDraft.require_evidence" />
            {{ it('审查意见必须附验收标准与证据') }}
            <span class="hint">{{ it('blocker/major 缺少 criterion/evidence（或复现命令）时自动降级为提示，防止无依据的挑刺阻断合入。') }}</span>
          </label>
          <label class="checkline stack">
            <NSwitch v-model:value="reviewDraft.require_rework_verification" />
            {{ it('返工轮必须附测试/构建证据') }}
            <span class="hint">{{ it('返工任务 completed 前必须运行 test/build/lint/typecheck 并成功；review_no_tests 任务可豁免。') }}</span>
          </label>
          <label class="checkline stack">
            <NSwitch v-model:value="reviewDraft.verify_repro" />
            {{ it('复跑审查声称失败的测试') }}
            <span class="hint">{{ it('审查问题提供 repro_command 时由系统复跑；退出码 0（未复现）降级为提示，只允许测试/构建/静态检查类命令。') }}</span>
          </label>
          <label class="checkline stack">
            <NSwitch v-model:value="reviewDraft.allow_test_commands" />
            {{ it('审查可执行测试命令') }}
            <span class="hint">{{ it('审查 agent 可用 run_command 实测验证（受项目命令白名单与访问权限审批约束）；关闭=纯只读审查。') }}</span>
          </label>
          <label class="checkline stack">
            <NSwitch v-model:value="reviewDraft.squash_merge" />
            {{ it('返工通过后收敛提交') }}
            <span class="hint">{{ it('返工任务的多个 WIP 提交在通过审查后 merge --squash 收敛为单提交；关闭=保留 --no-ff 合并。') }}</span>
          </label>
        </div>
          <div class="btnrow" style="margin-top:6px">
            <NButton size="small" :loading="reviewFetching" @click="fetchReviewModelList">{{ it('获取模型列表') }}</NButton>
            <span class="hint">{{ it('审查与任务使用不同模型交叉验证，防止「自审自批」；后端保存时强制校验互斥。') }}</span>
          </div>
        </template>
      <div class="sfoot"><NButton type="primary" :loading="reviewSaving" @click="saveReview">{{ it('保存审查配置') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="store.state && settingsSection === 'comments'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">forum</i> {{ it('任务评论与 @Agent') }}</template>
            <label class="checkline">
              <NSwitch v-model:value="draft.comments_enabled" />
              {{ it('启用评论区 @成员征求只读意见') }}
              <span class="hint">{{ it('评论里 @项目小组成员会触发一次只读独立运行（不改变任务状态）；关闭后 @ 仅作普通提及。') }}</span>
            </label>
            <div v-show="settingsExpertOpen" class="expert-zone">
              <div class="frow">
                <div class="f1"><label>{{ it('全局在途 @Agent 运行数上限') }}</label>
                  <NInputNumber v-model:value="draft.comments_max_concurrent" :min="1" :max="16" /></div>
                <div class="f1"><label>{{ it('单任务并发 @Agent 数上限') }}</label>
                  <NInputNumber v-model:value="draft.comments_max_per_task" :min="1" :max="8" /></div>
                <div class="f1"><label>{{ it('单任务每日 @Agent 运行上限') }}</label>
                  <NInputNumber v-model:value="draft.comments_max_per_task_daily" :min="0" :max="1000" /></div>
                <div class="f1"><label>{{ it('单次只读探索轮数上限') }}</label>
                  <NInputNumber v-model:value="draft.comments_max_turns" :min="1" :max="100" /></div>
              </div>
              <div class="hint">
                {{ it('超额自动排队或拒绝，防止评论风暴烧 token；每日上限 0 = 不限制。') }}
              </div>
            </div>
            <div class="sfoot"><NButton type="primary" :loading="commentsSaving" @click="saveComments">{{ it('保存评论 @Agent 设置') }}</NButton></div>
          </NCard>
        </div>
</template>
