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
        <div v-if="store.state && settingsSection === 'sched'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">schedule</i> {{ it('调度与看板') }}</template>
      <div class="frow">
        <div class="f1"><label>{{ it('扫描间隔（秒，30~86400）') }}</label><NInputNumber v-model:value="draft.interval" :min="30" :max="86400" /></div>
        <div class="f1"><label>{{ it('并行 Agent 数（1~16）') }}</label><NInputNumber v-model:value="draft.parallel" :min="1" :max="16" /></div>
        <div class="f1"><label>{{ it('看板端口（下次启动生效）') }}</label><NInputNumber v-model:value="draft.port" :min="1" :max="65535" /></div>
      </div>
      <div v-show="settingsExpertOpen" class="expert-zone">
        <div class="frow">
          <div class="f1"><label>{{ it('日志保留（天，0 为关闭自动归档清理，保存后立即执行）') }}</label>
            <NInputNumber v-model:value="draft.retention" :min="0" :max="365" /></div>
          <div class="f1"><label>{{ it('日志总占用上限（MB，超出从最旧删起，0 为不限制）') }}</label>
            <NInputNumber v-model:value="draft.max_total_mb" :min="0" :max="100000" /></div>
        </div>
        <div class="frow">
          <div class="f1"><label>{{ it('日志级别（立即生效；文件日志恒记 DEBUG）') }}</label>
            <NSelect v-model:value="draft.log_level" size="small"
                     :options="['DEBUG', 'INFO', 'WARNING', 'ERROR'].map(v => ({ label: v, value: v }))" /></div>
          <div class="f1"><label>{{ it('日志文件路径（保存后立即生效，留空 = logs/orcsy.log）') }}</label>
            <NInput v-model:value="draft.log_file" size="small" placeholder="logs/orcsy.log" /></div>
        </div>
      </div>
      <div class="sfoot"><NButton type="primary" @click="saveSched">{{ it('保存调度配置') }}</NButton></div>
          </NCard>
          <!-- 任务级人类审批门：任务执行前挂起等人同意。默认关闭，行为与从前完全一致 -->
          <NCard size="small" class="scard" style="margin-top:14px">
            <template #header><i class="ms">rule</i> {{ it('任务审批门') }}</template>
      <label class="checkline">
        <NSwitch v-model:value="approvalDraft.enabled" />
        {{ it('未标注的任务执行前也需要人工审批') }}
        <span class="hint">{{ it('任务文件里标注了 requires_human_approval 的以任务为准：true 必等、false 不等；只有未标注的任务才跟随这个开关。') }}</span>
      </label>
      <div v-show="settingsExpertOpen" class="expert-zone">
        <div class="frow">
          <div class="f1"><label>{{ it('审批超时（分钟，0 为一直等待）') }}</label>
            <NInputNumber v-model:value="approvalDraft.timeout_minutes" :min="0" :max="10080" /></div>
          <div class="f1"><label>{{ it('超时后') }}</label>
            <NSelect v-model:value="approvalDraft.timeout_action" :options="timeoutActionOptions" /></div>
        </div>
      </div>
      <div class="hint">
        {{ it('等待审批的任务不建 worktree、不消耗 token；同意后放行一次执行，拒绝转受阻。重新入队（返工/受阻重开）会再次触发审批。与合入前风险审批相互独立。') }}
      </div>
      <div class="sfoot"><NButton type="primary" :loading="approvalSaving" @click="saveTaskApproval">{{ it('保存审批门设置') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="store.state && settingsSection === 'notify'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">notifications</i> {{ it('提醒设置') }}</template>
      <div class="frow">
        <div class="f1"><label class="checkline">
          <NSwitch v-model:value="notifyDraft.sound" />
          {{ it('提示音') }}
          <span class="hint">{{ it('完成/受阻时播程序内置提示音（完成「叮咚」，受阻警示音；随程序分发，不跟随系统声音方案），音频缺失时回退 Windows 系统音。') }}</span>
        </label></div>
        <div class="f1"><label class="checkline">
          <NSwitch v-model:value="notifyDraft.system" />
          {{ it('系统通知') }}
          <span class="hint">{{ it('完成/受阻时弹托盘气泡，看板没开也能收到；--no-tray 启动时无渠道。') }}</span>
        </label></div>
      </div>
      <div class="sfoot"><NButton type="primary" :loading="notifySaving" @click="saveNotify">{{ it('保存提醒设置') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="store.state && settingsSection === 'alerts'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">campaign</i> {{ it('告警通知') }}</template>
            <template #header-extra>
              <NButton size="small" type="primary" :loading="alertsSaving" @click="saveAlerts">{{ it('保存') }}</NButton>
            </template>
            <p class="hint">{{ it('任务完成/受阻、审查退回、待审批、项目熔断与预算暂停时，通过邮件或 Webhook 推送给人。默认关闭；告警失败不影响任务执行。') }}</p>
            <div class="frow">
              <div class="f1"><label class="checkline">
                <NSwitch v-model:value="alertsEnabled" />
                {{ it('启用外部告警') }}
                <span class="hint">{{ it('总开关；关闭后所有规则与通道都不发送。') }}</span>
              </label></div>
              <div class="f2">
                <div class="flabel">{{ it('状态扫描间隔（秒）') }}</div>
                <NInputNumber v-model:value="alertScanSeconds" :min="10" :max="300" size="small" />
              </div>
              <div class="f2">
                <div class="flabel">{{ it('每分钟最多发送') }}</div>
                <NInputNumber v-model:value="alertMaxPerMinute" :min="1" :max="600" size="small" />
              </div>
            </div>

            <div class="fsep" />
            <div class="frow">
              <div class="f1"><strong>{{ it('邮件告警') }}</strong></div>
              <div class="f0"><NSwitch v-model:value="alertEmail.enabled" /></div>
            </div>
            <div class="frow">
              <div class="f1"><div class="flabel">{{ it('SMTP 服务器') }}</div>
                <NInput v-model:value="alertEmail.smtp_host" size="small" placeholder="smtp.example.com" /></div>
              <div class="f2"><div class="flabel">{{ it('端口') }}</div>
                <NInputNumber v-model:value="alertEmail.smtp_port" :min="1" :max="65535" size="small" /></div>
              <div class="f2"><div class="flabel">{{ it('加密方式') }}</div>
                <NSelect v-model:value="alertEmail.security" :options="ALERT_SECURITY_OPTIONS" size="small" /></div>
              <div class="f2"><div class="flabel">{{ it('超时（秒）') }}</div>
                <NInputNumber v-model:value="alertEmail.timeout_seconds" :min="1" :max="120" size="small" /></div>
            </div>
            <div class="frow">
              <div class="f1"><div class="flabel">{{ it('用户名') }}</div>
                <NInput v-model:value="alertEmail.username" size="small" /></div>
              <div class="f1"><div class="flabel">{{ it('密码 / 授权码') }}</div>
                <NInput v-model:value="alertEmail.password" type="password" show-password-on="click" size="small"
                        :placeholder="alertEmail.password_configured ? it('已配置（留空保持）') : it('未配置')" /></div>
              <div class="f1"><div class="flabel">{{ it('发件人') }}</div>
                <NInput v-model:value="alertEmail.from" size="small" :placeholder="it('邮箱或 名称 <邮箱>；留空 = 用户名')" /></div>
            </div>
            <div class="frow">
              <div class="f1"><div class="flabel">{{ it('收件人（逗号分隔）') }}</div>
                <NInput v-model:value="alertEmail.to" size="small" placeholder="ops@example.com" /></div>
              <div class="f2"><div class="flabel">{{ it('主题前缀') }}</div>
                <NInput v-model:value="alertEmail.subject_prefix" size="small" /></div>
              <div class="f2"><label class="checkline">
                <NSwitch v-model:value="alertEmail.verify_tls" /> {{ it('校验 TLS 证书') }}</label></div>
              <div class="f0"><NButton size="small" :loading="!!alertTesting.email" :title="it('先保存当前配置，再发送测试')" @click="testAlertChannel('email')">{{ it('发送测试') }}</NButton></div>
            </div>
            <div v-if="alertTestMsg.email" class="hint">{{ alertTestMsg.email }}</div>

            <div class="fsep" />
            <div class="frow">
              <div class="f1"><strong>{{ it('Webhook 告警') }}</strong></div>
              <div class="f0"><NSwitch v-model:value="alertWebhook.enabled" /></div>
            </div>
            <div class="frow">
              <div class="f1"><div class="flabel">{{ it('Webhook 地址') }}</div>
                <NInput v-model:value="alertWebhook.url" size="small"
                        :placeholder="alertWebhook.url_configured ? (alertWebhook.url_masked || it('已配置（留空保持）')) : 'https://hooks.example.com/orcsy'" /></div>
              <div class="f1"><div class="flabel">{{ it('签名密钥（可选）') }}</div>
                <NInput v-model:value="alertWebhook.secret" type="password" show-password-on="click" size="small"
                        :placeholder="alertWebhook.secret_configured ? it('已配置（留空保持）') : it('未配置')" /></div>
              <div class="f2"><div class="flabel">{{ it('超时（秒）') }}</div>
                <NInputNumber v-model:value="alertWebhook.timeout_seconds" :min="1" :max="120" size="small" /></div>
              <div class="f2"><label class="checkline">
                <NSwitch v-model:value="alertWebhook.verify_tls" /> {{ it('校验 TLS 证书') }}</label></div>
              <div class="f0"><NButton size="small" :loading="!!alertTesting.webhook" :title="it('先保存当前配置，再发送测试')" @click="testAlertChannel('webhook')">{{ it('发送测试') }}</NButton></div>
            </div>
            <div v-if="alertTestMsg.webhook" class="hint">{{ alertTestMsg.webhook }}</div>

            <div class="fsep" />
            <div class="flabel"><strong>{{ it('告警规则') }}</strong>
              <span class="hint">{{ it('逐事件设置开关、推送通道与防重复节奏；默认全部启用、冷却 300 秒、不重复提醒。') }}</span>
            </div>
            <div v-show="settingsExpertOpen" class="expert-zone">
            <div class="alert-legend">
              <span><b>{{ it('冷却') }}</b>：{{ it('同一任务/项目在此时长内重复触发只发一次，防止刷屏（0 = 不限）。') }}</span>
              <span><b>{{ it('重复间隔 / 次数') }}</b>：{{ it('仅对持续未处理的状态（待审批 / 项目熔断 / 预算暂停）生效：每隔 N 秒再提醒，最多 M 次（0 = 不重复）。') }}</span>
            </div>
            <div class="alert-rules">
              <div class="arow arhead">
                <span>{{ it('告警事件') }}</span>
                <span>{{ it('启用') }}</span>
                <span>{{ it('通道') }}</span>
                <span :title="it('同一任务/项目在此时长内重复触发只发一次；0 = 不限')">{{ it('冷却（秒）') }}</span>
                <span :title="it('仅持续状态事件生效：未处理时每隔多久再提醒')">{{ it('重复间隔（秒）') }}</span>
                <span :title="it('重复提醒上限（不含首次）；0 = 不重复')">{{ it('重复次数') }}</span>
              </div>
              <div v-for="meta in ALERT_RULE_META" :key="meta.key" class="arow">
                <span class="aname">
                  <span>{{ it(meta.label) }}</span>
                  <span class="adesc">{{ it(meta.desc) }}</span>
                </span>
                <span class="arnum">
                  <span class="arflabel">{{ it('启用') }}</span>
                  <NSwitch size="small" v-model:value="alertRules[meta.key].enabled" />
                </span>
                <span class="arnum">
                  <span class="arflabel">{{ it('通道') }}</span>
                  <NSelect multiple size="small" v-model:value="alertRules[meta.key].channels"
                           :options="ALERT_CHANNEL_OPTIONS" />
                </span>
                <span v-if="meta.repeatable" class="arnum" :title="it('持续状态事件按扫描去重，不使用冷却')">
                  <span class="arflabel">{{ it('冷却（秒）') }}</span>
                  <span class="aroff">—</span>
                </span>
                <span v-else class="arnum">
                  <span class="arflabel">{{ it('冷却（秒）') }}</span>
                  <NInputNumber size="small" v-model:value="alertRules[meta.key].cooldown_seconds" :min="0" :max="86400" />
                </span>
                <template v-if="meta.repeatable">
                  <span class="arnum">
                    <span class="arflabel">{{ it('重复间隔（秒）') }}</span>
                    <NInputNumber size="small" v-model:value="alertRules[meta.key].repeat_interval_seconds" :min="0" :max="86400" />
                  </span>
                  <span class="arnum">
                    <span class="arflabel">{{ it('重复次数') }}</span>
                    <NInputNumber size="small" v-model:value="alertRules[meta.key].max_repeats" :min="0" :max="100" />
                  </span>
                </template>
                <template v-else>
                  <span class="arnum" :title="it('仅持续未处理的状态事件支持重复提醒')">
                    <span class="arflabel">{{ it('重复间隔（秒）') }}</span>
                    <span class="aroff">—</span>
                  </span>
                  <span class="arnum" :title="it('仅持续未处理的状态事件支持重复提醒')">
                    <span class="arflabel">{{ it('重复次数') }}</span>
                    <span class="aroff">—</span>
                  </span>
                </template>
              </div>
            </div>
            </div>
            <div class="sfoot"><NButton type="primary" :loading="alertsSaving" @click="saveAlerts">{{ it('保存告警设置') }}</NButton></div>

            <div class="fsep" />
            <div class="flabel"><strong>{{ it('最近发送') }}</strong>
              <span class="hint">{{ it('仅显示本次进程内最近 10 条实际投递结果，用于确认通道是否正常。') }}</span>
            </div>
            <div v-if="!(store.state?.alerts_status?.recent?.length)" class="hint">{{ it('暂无发送记录') }}</div>
            <div v-else class="alert-log">
              <div v-for="(d, i) in store.state?.alerts_status?.recent || []" :key="i" class="alog">
                <span class="atime">{{ d.at }}</span>
                <span>{{ d.channel }}</span>
                <span>{{ d.kind }}</span>
                <span :class="d.ok ? 'aok' : 'abad'">{{ d.ok ? it('成功') : it('失败') }}</span>
                <span class="hint">{{ d.project }}/{{ d.task_id }}<template v-if="d.error"> · {{ d.error }}</template></span>
              </div>
            </div>
          </NCard>
        </div>
        <div v-if="store.state && settingsSection === 'runlog'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">receipt_long</i> {{ it('运行台账（RunLog）') }}</template>
            <div v-if="runlogBusy || mig?.state === 'failed'" class="migbox">
              <NProgress type="line" :percentage="migPercent" :processing="runlogBusy"
                         :status="mig?.state === 'failed' ? 'error' : 'default'" />
              <div class="hint" style="margin-top:6px">
                <template v-if="runlogBusy">
                  {{ it('正在迁移') }} {{ mig?.done_runs || 0 }}/{{ mig?.total_runs || 0 }} {{ it('个 run') }} ·
                  {{ fmtMB(mig?.done_bytes) }}/{{ fmtMB(mig?.total_bytes) }}
                  <template v-if="mig?.current"> · {{ it('当前') }} {{ mig.current }}</template>
                </template>
                <template v-else>
                  {{ it('迁移失败：') }}{{ mig?.error || it('未知错误') }}
                  <NButton size="tiny" type="warning" style="margin-left:8px"
                           @click="retryRunlogMigration">{{ it('重试迁移') }}</NButton>
                </template>
              </div>
            </div>
            <label class="checkline">
              <NSwitch v-model:value="draft.runlog_enabled" :disabled="runlogBusy" />
              {{ it('启用运行台账') }}
              <span class="hint">{{ it('每个任务一轮执行生成一个 run 目录：事件流 + diff + 测试输出 + 审查结论 + 用量。用于看板「任务详情 → 运行记录」回放；关闭后不再记录，不影响任务执行。') }}</span>
            </label>
            <div v-show="settingsExpertOpen" class="expert-zone">
              <div class="frow">
                <div class="f1"><label>{{ it('保留天数（0 为不按时间清理）') }}</label>
                  <NInputNumber v-model:value="draft.runlog_retention" :min="0" :max="3650"
                                :disabled="runlogBusy" /></div>
                <div class="f1"><label>{{ it('总占用上限（MB，超出从最旧 run 删起，0 为不限制）') }}</label>
                  <NInputNumber v-model:value="draft.runlog_max_mb" :min="0" :max="100000"
                                :disabled="runlogBusy" /></div>
              </div>
              <div class="frow">
                <div class="f1"><label>{{ it('台账目录（留空 = 配置文件同级 runs/；改目录会自动迁移历史记录）') }}</label>
                  <div class="pathline">
                    <NInput v-model:value="draft.runlog_dir" :disabled="runlogBusy"
                            :placeholder="it('留空使用默认目录；也可输入绝对路径')" />
                    <NButton :disabled="runlogBusy" @click="pickRunlogDir">{{ it('浏览…') }}</NButton>
                  </div>
                </div>
              </div>
              <div class="hint">
                {{ it('默认不写入受管仓库；自定义目录建议放本机独立磁盘。切换目录后后台异步迁移，') }}
                {{ it('迁移期间台账设置与回放按钮会锁定并显示进度。') }}
              </div>
            </div>
            <div class="sfoot"><NButton type="primary" :loading="runlogSaving"
                                        :disabled="runlogBusy" @click="saveRunlog">{{ it('保存运行台账设置') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="store.state && settingsSection === 'budget'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">savings</i> {{ it('预算与成本') }}</template>
            <label class="checkline">
              <NSwitch v-model:value="draft.budget_enabled" />
              {{ it('启用预算硬闸') }}
              <span class="hint">{{ it('超限立即停止本次执行（任务标记为受阻，原因 budget_exceeded），保留 worktree 成果；项目当日用尽后暂停领取新任务。默认关闭。') }}</span>
            </label>
            <div class="frow">
              <div class="f1"><label>{{ it('单任务 token 上限（prompt + completion，0 = 不限制）') }}</label>
                <NInputNumber v-model:value="draft.budget_task_tokens" :min="0" :max="1000000000" /></div>
              <div class="f1"><label>{{ it('项目当日 token 上限（本地自然日，0 = 不限制）') }}</label>
                <NInputNumber v-model:value="draft.budget_day_tokens" :min="0" :max="10000000000" /></div>
              <div class="f1"><label>{{ it('单任务成本上限（元，0 = 不限制）') }}</label>
                <NInputNumber v-model:value="draft.budget_task_cost" :min="0" :max="1000000000" /></div>
            </div>
            <div v-show="settingsExpertOpen" class="expert-zone">
            <div class="price-rate">
              <label>{{ it('美元 → 人民币汇率') }}</label>
              <NSelect v-model:value="draft.budget_rate_source" :options="budgetRateSourceOptions" class="rate-src" />
              <NInputNumber v-model:value="draft.budget_usd_rate" :min="0.01" :max="100000" :step="0.05" />
              <NButton v-if="draft.budget_rate_source === 'auto'" size="small" secondary
                      :loading="budgetRateRefreshing" @click="refreshExchangeRate">{{ it('立即更新') }}</NButton>
            </div>
            <div class="hint">
              {{ it('自动获取成功时会同步为此汇率；获取失败时作为回退值使用（可手动调整）') }}
              <template v-if="budgetRateLive"> · {{ it('当前生效汇率') }} {{ budgetRateLive.rate.toFixed(4) }}
                <template v-if="budgetRateSourceLabel">（{{ budgetRateSourceLabel }}<template v-if="budgetRateLive.fetched_at">，{{ it('更新于') }} {{ fmtRateTime(budgetRateLive.fetched_at) }}</template>）</template>
                <template v-if="budgetRateLive.stale && budgetRateLive.source !== 'fallback'"> · {{ it('可能已过期，正在使用上次的值') }}</template>
              </template>
            </div>
            <label style="margin-top:10px">{{ it('模型单价表（按所选币种填写每百万 tokens 单价；配置后成本上限才生效）') }}</label>
            <div class="price-table">
              <div class="price-head">
                <span>{{ it('模型 / 币种') }}</span>
                <span>{{ it('输入单价 / 百万 tokens') }}</span>
                <span>{{ it('输出单价 / 百万 tokens') }}</span>
                <span>{{ it('缓存单价 / 百万 tokens') }}</span>
                <span />
              </div>
              <div v-for="(row, i) in draft.budget_prices" :key="i" class="price-row">
                <div class="price-model">
                  <NSelect v-model:value="row.model" size="small" filterable clearable
                           :options="budgetPriceModelOptions"
                           :placeholder="it('选择模型')" />
                  <NSelect v-model:value="row.currency" size="small" class="price-cur"
                           :options="budgetCurrencyOptions" />
                </div>
                <NInputNumber v-model:value="row.prompt" size="small" :min="0" :max="1000000"
                              :placeholder="it('输入')" />
                <NInputNumber v-model:value="row.completion" size="small" :min="0" :max="1000000"
                              :placeholder="it('输出')" />
                <NInputNumber v-model:value="row.cache" size="small" :min="0" :max="1000000"
                              :placeholder="it('缓存')" />
                <NButton size="tiny" quaternary type="error"
                         @click="draft.budget_prices.splice(i, 1)">
                  <i class="ms sm">delete</i>
                </NButton>
              </div>
              <div v-if="!draft.budget_prices.length" class="hint">
                {{ it('尚未配置单价：未配单价的模型只按 token 限额，不计算成本') }}
              </div>
              <NButton size="tiny" secondary
                       @click="draft.budget_prices.push({ model: '', prompt: 0, completion: 0, cache: 0, currency: 'cny' })">
                <i class="ms sm">add</i> {{ it('添加模型单价') }}
              </NButton>
            </div>
            <div class="hint">
              {{ it('成本只对配置了单价的模型计算（每百万 tokens 的输入、输出、缓存单价，按各行所选币种填写）。美元单价按汇率折算成人民币后计入成本上限。') }}
              {{ it('预算超限不是失败：任务停在受阻，调高预算后重新入队即可续跑。') }}
            </div>
            </div>
            <label style="margin-top:6px">{{ it('各项目今日用量') }}</label>
            <div class="budget-today">
              <div v-for="(v, k) in (store.state.budget_today || {})" :key="k" class="budget-row">
                <span class="budget-name">{{ k }}</span>
                <span>{{ fmtTokens(v.total_tokens || 0) }} tokens</span>
                <span>¥{{ (v.cost_cny || 0).toFixed(4) }}<template v-if="v.cost_usd"> · ${{ v.cost_usd.toFixed(4) }}</template></span>
              </div>
              <div v-if="!Object.keys(store.state.budget_today || {}).length" class="hint">{{ it('今日暂无用量记录') }}</div>
            </div>
            <div class="sfoot"><NButton type="primary" :loading="budgetSaving" @click="saveBudget">{{ it('保存预算设置') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="store.state && settingsSection === 'git'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">commit</i> {{ it('Git 自动化') }}</template>
            <label class="checkline">
              <NSwitch v-model:value="draft.git_commit_and_merge" />
              {{ it('任务完成后自动提交并合并回主分支') }}
              <span class="hint">{{ it('默认关闭：改动直接保留在工作区供人工检查（项目卡片「待人工提交」）。开启后 Agent 完成任务即自动 commit + merge；项目级设置可覆盖此全局默认。') }}</span>
            </label>
            <div v-show="settingsExpertOpen" class="expert-zone">
              <div class="frow">
                <div class="f1"><label>{{ it('Agent 提交作者名（空 = 跟随仓库现有 git config）') }}</label>
                  <NInput v-model:value="draft.git_author_name" size="small" placeholder="Orcsy Agent" /></div>
                <div class="f1"><label>{{ it('Agent 提交作者邮箱（空 = 跟随仓库现有 git config）') }}</label>
                  <NInput v-model:value="draft.git_author_email" size="small" placeholder="agent@example.com" /></div>
              </div>
              <div class="hint">
                {{ it('企业审计场景用作者身份区分「Agent 提交」与「人工提交」；项目级可在项目设置里单独覆盖。') }}
              </div>
            </div>
            <div class="sfoot"><NButton type="primary" :loading="gitSaving" @click="saveGit">{{ it('保存 Git 自动化设置') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="store.state && settingsSection === 'mirrors'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">sync_alt</i> {{ it('镜像源管理与测速选源') }}</template>
      <div class="mirror-ops">
        <NButton size="small" :loading="mirrorTesting" @click="testMirrors()">{{ it('测速全部源') }}</NButton>
        <NButton size="small" type="primary" :loading="mirrorApplying" @click="applyMirrors">
          {{ it('应用最快源到环境变量') }}</NButton>
        <span class="hint" v-if="mirrorTestedAt">{{ it('上次测速：') }}{{ mirrorTestedAtText }}</span>
        <span class="hint" v-else>{{ it('尚未测速（Agent 会按内置默认顺序下载）') }}</span>
      </div>
      <div class="hint tool-foot">
        {{ it('测速结果为绕过系统代理的 HTTP 首包响应时延，仅用于比较直连延迟；结果保存至') }}
        {{ it('mirror_speeds.json，Agent 的 env-setup 技能会自动带上「最快源优先」清单。') }}
        {{ it('「应用最快源」把代理类（GOPROXY / pip index / npm registry）的冠军写进上方环境变量。') }}
      </div>

      <div v-for="cat in mirrorCategories" :key="cat.key" class="mcat">
        <div class="mcat-head">
          <span class="mcat-name">{{ cat.label }}</span>
          <NTag size="tiny" :bordered="false" :type="cat.kind === 'proxy' ? 'info' : 'default'">
            <template v-if="cat.kind === 'proxy'"><i class="ms sm">arrow_forward</i> {{ it('可应用') }} {{ cat.env_var }}</template>
            <template v-else>{{ it('下载源') }}</template></NTag>
          <NButton size="tiny" quaternary :loading="mirrorTestingCat === cat.key"
                   :disabled="mirrorTesting" @click="testMirrors(cat.key)">{{ it('只测这类') }}</NButton>
        </div>
        <div v-for="row in mirrorRows(cat.key)" :key="row.url" class="mrow">
          <NSwitch size="small" :value="mirrorEnabled(row.url)"
                   @update:value="(v: boolean) => toggleMirror(row.url, v)" />
          <span class="murl">{{ row.url }}</span>
          <NTag v-if="row.builtin" size="tiny" :bordered="false">{{ it('内置') }}·{{ row.label }}</NTag>
          <NTag v-else size="tiny" :bordered="false" type="success">{{ it('自定义') }}</NTag>
          <NTag size="tiny" :bordered="false" :type="latencyTag(row.url).type">
            {{ latencyTag(row.url).text }}</NTag>
          <NButton v-if="!row.builtin" size="tiny" quaternary type="error"
                   @click="removeCustom(cat.key, row.url)">{{ it('删除') }}</NButton>
        </div>
      </div>

      <div class="madd">
        <NSelect v-model:value="addCat" size="small" :options="catOptions" class="madd-cat" />
        <NInput v-model:value="addUrl" size="small" class="madd-url"
                :placeholder="it('要添加的镜像 URL（http(s)://，需可直接访问；测速时会一并探测）')"
                @keyup.enter="addCustom" />
        <NButton size="small" @click="addCustom">{{ it('添加镜像源') }}</NButton>
      </div>
      <div class="hint tool-foot">
        {{ it('添加/禁用需点下方「保存镜像源配置」生效；禁用的源不参与测速、也不会推荐给 Agent；') }}
        {{ it('自定义源若是内网镜像通常最快，测速后自动成为首选。') }}
      </div>

      <div class="sfoot">
        <NButton type="primary" :loading="mirrorsSaving" :disabled="!mirrorsDirty"
                 @click="saveMirrors">{{ it('保存镜像源配置') }}</NButton>
      </div>
          </NCard>
        </div>
        <div v-if="store.state && settingsSection === 'backup'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">archive</i> {{ it('存储目标') }}</template>
            <div class="hint tool-foot">
              {{ it('配置备份与项目任务归档共用这些目标；local 为内置本地目标（配置目录 backups/），无需声明。') }}
              {{ it('密钥留空 = 保持不变。') }}
            </div>
            <div v-for="(t, i) in targetsDraft" :key="i" class="trow">
              <div class="frow">
                <div class="f1"><label>{{ it('目标名') }}</label>
                  <NInput v-model:value="t.name" :placeholder="it('如 my-s3 / my-webdav / my-local')" /></div>
                <div class="f1"><label>{{ it('类型') }}</label>
                  <NSelect v-model:value="t.type" :options="[
                    { label: it('本地目录 (local)'), value: 'local' },
                    { label: 'WebDAV', value: 'webdav' },
                    { label: it('S3 兼容'), value: 's3' },
                  ]" /></div>
                <div class="f0" style="display:flex;flex-direction:row;align-items:flex-end;padding-bottom:6px;gap:6px">
                  <NButton size="small" :loading="probeSaving" @click="testTarget(i)">{{ it('测试') }}</NButton>
                  <NButton size="small" quaternary type="error" @click="removeTarget(i)">{{ it('删除') }}</NButton></div>
              </div>
              <div v-if="t.type === 'local'" class="frow">
                <div class="f1"><label>{{ it('目录（留空 = backups）') }}</label>
                  <NInput v-model:value="t.dir" /></div>
              </div>
              <div v-else-if="t.type === 'webdav'" class="frow">
                <div class="f2"><label>{{ it('WebDAV 目录 URL') }}</label>
                  <NInput v-model:value="t.url" placeholder="https://dav.example.com/orcsy/" /></div>
                <div class="f1"><label>{{ it('用户名（留空 = 匿名）') }}</label>
                  <NInput v-model:value="t.username" /></div>
                <div class="f1"><label>{{ it('密码（留空 = 保持不变）') }}</label>
                  <NInput v-model:value="t.password" type="password" show-password-on="click"
                          :placeholder="t.password_masked ? tFmt('已配置：{p0}（留空保持不变）', { p0: t.password_masked }) : ''" /></div>
              </div>
              <template v-else>
                <div class="frow">
                  <div class="f2"><label>{{ it('Endpoint（空 = AWS）') }}</label>
                    <NInput v-model:value="t.endpoint" placeholder="https://s3.example.com" /></div>
                  <div class="f1"><label>{{ it('Bucket') }}</label>
                    <NInput v-model:value="t.bucket" /></div>
                  <div class="f1"><label>{{ it('Region') }}</label>
                    <NInput v-model:value="t.region" placeholder="us-east-1" /></div>
                </div>
                <div class="frow">
                  <div class="f1"><label>{{ it('Access Key（留空 = 保持不变）') }}</label>
                    <NInput v-model:value="t.access_key"
                            :placeholder="t.access_key_masked ? tFmt('已配置：{p0}（留空保持不变）', { p0: t.access_key_masked }) : ''" /></div>
                  <div class="f1"><label>{{ it('Secret Key（留空 = 保持不变）') }}</label>
                    <NInput v-model:value="t.secret_key" type="password" show-password-on="click"
                            :placeholder="t.secret_key_masked ? tFmt('已配置：{p0}（留空保持不变）', { p0: t.secret_key_masked }) : ''" /></div>
                  <div class="f1"><label>{{ it('Session Token（可选）') }}</label>
                    <NInput v-model:value="t.session_token"
                            :placeholder="t.session_token_masked ? tFmt('已配置：{p0}（留空保持不变）', { p0: t.session_token_masked }) : ''" /></div>
                </div>
              </template>
            </div>
            <div class="sfoot">
              <NButton size="small" @click="addTarget">{{ it('添加目标') }}</NButton>
            </div>
          </NCard>

          <NCard size="small" class="scard" style="margin-top:12px">
            <template #header><i class="ms">backup</i> {{ it('配置备份 & 项目归档') }}</template>
            <div class="frow">
              <div class="f1">
                <label class="checkline"><NSwitch v-model:value="backupDraft.backup_enabled" />
                  {{ it('启用配置备份') }}</label>
                <label>{{ it('备份目标') }}</label>
                <NSelect v-model:value="backupDraft.backup_target" :options="targetOptions" />
                <label style="margin-top:8px">{{ it('保留份数') }}</label>
                <NInputNumber v-model:value="backupDraft.backup_keep" :min="1" :max="100" />
                <label class="checkline" style="margin-top:8px">
                  <NSwitch v-model:value="backupDraft.backup_schedule_enabled" />
                  {{ it('定时自动备份') }}</label>
                <template v-if="backupDraft.backup_schedule_enabled">
                  <div style="display:flex;gap:8px">
                    <div style="flex:1;display:flex;flex-direction:column;gap:4px">
                      <label>{{ it('间隔数值') }}</label>
                      <NInputNumber v-model:value="backupDraft.backup_schedule_interval" :min="1" :max="1000" style="width:100%" />
                    </div>
                    <div style="flex:1;display:flex;flex-direction:column;gap:4px">
                      <label>{{ it('间隔单位') }}</label>
                      <NSelect v-model:value="backupDraft.backup_schedule_unit" :options="[
                        { label: it('小时'), value: 'hours' },
                        { label: it('天'), value: 'days' },
                        { label: it('周'), value: 'weeks' },
                        { label: it('月'), value: 'months' },
                      ]" style="width:100%" />
                    </div>
                  </div>
                </template>
              </div>
              <div class="f1">
                <label class="checkline"><NSwitch v-model:value="backupDraft.archive_enabled" />
                  {{ it('启用项目归档') }}</label>
                <label>{{ it('归档目标') }}</label>
                <NSelect v-model:value="backupDraft.archive_target" :options="targetOptions" />
                <label class="checkline" style="margin-top:8px">
                  <NSwitch v-model:value="backupDraft.archive_include_runs" />
                  {{ it('附带 runs 运行台账') }}</label>
                <label>{{ it('保留份数') }}</label>
                <NInputNumber v-model:value="backupDraft.archive_keep" :min="1" :max="100" />
              </div>
            </div>
            <div class="sfoot">
              <NButton type="primary" :loading="backupSaving" @click="saveBackup">{{ it('保存备份与归档设置') }}</NButton>
              <NButton :loading="backupNowSaving" @click="backupNow">{{ it('立即备份') }}</NButton>
              <NSelect v-model:value="archiveProject" :options="archiveProjectOptions"
                       style="width:200px" :placeholder="it('选择要归档的项目')" />
              <NButton :loading="archiveNowSaving" @click="archiveNow">{{ it('立即归档') }}</NButton>
            </div>
          </NCard>
        </div>
</template>
