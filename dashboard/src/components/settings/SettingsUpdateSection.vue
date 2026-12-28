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
        <div v-if="store.state && settingsSection === 'app'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">settings</i> {{ it('应用') }}</template>
      <label class="checkline" :title="autostartSupported ? '' : it('当前系统不支持开机自启动（仅 Windows 安装版支持）')">
        <NSwitch :value="store.state.app_autostart.enabled" :disabled="!autostartSupported"
                 @update:value="toggleAutostart" />
        {{ autostartSupported ? it('开机自动启动（写入当前用户注册表）') : it('开机自动启动（仅 Windows 安装版支持）') }}
      </label>
      <div v-if="!autostartSupported" class="hint" style="margin:6px 0 10px 26px; line-height:1.6;">
        {{ it('当前系统不支持开机自启动；Linux 可用 systemd 服务，Docker 可用 restart 策略。') }}
      </div>
      <label class="checkline" style="margin-top:10px">
        <NSwitch v-model:value="updDraft.auto_check" />
        {{ it('启动时自动检查更新（Gitee / GitHub Release 源）') }}
      </label>
      <div class="frow" style="margin-top:10px">
        <div class="f1"><label>{{ it('更新通道') }}</label>
          <NSelect v-model:value="updDraft.channel" :options="[
            { label: it('latest（尝鲜：最高版本）'), value: 'latest' },
            { label: it('stable（稳定：Release 说明标注「发布通道：stable」）'), value: 'stable' },
          ]" />
        </div>
      </div>
      <div class="frow">
        <div class="f2"><label>{{ it('更新源仓库 URL（Gitee / GitHub，Release 附件放安装包）') }}</label>
          <NInput v-model:value="updDraft.repo" placeholder="https://gitee.com/xxx/orcsy 或 https://github.com/xxx/orcsy" /></div>
        <div class="f1"><label>{{ it('访问 token（私有仓库用）') }}</label>
          <NInput v-model:value="updDraft.token" type="password" show-password-on="click"
                  :placeholder="updTokenConfigured
                    ? tFmt('已配置：{p0}（留空保持不变）', { p0: updTokenMasked }) : it('可选')"
                  @update:value="updTokenTouched = true" /></div>
      </div>
      <div class="sfoot">
        <NButton :loading="updSaving" @click="saveUpdate">{{ it('保存更新配置') }}</NButton>
        <NButton :loading="updChecking" @click="checkUpdateNow">{{ it('检查更新') }}</NButton>
      </div>
      <div class="pkg-block">
        <div class="pkg-row">
          <div class="f2">
            <label>{{ it('手动导入本地安装包（orcsy-update-*.zip；同版本覆盖、升/降级均可）') }}</label>
            <NInput :value="localPkg" readonly :placeholder="it('尚未选择更新包文件')" />
          </div>
          <div class="f0 pkg-btns">
            <NButton @click="pickPackage">{{ it('选择安装包…') }}</NButton>
            <NButton type="primary" :loading="pkgInstalling" :disabled="!localPkg"
                     @click="installPackage">{{ it('安装更新包') }}</NButton>
          </div>
        </div>
        <div v-if="localPkg" class="pkg-meta">
          <NTag size="small" :bordered="false" :type="pkgTag.type">{{ pkgTag.text }}</NTag>
          <span class="hint">{{ pkgName }} · {{ it('安装全程静默无 UAC，完成后页面自动刷新；') }}
            {{ it('出错自动打开安装日志，无错误则不打开') }}</span>
        </div>
      </div>
          </NCard>
          <NCard size="small" class="scard" style="margin-top:14px">
            <template #header><i class="ms">lock</i> {{ it('看板访问密码') }}</template>
      <div class="frow">
        <div class="f1"><label>{{ it('看板登录密码（非空时访问页面/API 均需先登录，保存后立即生效）') }}</label>
          <NInput :value="authPwd" type="password" show-password-on="click"
                  :placeholder="store.state.web_cfg.auth_enabled
                    ? it('已设置，留空保持不变') : it('未设置（免登录；外网部署务必设置）')"
                  @update:value="onPwdInput" /></div>
        <div class="f0 pwd-btns">
          <NButton v-if="store.state.web_cfg.auth_enabled" size="small" quaternary
                   type="error" :disabled="authPwdClear" @click="clearAuthPwd">{{ it('清除密码（关闭鉴权）') }}</NButton>
        </div>
      </div>
      <div class="hint pwd-hint" v-if="authPwdClear">
        {{ it('将在保存后关闭登录鉴权（任何能访问该端口的人都可操作看板）；在上方重新输入密码可取消。') }}
      </div>
      <div class="hint pwd-hint" v-else-if="authPwdTouched">
        {{ it('将在保存后启用/更新登录密码，所有已登录会话立即失效，需用新密码重新登录。') }}
      </div>
      <div class="hint pwd-hint" v-else>
        {{ it('与调度/端口/日志保留解耦：此处的保存只提交密码改动。建议外网部署时设置强密码。') }}
      </div>
      <div class="sfoot"><NButton type="primary" @click="saveAuthPwd">{{ it('保存访问密码') }}</NButton></div>
          </NCard>
          <NCard size="small" class="scard" style="margin-top:14px">
            <template #header><i class="ms">lan</i> {{ it('网络与反向代理') }}</template>
      <div class="frow">
        <div class="f1"><label>{{ it('CORS 允许来源（逗号分隔，* = 允许全部）') }}</label>
          <NInput v-model:value="draft.web_cors" size="small" placeholder="*" /></div>
        <div class="f1"><label>{{ it('信任的反向代理 IP/CIDR（逗号分隔；只有来自这些地址的转发头才被采信）') }}</label>
          <NInput v-model:value="draft.web_trusted" size="small" placeholder="127.0.0.1, ::1" /></div>
      </div>
      <div class="frow">
        <div class="f2"><label>{{ it('对外公网地址（手机连接向导展示用，如 https://orcsy.example.com）') }}</label>
          <NInput v-model:value="draft.web_public_url" size="small" placeholder="https://orcsy.example.com" /></div>
      </div>
      <label class="checkline">
        <NSwitch v-model:value="draft.web_open_browser" />
        {{ it('启动时自动打开浏览器') }}
      </label>
      <div class="hint">
        {{ it('反代/穿透部署时填写：信任代理链用于解析真实客户端 IP（登录限速锚点）；公网地址用于「手机连接」二维码与向导展示。直连部署保持默认即可。') }}
      </div>
      <div class="sfoot"><NButton type="primary" :loading="webSaving" @click="saveWebSettings">{{ it('保存网络与反向代理设置') }}</NButton></div>
          </NCard>
        </div>
</template>
