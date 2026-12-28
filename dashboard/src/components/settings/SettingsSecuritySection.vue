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
        <div v-if="store.state && settingsSection === 'masking'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">security</i> {{ it('数据脱敏') }}</template>
      <label class="checkline">
        <NSwitch v-model:value="maskingDraft.enabled" />
        {{ it('启用脱敏') }}
        <span class="hint">{{ it('发送模型厂商前在本地掩除密码/密钥等敏感信息（高置信规则：sk-/ghp_/glpat-/AKIA/AIza/xox-/JWT/PEM 私钥块/Bearer/URL token 参数/连接串密码段）。处理只在内存中进行，不写磁盘、不进日志；模型写回的占位符在落盘前自动还原原文，任务结束即清除映射。') }}</span>
      </label>
      <div v-show="settingsExpertOpen" class="expert-zone">
        <label class="checkline">
          <NSwitch v-model:value="maskingDraft.enhanced_rules" />
          {{ it('键值对增强规则') }}
          <span class="hint">{{ it('掩除 api_key=xxx、"password": "xxx" 等键值对的值（键保留）。覆盖面广但误伤面也大——文档示例、测试夹具里的假密钥同样会被替换，模型将读到占位符而非原文，默认关闭，确认工作区无此类内容再开启。') }}</span>
        </label>
        <div class="frow">
          <div class="f1">
            <label>{{ it('自定义脱敏正则（每行一条，整段匹配替换；≤20 条、每条 ≤500 字符）') }}</label>
            <NInput v-model:value="maskingDraft.patternsText" type="textarea"
                    :autosize="{ minRows: 3, maxRows: 8 }"
                    :placeholder="it('例：PROJECT_SECRET_[A-Za-z0-9]{16,}')" />
          </div>
        </div>
      </div>
      <div class="sfoot"><NButton type="primary" :loading="maskingSaving" @click="saveMasking">{{ it('保存脱敏设置') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="store.state && settingsSection === 'providers'">
          <NCard size="small" class="scard">
            <template #header>
              <div style="display:flex; align-items:center; gap:10px; flex:1; justify-content:space-between; flex-wrap:wrap;">
                <span><i class="ms">key</i> {{ it('审批 Provider') }}</span>
                <div style="display:flex; align-items:center; gap:8px;">
                  <ProviderPermissionHelp />
                  <NButton size="small" type="primary" @click="openProvider()">{{ it('+ 添加 Provider') }}</NButton>
                </div>
              </div>
            </template>
            <div class="hint">{{ it('配置 GitLab / GitHub / 飞书 / 钉钉等外部审批 Provider；密钥保存后只显示掩码。') }}</div>
            <div v-for="p in providerRows" :key="p.name"
                 style="display:flex; align-items:center; justify-content:space-between; gap:10px; padding:9px 0; border-bottom:1px solid var(--line);">
              <div style="min-width:0;">
                <b>{{ p.name }}</b>
                <NTag size="small" style="margin-left:8px;">{{ p.type }}</NTag>
                <span class="hint" style="margin-left:8px;">{{ providerSummary(p) }}</span>
              </div>
              <div class="btnrow">
                <NButton size="tiny" @click="openProvider(p.name)">{{ it('编辑') }}</NButton>
                <NButton size="tiny" quaternary type="error" @click="deleteProvider(p.name)">{{ it('删除') }}</NButton>
              </div>
            </div>
            <div v-if="!providerRows.length" class="hint" style="margin-top:8px;">{{ it('尚未配置 Provider') }}</div>
            <div class="hint" style="margin-top:10px;">
              {{ it('审批人 email ↔ Provider 身份映射与 quorum 策略在「风险审批」分区配置。') }}
            </div>
          </NCard>

          <NModal v-model:show="providerModal" preset="card" style="width:640px; max-width:94vw;"
                  :title="providerEditing ? it('编辑 Provider') : it('添加 Provider')">
            <div class="frow">
              <div class="f1"><label>{{ it('名称') }}</label>
                <NInput v-model:value="providerDraft.name" :disabled="!!providerEditing" placeholder="gitlab-test" /></div>
              <div class="f1"><label>{{ it('类型') }}</label>
                <NSelect v-model:value="providerDraft.type" :options="providerTypeOptions" :disabled="!!providerEditing" /></div>
            </div>
            <div class="frow" v-if="providerDraft.type !== 'fake'">
              <div class="f1"><label>Base URL（{{ it('可选') }}）</label>
                <NInput v-model:value="providerDraft.base_url" :placeholder="providerBasePlaceholder" /></div>
              <div class="f1"><label>{{ it('请求超时（秒）') }}</label>
                <NInputNumber v-model:value="providerDraft.timeout_seconds" :min="1" :max="60" /></div>
            </div>
            <template v-if="providerDraft.type === 'gitlab'">
              <div class="frow">
                <div class="f1"><label>Project ID / path</label>
                  <NInput v-model:value="providerDraft.project_id" placeholder="group/project 或数字 ID" /></div>
                <div class="f1"><label>Access Token</label>
                  <NInput v-model:value="providerDraft.token" type="password" show-password-on="click"
                          :placeholder="providerSecretPlaceholder('token')" /></div>
              </div>
            </template>
            <template v-if="providerDraft.type === 'github'">
              <div class="frow">
                <div class="f1"><label>Repository</label>
                  <NInput v-model:value="providerDraft.repo" placeholder="owner/name" /></div>
                <div class="f1"><label>Access Token</label>
                  <NInput v-model:value="providerDraft.token" type="password" show-password-on="click"
                          :placeholder="providerSecretPlaceholder('token')" /></div>
              </div>
            </template>
            <template v-if="providerDraft.type === 'feishu'">
              <div class="frow">
                <div class="f1"><label>App ID</label><NInput v-model:value="providerDraft.app_id" /></div>
                <div class="f1"><label>App Secret</label>
                  <NInput v-model:value="providerDraft.app_secret" type="password" show-password-on="click"
                          :placeholder="providerSecretPlaceholder('app_secret')" /></div>
              </div>
              <div class="frow">
                <div class="f1"><label>Approval Code</label><NInput v-model:value="providerDraft.approval_code" /></div>
                <div class="f1"><label>Originator user_id</label><NInput v-model:value="providerDraft.originator_user_id" /></div>
              </div>
              <div class="frow">
                <div class="f1"><label>Form widget ID（{{ it('可选') }}）</label><NInput v-model:value="providerDraft.form_widget_id" /></div>
              </div>
            </template>
            <template v-if="providerDraft.type === 'dingtalk'">
              <div class="frow">
                <div class="f1"><label>AppKey</label><NInput v-model:value="providerDraft.app_key" /></div>
                <div class="f1"><label>AppSecret</label>
                  <NInput v-model:value="providerDraft.app_secret" type="password" show-password-on="click"
                          :placeholder="providerSecretPlaceholder('app_secret')" /></div>
              </div>
              <div class="frow">
                <div class="f1"><label>Process Code</label><NInput v-model:value="providerDraft.process_code" placeholder="PROC-..." /></div>
                <div class="f1"><label>Originator user_id</label><NInput v-model:value="providerDraft.originator_user_id" /></div>
              </div>
              <div class="frow">
                <div class="f1"><label>Dept ID</label><NInputNumber v-model:value="providerDraft.dept_id" :min="1" /></div>
              </div>
              <label>{{ it('钉钉表单值（JSON 数组，按控件 label）') }}</label>
              <NInput v-model:value="providerDraft.form_component_values" type="textarea"
                      :autosize="{ minRows: 3, maxRows: 8 }"
                      placeholder='[{"name":"单行输入框","value":"Orcsy 风险审批"}]' />
            </template>
            <div class="frow">
              <div class="f1"><label>Callback Secret（{{ it('可选') }}）</label>
                <NInput v-model:value="providerDraft.callback_secret" type="password" show-password-on="click"
                        :placeholder="providerSecretPlaceholder('callback_secret')" /></div>
              <div class="f1"><label>{{ it('校验 TLS 证书') }}</label>
                <NSwitch v-model:value="providerDraft.verify_tls" /></div>
            </div>
            <div class="hint">{{ it('密钥留空表示保持原值；新增 Provider 时必填。') }}</div>
            <template #footer>
              <div style="display:flex; justify-content:flex-end; gap:8px;">
                <NButton @click="providerModal = false">{{ it('取消') }}</NButton>
                <NButton type="primary" :loading="providerSaving" @click="saveProvider">{{ it('保存 Provider') }}</NButton>
              </div>
            </template>
          </NModal>
        </div>
        <div v-if="store.state && settingsSection === 'risk'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">verified_user</i> {{ it('风险审批（合入前）') }}
              <ProviderHelp /></template>
            <label class="checkline">
              <NSwitch v-model:value="riskDraft.enabled" />
              {{ it('启用合入前风险审批') }}
              <span class="hint">{{ it('Phase 1 为单机单审批人；Phase 2 的 quorum 会签需配置外部 Provider（已支持 GitLab/GitHub/飞书/钉钉）。') }}</span>
            </label>
            <div class="hint">
              {{ it('建议同时设置看板登录密码；无密码看板只能防误操作，不能防本机恶意程序冒充审批。') }}
            </div>
            <div class="frow">
              <div class="f1"><label>{{ it('低风险策略') }}</label>
                <NSelect v-model:value="riskDraft.low" :options="riskPolicyOptions" /></div>
              <div class="f1"><label>{{ it('中风险策略') }}</label>
                <NSelect v-model:value="riskDraft.medium" :options="riskPolicyOptions" /></div>
              <div class="f1"><label>{{ it('高风险策略') }}</label>
                <NSelect v-model:value="riskDraft.high" :options="riskPolicyOptionsFull" /></div>
            </div>
            <div v-show="settingsExpertOpen" class="expert-zone">
            <div class="frow">
              <div class="f1"><label>{{ it('外部审批 Provider（quorum 用）') }}</label>
                <NSelect :value="riskDraft.provider || null"
                         :options="riskProviderOptions" clearable
                         :placeholder="it('未配置（先在「审批 Provider」里添加）')"
                         @update:value="(v: string | null) => { riskDraft.provider = v || '' }" />
                <div class="hint">{{ it('Provider 凭据在「审批 Provider」分区配置；这里选择名称。') }}</div>
              </div>
              <div class="f1"><label>{{ it('高风险会签人数（quorum）') }}</label>
                <NInputNumber v-model:value="riskDraft.quorum_high" :min="2" :max="20" /></div>
            </div>
            <div class="frow">
              <div class="f1"><label>{{ it('允许审批的 email（每行一个）') }}</label>
                <NInput v-model:value="riskDraft.allowed_text" type="textarea"
                        :autosize="{ minRows: 2, maxRows: 5 }"
                        :placeholder="it('alice@example.com')" /></div>
              <div class="f1"><label>{{ it('轮询间隔（秒，5~300）') }}</label>
                <NInputNumber v-model:value="riskDraft.poll_interval" :min="5" :max="300" /></div>
            </div>
            <label>{{ it('回调地址 callback_url（空 = 仅轮询）') }}</label>
            <div class="frow">
              <div class="f2"><NInput v-model:value="riskDraft.callback_url"
                                      placeholder="https://<domain>/api/risk-approval/callback/{provider}" /></div>
              <div class="f0"><NButton @click="useCurrentDomain">{{ it('使用当前访问域名') }}</NButton></div>
            </div>
            <div style="margin-top:10px; display:flex; justify-content:space-between; align-items:center;">
              <label style="margin:0">{{ it('审批人 email ↔ Provider 身份') }}</label>
              <NButton size="tiny" quaternary type="primary" @click="addRiskApprover">
                {{ it('+ 添加审批人') }}
              </NButton>
            </div>
            <div v-for="(a, ai) in riskApprovers" :key="ai"
                 style="display:flex; gap:6px; align-items:center; margin-bottom:6px; flex-wrap:wrap;">
              <NInput v-model:value="a.email" size="small" :placeholder="it('email')" style="width:200px" />
              <NInput v-model:value="a.gitlab" size="small" placeholder="GitLab username" style="width:140px" />
              <NInput v-model:value="a.github" size="small" placeholder="GitHub login" style="width:140px" />
              <NInput v-model:value="a.feishu" size="small" placeholder="Feishu user_id" style="width:140px" />
              <NInput v-model:value="a.dingtalk" size="small" placeholder="DingTalk user_id" style="width:140px" />
              <NButton size="tiny" quaternary type="error" @click="removeRiskApprover(ai)">{{ it('删除') }}</NButton>
            </div>
            <div class="hint">
              {{ it('email 是 quorum 计数唯一口径；未登记用户的批准/拒绝不会计入。') }}
            </div>
            <div class="frow">
              <div class="f1"><label>{{ it('审批等待上限（分钟，超时阻断）') }}</label>
                <NInputNumber v-model:value="riskDraft.timeout_minutes" :min="1" :max="1440" /></div>
            </div>
            <label>{{ it('追加高风险路径 glob（每行一个，如 src/billing/**）') }}</label>
            <NInput v-model:value="riskDraft.extra_text" type="textarea"
                    :autosize="{ minRows: 2, maxRows: 6 }"
                    :placeholder="it('src/billing/**')" />
            <div class="hint">
              {{ it('内置高风险路径已覆盖自更新、认证、脱敏、出网、预算、存储凭据、配置迁移、依赖锁文件、构建与部署；这里只追加项目自定义路径。') }}
            </div>
            </div>
            <div class="sfoot">
              <NButton type="primary" :loading="riskSaving" @click="saveRiskApproval">
                {{ it('保存风险审批设置') }}
              </NButton>
            </div>
          </NCard>
        </div>
        <div v-if="store.state && settingsSection === 'audit'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">history</i> {{ it('审计日志') }}</template>
            <div class="frow">
              <div class="f1"><label>{{ it('动作过滤（如 task / project / auth）') }}</label>
                <NInput v-model:value="auditAction" :placeholder="it('留空 = 全部')" /></div>
              <div class="f1"><label>{{ it('操作者过滤（user / api_key / local）') }}</label>
                <NInput v-model:value="auditActor" :placeholder="it('留空 = 全部')" /></div>
              <div class="f1" style="justify-content:flex-end">
                <NButton type="primary" secondary :loading="auditLoading" @click="loadAudit">{{ it('刷新') }}</NButton>
              </div>
            </div>
            <div class="audit-list">
              <div v-for="(e, i) in auditEntries" :key="i" class="audit-row">
                <span class="audit-time">{{ (e.ts || '').slice(5, 19).replace('T', ' ') }}</span>
                <span class="audit-action">{{ e.action }}</span>
                <span class="audit-actor">{{ e.actor }}<template v-if="e.ip"> · {{ e.ip }}</template></span>
                <span class="audit-target">{{ e.target }}</span>
                <NTag size="tiny" :bordered="false"
                      :type="e.result === 'ok' ? 'success' : 'error'">{{ e.result }}</NTag>
              </div>
              <div v-if="!auditLoading && !auditEntries.length" class="hint">{{ it('暂无审计记录') }}</div>
            </div>
            <div class="hint">
              {{ it('只展示最近记录；完整日志在数据目录 `logs/audit.jsonl`。参数只记摘要，不记密码、API Key 或任务正文。') }}
            </div>
          </NCard>
        </div>
        <div v-if="store.state && settingsSection === 'egress'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">lan</i> {{ it('出网白名单') }}</template>
      <div class="frow">
        <div class="f2"><label>{{ it('模式') }}</label>
          <NSelect v-model:value="draft.egress_mode" :options="[
            { label: it('allowlist — 只允许白名单主机（默认）'), value: 'allowlist' },
            { label: it('off — 全部放行（仅排障用）'), value: 'off' },
          ]" />
        </div>
        <div class="f1"><label>{{ it('拒绝时写审计') }}</label>
          <div style="display:flex;align-items:center;gap:8px">
            <NSwitch v-model:value="draft.egress_audit" />
            <span class="hint">logs/audit.jsonl · action=egress.deny</span>
          </div>
        </div>
      </div>
      <div v-show="settingsExpertOpen" class="expert-zone">
        <div class="frow">
          <div class="f1"><label>{{ it('额外放行主机（extra_hosts）') }}</label>
            <NDynamicTags v-model:value="draft.egress_extra" :max="30"
                          :placeholder="it('api.example.com（可带 :端口；*.example.com 含子域）')" />
            <div class="hint tool-foot">
              {{ it('模型 / Issue / 镜像 / 更新源主机按各自配置自动放行，无需在此重复；') }}
              {{ it('网页抓取要访问的文档站需在此添加。回环地址始终放行；Agent 子进程') }}
              {{ it('（npm / pip / git）的出网不在应用层拦截范围。') }}
            </div>
          </div>
        </div>
      </div>
      <div class="hint tool-foot">
        {{ it('已推导白名单') }}（{{ (egressStatus?.derived_hosts || []).length }} {{ it('个') }}）：
        {{ (egressStatus?.derived_hosts || []).join('、') || it('（无）') }}
      </div>
      <div v-if="egressStatus" class="hint tool-foot">
        {{ it('运行计数：放行') }} {{ egressStatus.allowed }} {{ it('次 / 拒绝') }} {{ egressStatus.denied }} {{ it('次') }}
        <template v-if="egressStatus.last_denied.length">
          {{ it('；最近拒绝：') }}{{ egressStatus.last_denied.map(d => `${d.host}（${d.purpose}，${d.ts}）`).join('；') }}
        </template>
        <template v-if="egressStatus.runtime_hosts.length">
          {{ it('；运行时放行（更新包 CDN）：') }}{{ egressStatus.runtime_hosts.map(h => h.host).join('、') }}
        </template>
      </div>
      <div class="sfoot">
        <NButton type="primary" :loading="egressSaving" @click="saveEgress">{{ it('保存出网白名单') }}</NButton>
      </div>
          </NCard>
        </div>
</template>
