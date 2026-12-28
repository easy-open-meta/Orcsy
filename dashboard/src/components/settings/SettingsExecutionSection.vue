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
        <div v-if="store.state && settingsSection === 'tools'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">handyman</i> {{ it('Agent 工具与访问权限') }}</template>
            <!-- 一级：四大核心分类 Tab -->
            <div style="margin-bottom: 14px;">
              <NTabs v-model:value="toolsTab" type="segment" size="small" class="tools-tabs">
                <NTabPane name="tools">
                  <template #tab>
                    <i class="ms">handyman</i> {{ it('Agent 工具能力') }}
                    <NTag size="tiny" round :type="toolsEnabledCount === toolsTotalCount ? 'success' : 'default'" style="margin-left: 6px;">
                      {{ toolsEnabledCount }}/{{ toolsTotalCount }}
                    </NTag>
                  </template>
                </NTabPane>
                <NTabPane name="commands">
                  <template #tab>
                    <i class="ms">terminal</i> {{ it('终端命令白名单') }}
                    <NTag size="tiny" round :type="cmdsEnabledCount === cmdsTotalCount ? 'success' : 'warning'" style="margin-left: 6px;">
                      {{ cmdsEnabledCount }}/{{ cmdsTotalCount }}
                    </NTag>
                  </template>
                </NTabPane>
                <NTabPane name="debug">
                  <template #tab>
                    <i class="ms">language</i> {{ it('本地调试与浏览器') }}
                    <NTag size="tiny" round :type="debugActiveCount > 0 ? 'info' : 'default'" style="margin-left: 6px;">
                      {{ debugActiveCount > 0 ? tFmt('{p0} 项启用', { p0: debugActiveCount }) : it('默认关闭') }}
                    </NTag>
                  </template>
                </NTabPane>
                <NTabPane name="perms"><template #tab><i class="ms">lock</i> {{ it('权限模式与环境') }}</template></NTabPane>
              </NTabs>
            </div>

            <!-- TAB 1: Agent 工具能力 (Core & Extended Tools) -->
            <div v-show="toolsTab === 'tools'" class="tab-content">
              <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px; gap:12px; flex-wrap:wrap;">
                <span class="hint">{{ it('控制 Agent 在任务中可调用的内置核心工具；关闭的工具不会下发给大模型提示词。') }}</span>
                <NInput v-model:value="toolSearch" size="small" :placeholder="it('搜索工具名称或描述...')" clearable style="width: 240px;" />
              </div>

              <div class="tool-groups-container">
                <div v-for="cat in filteredToolCategories" :key="cat.key" class="group-card">
                  <div class="group-header">
                    <div class="group-title-wrap">
                      <span class="group-icon"><i class="ms">{{ miIcon(cat.icon) || cat.icon }}</i></span>
                      <span class="group-title">{{ cat.label }}</span>
                      <span class="group-desc">{{ cat.description }}</span>
                    </div>
                    <div class="group-ops">
                      <NTag size="small" round :type="getGroupToolsCount(cat.tools).enabled === getGroupToolsCount(cat.tools).total ? 'success' : 'warning'">
                        {{ it('已启用') }} {{ getGroupToolsCount(cat.tools).enabled }} / {{ getGroupToolsCount(cat.tools).total }}
                      </NTag>
                      <NButton size="tiny" quaternary @click="toggleToolsGroup(cat.tools, true)">{{ it('全选') }}</NButton>
                      <NButton size="tiny" quaternary @click="toggleToolsGroup(cat.tools, false)">{{ it('全关') }}</NButton>
                    </div>
                  </div>
                  <div class="group-items-grid">
                    <div v-for="tk in getFilteredTools(cat.tools)" :key="tk.name" class="tool-card-item">
                      <div class="tool-card-left">
                        <NSwitch v-if="tk.name === 'finish'" size="small" :value="true" disabled />
                        <NSwitch v-else size="small" v-model:value="toolsDraft[tk.name]" />
                        <span class="tool-name">{{ tk.name }}</span>
                        <NTag size="tiny" :bordered="false" :type="getToolRiskTag(tk.name).type" class="risk-tag">
                          {{ getToolRiskTag(tk.name).label }}
                        </NTag>
                      </div>
                      <div class="tool-card-right">
                        <span class="tool-desc">{{ tk.description }}</span>
                      </div>
                    </div>
                  </div>
                </div>

                <!-- 本地调试工具引导卡片 -->
                <div class="group-card guide-card" style="background: rgba(0, 128, 255, 0.04); border: 1px dashed rgba(0, 128, 255, 0.3);">
                  <div class="group-header" style="border-bottom: none; padding: 10px 14px;">
                    <div class="group-title-wrap">
                      <span class="group-icon"><i class="ms sm">explore</i></span>
                      <span class="group-title">{{ it('本地开发服务与浏览器自动化扩展') }}</span>
                      <span class="group-desc">{{ it('包含 dev_server_* 服务管理（3工具）、http_request 接口调试（1工具）与 Chromium 浏览器自动化（10工具）') }}</span>
                    </div>
                    <div class="group-ops">
                      <NButton size="small" type="primary" secondary @click="toolsTab = 'debug'">
                        {{ it('进入本地调试配置') }} ({{ tFmt('{p0} 项启用', { p0: debugActiveCount }) }}) <i class="ms sm">arrow_forward</i>
                      </NButton>
                    </div>
                  </div>
                </div>
              </div>
              <div class="hint tool-foot" style="margin-top: 10px;">
                {{ it('* finish 为任务结束的协议工具，始终可用；各工具的「变更·需审批」与「高危·需审批」属性受「权限模式与环境」配置约束。') }}
              </div>
            </div>

            <!-- TAB 2: 终端命令白名单 (Terminal Commands Whitelist) -->
            <div v-show="toolsTab === 'commands'" class="tab-content">
              <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px; gap:12px; flex-wrap:wrap;">
                <span class="hint">
                  {{ it('按语言和技术生态细分管理默认放行的命令。关闭的命令从默认白名单移除（Agent 调 run_command 会被直接拦截）。') }}
                </span>
                <div class="cmd-actions">
                  <NButton size="tiny" secondary @click="toggleAllCommands(true)">{{ it('全部放行') }}</NButton>
                  <NButton size="tiny" secondary @click="toggleAllCommands(false)">{{ it('全部禁用') }}</NButton>
                  <NInput v-model:value="cmdSearch" size="small" class="cmd-search"
                          :placeholder="it('过滤命令（如 pytest、npm）...')" clearable />
                </div>
              </div>

              <div class="cmd-groups-container">
                <div v-for="cat in filteredCommandCategories" :key="cat.key" class="group-card">
                  <div class="group-header">
                    <div class="group-title-wrap">
                      <span class="group-icon"><i class="ms">{{ miIcon(cat.icon) || cat.icon }}</i></span>
                      <span class="group-title">{{ cat.label }}</span>
                      <span class="group-desc">{{ cat.description }}</span>
                    </div>
                    <div class="group-ops">
                      <NTag size="small" round :type="getGroupCommandsCount(cat.commands).enabled === getGroupCommandsCount(cat.commands).total ? 'success' : 'warning'">
                        {{ it('已放行') }} {{ getGroupCommandsCount(cat.commands).enabled }} / {{ getGroupCommandsCount(cat.commands).total }}
                      </NTag>
                      <NButton size="tiny" quaternary @click="toggleCommandsGroup(cat.commands, true)">{{ it('全选') }}</NButton>
                      <NButton size="tiny" quaternary @click="toggleCommandsGroup(cat.commands, false)">{{ it('全关') }}</NButton>
                    </div>
                  </div>
                  <div class="cmd-chips-grid">
                    <label v-for="c in getFilteredCommands(cat.commands)" :key="c" class="cmd-chip-card" :class="{ 'disabled-chip': commandsDraft[c] === false }">
                      <NSwitch size="small" v-model:value="commandsDraft[c]" />
                      <span class="cmd-chip-name">{{ c }}</span>
                    </label>
                  </div>
                </div>
              </div>
              <div class="hint tool-foot" style="margin-top: 10px;">
                {{ it('项目设置对话框中的「命令白名单」仍可输入指定命令列表整表替换全局默认白名单。') }}
              </div>
            </div>

            <!-- TAB 3: 本地调试与浏览器 (Local Debug & Browser) -->
            <div v-show="toolsTab === 'debug'" class="tab-content">
              <div class="dbg-switches-box">
                <div class="group-card" style="margin-bottom: 12px;">
                  <div class="group-header">
                    <div class="group-title-wrap">
                      <span class="group-icon"><i class="ms sm">rocket_launch</i></span>
                      <span class="group-title">{{ it('后台开发服务管理 (dev_server)') }}</span>
                      <span class="group-desc">{{ it('支持任务中后台常驻启动 dev server（自动端口与就绪等待），任务结束自动清理') }}</span>
                    </div>
                    <div class="group-ops">
                      <label class="checkline" style="gap:6px">
                        <span style="font-size:12px; font-weight:600">{{ it('服务组主开关：') }}</span>
                        <NSwitch size="small" v-model:value="devServerGroupEnabled" />
                      </label>
                    </div>
                  </div>
                  <div class="group-items-grid">
                    <div v-for="name in devServerTools" :key="name" class="tool-card-item">
                      <div class="tool-card-left">
                        <NSwitch size="small" v-model:value="toolsDraft[name]" />
                        <span class="tool-name">{{ name }}</span>
                        <NTag size="tiny" :bordered="false" :type="getToolRiskTag(name).type" class="risk-tag">
                          {{ getToolRiskTag(name).label }}
                        </NTag>
                      </div>
                      <div class="tool-card-right">
                        <span class="tool-desc">{{ getToolDesc(name) }}</span>
                      </div>
                    </div>
                  </div>
                </div>

                <div class="group-card" style="margin-bottom: 12px;">
                  <div class="group-header">
                    <div class="group-title-wrap">
                      <span class="group-icon"><i class="ms sm">language</i></span>
                      <span class="group-title">{{ it('本地 HTTP API 调试 (http_request)') }}</span>
                      <span class="group-desc">{{ it('支持对本地或内网开发服务发起 HTTP 请求，调试 REST/GraphQL 接口（受下方主机白名单约束）') }}</span>
                    </div>
                    <div class="group-ops">
                      <NSwitch size="small" v-model:value="toolsDraft['http_request']" />
                    </div>
                  </div>
                  <div class="tool-card-item" style="border: none;">
                    <div class="tool-card-left">
                      <span class="tool-name">http_request</span>
                      <NTag size="tiny" :bordered="false" :type="getToolRiskTag('http_request').type" class="risk-tag">
                        {{ getToolRiskTag('http_request').label }}
                      </NTag>
                    </div>
                    <div class="tool-card-right">
                      <span class="tool-desc">{{ getToolDesc('http_request') }}</span>
                    </div>
                  </div>
                </div>

                <div class="group-card" style="margin-bottom: 12px;">
                  <div class="group-header">
                    <div class="group-title-wrap">
                      <span class="group-icon"><i class="ms sm">explore</i></span>
                      <span class="group-title">{{ it('本地 Chromium 浏览器调试 (browser)') }}</span>
                      <span class="group-desc">{{ it('驱动本地 Chrome/Edge 浏览器，支持访问页面、点击输入、截图与监听控制台/网络日志') }}</span>
                    </div>
                    <div class="group-ops">
                      <label class="checkline" style="gap:6px">
                        <span style="font-size:12px; font-weight:600">{{ it('浏览器组主开关：') }}</span>
                        <NSwitch size="small" v-model:value="browserGroupEnabled" />
                      </label>
                    </div>
                  </div>
                  <div class="group-items-grid">
                    <div v-for="name in browserTools" :key="name" class="tool-card-item">
                      <div class="tool-card-left">
                        <NSwitch size="small" v-model:value="toolsDraft[name]" />
                        <span class="tool-name">{{ name }}</span>
                        <NTag size="tiny" :bordered="false" :type="getToolRiskTag(name).type" class="risk-tag">
                          {{ getToolRiskTag(name).label }}
                        </NTag>
                      </div>
                      <div class="tool-card-right">
                        <span class="tool-desc">{{ getToolDesc(name) }}</span>
                      </div>
                    </div>
                  </div>
                </div>

                <!-- 浏览器运行时与网络安全配置卡片 -->
                <div class="group-card">
                  <div class="group-header">
                    <div class="group-title-wrap">
                      <span class="group-icon"><i class="ms">settings</i></span>
                      <span class="group-title">{{ it('调试环境运行参数与安全限制') }}</span>
                      <span class="group-desc">{{ it('配置浏览器内核路径、窗口显示模式及内网穿透防护主机白名单') }}</span>
                    </div>
                  </div>
                  <div style="padding: 12px;">
                    <div class="frow">
                      <div class="f1"><label>{{ it('浏览器引擎') }}</label>
                        <NSelect v-model:value="localDebugDraft.browser" :options="[
                          { label: it('auto（优先 Chrome，无则回退 Edge）'), value: 'auto' },
                          { label: 'Google Chrome', value: 'chrome' },
                          { label: 'Microsoft Edge', value: 'edge' },
                        ]" /></div>
                      <div class="f2"><label>{{ it('自定义浏览器路径（留空则自动探测系统安装）') }}</label>
                        <NInput v-model:value="localDebugDraft.browser_executable" placeholder="C:\...\chrome.exe" /></div>
                    </div>
                    <div class="frow" style="margin-top:8px;align-items:center">
                      <label class="cmd-chip">
                        <NSwitch size="small" v-model:value="localDebugDraft.headless" />
                        <span class="cmd-name">{{ it('无头模式运行（关闭时在桌面弹出浏览器窗口，可直观围观操作）') }}</span>
                      </label>
                      <NButton size="small" :loading="testingBrowser" @click="onTestBrowser">{{ it('测试浏览器探测') }}</NButton>
                    </div>
                    <div class="frow" style="margin-top:10px">
                      <div class="f2">
                        <label>{{ it('允许访问的主机白名单（每行一个，限制未经授权的内网访问；默认仅允许回环地址）') }}</label>
                        <NInput v-model:value="localDebugDraft.hosts_text" type="textarea" :rows="3"
                                placeholder="localhost&#10;127.0.0.1&#10;::1" />
                      </div>
                      <div class="f1">
                        <label>{{ it('导航超时 / 服务就绪超时（秒）') }}</label>
                        <div style="display:flex;gap:8px">
                          <NInputNumber v-model:value="localDebugDraft.navigation_timeout_seconds" :min="5" :max="300" :placeholder="it('导航')" />
                          <NInputNumber v-model:value="localDebugDraft.service_ready_timeout_seconds" :min="5" :max="600" :placeholder="it('就绪')" />
                        </div>
                      </div>
                    </div>
                    <div class="hint tool-foot" style="margin-top:8px; margin-bottom:0">
                      {{ it('浏览器顶层导航与 http_request 仅放行上述白名单主机；云元数据等敏感网段强制拦截；项目级设置可额外追加局域网测试机。') }}
                    </div>
                  </div>
                </div>
              </div>
            </div>

            <!-- TAB 4: 权限模式与环境 (Permissions & Environment) -->
            <div v-show="toolsTab === 'perms'" class="tab-content">
              <div class="group-card" style="margin-bottom: 12px; padding: 12px;">
                <div style="font-size: 13px; font-weight: 600; margin-bottom: 8px; color: var(--text);">
                  <i class="ms sm">security</i> {{ it('敏感操作访问权限模式') }}
                </div>
                <div class="frow">
                  <div class="f2"><label>{{ it('访问权限模式（敏感操作是否挂起等待看板批准）') }}</label>
                    <NSelect v-model:value="permDraft.mode" :options="permOptions" /></div>
                  <div class="f1"><label>{{ it('审批超时（分钟，1~1440，无人响应自动拒绝）') }}</label>
                    <NInputNumber v-model:value="permDraft.timeout_minutes" :min="1" :max="1440" /></div>
                </div>
                <div class="hint pwd-hint" style="margin-top: 6px;">
                  {{ it('询问模式会暂停当前操作并显示「待审批」入口：批准后执行该操作，拒绝后将拒绝结果交给 Agent 处理；可在项目设置中单独覆盖此模式。') }}
                </div>
              </div>

              <div class="group-card" style="margin-bottom: 12px; padding: 12px;">
                <div style="font-size: 13px; font-weight: 600; margin-bottom: 8px; color: var(--text);">
                  <i class="ms sm">gpp_maybe</i> {{ it('操作级风险分级') }}
                </div>
                <label class="checkline stack" style="margin: 0; padding: 0; border: none; background: none;">
                  <div style="display:flex;align-items:center;gap:8px">
                    <NSwitch v-model:value="opRiskDraft.enabled" />
                    <span style="font-weight: 600; font-size: 13px; color: var(--text);">{{ it('启用操作级风险策略') }}</span>
                  </div>
                  <span class="hint" style="margin-top: 6px;">{{ it('把工具调用/命令分为六档风险并按 allow / ask / deny 决策；deny 优先于任何 allow，full_access 也不绕过。commit/merge 默认询问、deploy 默认拒绝。') }}</span>
                </label>
                <template v-if="opRiskDraft.enabled">
                  <div style="display:flex; flex-wrap:wrap; gap:10px; margin-top:10px">
                    <div v-for="r in opRiskLabels" :key="r.key" style="min-width:170px; flex:1">
                      <label>{{ it(r.label) }}</label>
                      <NSelect v-model:value="opRiskDraft.rules[r.key]" size="small" :options="opRiskOptions" />
                    </div>
                  </div>
                  <label style="font-size:12px;color:var(--dim);margin-top:10px;display:block">{{ it('额外拒绝的 glob（每行一个，对完整命令字符串匹配）') }}</label>
                  <NInput v-model:value="opRiskDraft.deny_patterns" type="textarea" :rows="2"
                          placeholder="git push --force*" />
                </template>
              </div>

              <div v-show="settingsExpertOpen" class="expert-zone">
                <div class="group-card" style="margin-bottom: 12px; padding: 12px;">
                  <div style="font-size: 13px; font-weight: 600; margin-bottom: 8px; color: var(--text);">
                    <i class="ms sm">shield</i> {{ it('高级执行：沙箱 / 代码图谱 / 重规划') }}
                  </div>
                  <div class="hint" :style="{ marginBottom: '8px', color: runnerHealth?.configured && runnerHealth.available === false ? '#d03050' : '' }">
                    <i class="ms sm">dns</i> {{ tFmt('命令/LSP Runner：{p0}', { p0: runnerHealthLabel }) }}
                  </div>
                  <div v-if="runnerHealth?.configured" class="hint" :style="{ marginBottom: '8px', color: runnerHealth.app_side_exec === 'allowed' ? '#d03050' : '' }">
                    <i class="ms sm">gpp_maybe</i> {{ tFmt('App 侧执行：{p0}', { p0: appSideExecLabel }) }}
                  </div>
                  <label class="checkline stack" style="margin: 0; padding: 0; border: none; background: none;">
                    <div style="display:flex;align-items:center;gap:8px">
                      <NSwitch v-model:value="execSandboxDraft.enabled" />
                      <span style="font-weight: 600; font-size: 13px; color: var(--text);">{{ it('最小权限执行层') }}</span>
                    </div>
                    <span class="hint" style="margin-top: 6px;">{{ it('净化 Agent run_command 的敏感环境变量（KEY/TOKEN/SECRET/PASSWORD 等），可配置命令前缀套 bwrap/firejail 等外部沙箱。Windows 未配前缀时仅做环境净化，不宣称完全沙箱。') }}</span>
                  </label>
                  <template v-if="execSandboxDraft.enabled">
                    <div class="frow" style="margin-top: 8px;">
                      <div class="f1"><label>{{ it('保留的环境变量（每行一个，支持 * 通配）') }}</label>
                        <NInput v-model:value="execSandboxDraft.env_allow" type="textarea" :rows="2"
                                placeholder="ORCSY_*" /></div>
                      <div class="f1"><label>{{ it('命令前缀（空格分隔，如 bwrap --dev-bind / / --）') }}</label>
                        <NInput v-model:value="execSandboxDraft.command_prefix" type="textarea" :rows="2"
                                placeholder="bwrap --dev-bind / / --" /></div>
                    </div>
                    <label class="checkline" style="margin-top: 6px;">
                      <NSwitch v-model:value="execSandboxDraft.scrub_env" />
                      <span>{{ it('净化敏感环境变量（关闭则只套命令前缀）') }}</span>
                    </label>

                    <div style="border-top: 1px solid var(--line); margin: 12px 0 8px;"></div>
                    <label class="checkline stack" style="margin: 0;">
                      <div style="display:flex;align-items:center;gap:8px">
                        <NSwitch v-model:value="execSandboxDraft.win_enabled" />
                        <span style="font-weight: 600; font-size: 13px; color: var(--text);">{{ it('Windows 原生沙箱（SEC-06）') }}</span>
                      </div>
                      <span class="hint" style="margin-top: 6px;">{{ it('仅在 Windows 原生、未配置 Runner 时生效；Runner 优先。两种隔离身份：AppContainer SID 或低权限本地用户（每 run 重置随机密码）；默认无网络，不能读取当前用户凭据库/AppData（除非显式授权）；无法启用时 fail closed，不会静默回退为同用户执行。通常需要以管理员运行 Orcsy。') }}</span>
                    </label>
                    <template v-if="execSandboxDraft.win_enabled">
                      <div class="frow" style="margin-top: 8px;">
                        <div class="f1"><label>{{ it('隔离身份') }}</label>
                          <NSelect v-model:value="execSandboxDraft.win_mode" size="small" :options="[
                            { label: it('AppContainer'), value: 'appcontainer' },
                            { label: it('低权限本地用户'), value: 'localuser' },
                          ]" /></div>
                        <div class="f1"><label>{{ it('网络策略') }}</label>
                          <NSelect v-model:value="execSandboxDraft.win_network_mode" size="small" :options="[
                            { label: it('无网络（默认）'), value: 'off' },
                            { label: it('完全放行'), value: 'full' },
                            { label: it('域名/端口白名单'), value: 'allowlist' },
                          ]" /></div>
                      </div>
                      <div class="frow" style="margin-top: 8px;">
                        <div class="f1"><label>{{ it('AppContainer profile 名') }}</label>
                          <NInput v-model:value="execSandboxDraft.win_profile" placeholder="OrcsySandbox" /></div>
                        <div class="f1" v-if="execSandboxDraft.win_mode === 'localuser'"><label>{{ it('低权限本地用户名') }}</label>
                          <NInput v-model:value="execSandboxDraft.win_localuser_name" placeholder="OrcsySandboxUser" /></div>
                      </div>
                      <div class="frow" style="margin-top: 8px;">
                        <div class="f1"><label>{{ it('工具链额外授权目录（每行一个，Read+Execute）') }}</label>
                          <NInput v-model:value="execSandboxDraft.win_grant_paths" type="textarea" :rows="2"
                                  placeholder="C:\Python312" /></div>
                      </div>
                      <div v-if="execSandboxDraft.win_network_mode === 'allowlist'" class="frow" style="margin-top: 8px;">
                        <div class="f1"><label>{{ it('网络白名单（每行 host[:port]，host 支持域名/IP/CIDR）') }}</label>
                          <NInput v-model:value="execSandboxDraft.win_network_allow" type="textarea" :rows="3"
                                  placeholder="pypi.org:443&#10;127.0.0.1:8000" />
                          <span class="hint">{{ it('域名在命令启动时由宿主解析一次；沙箱内自行 DNS 查询需另放行 DNS 服务器:53。回环连接同样受控，本机服务需显式放行 127.0.0.1:port。') }}</span></div>
                      </div>
                      <div class="frow" style="margin-top: 8px;">
                        <div class="f1"><label>{{ it('单进程内存上限（MB，0 = 不限制）') }}</label>
                          <NInputNumber v-model:value="execSandboxDraft.win_job_memory_mb" :min="0" :max="262144" /></div>
                        <div class="f1"><label>{{ it('活动进程数上限（0 = 不限制）') }}</label>
                          <NInputNumber v-model:value="execSandboxDraft.win_job_process_limit" :min="0" :max="10000" /></div>
                      </div>
                      <label class="checkline" style="margin-top: 6px;">
                        <NSwitch v-model:value="execSandboxDraft.win_grant_acl" />
                        <span>{{ it('自动给项目目录授予 Modify（关闭则需自行预授权）') }}</span>
                      </label>
                      <div style="margin-top: 10px;">
                        <NButton size="small" type="warning" ghost @click="cleanupWindowsSandbox">{{ it('清理沙箱痕迹') }}</NButton>
                      </div>
                    </template>
                  </template>

                  <div style="border-top: 1px solid var(--line); margin: 10px 0;"></div>
                  <label class="checkline stack" style="margin: 0; padding: 0; border: none; background: none;">
                    <div style="display:flex;align-items:center;gap:8px">
                      <NSwitch v-model:value="codeGraphDraft.enabled" />
                      <span style="font-weight: 600; font-size: 13px; color: var(--text);">{{ it('代码图谱') }}</span>
                    </div>
                    <span class="hint" style="margin-top: 6px;">{{ it('为代码任务建立文件/符号/导入索引，Agent 用 code_map 先锁定候选文件再读取，降低上下文成本。索引只读、可重建。') }}</span>
                  </label>
                  <div v-if="codeGraphDraft.enabled" class="frow" style="margin-top: 8px;">
                    <div class="f1"><label>{{ it('最多索引文件数（100~50000）') }}</label>
                      <NInputNumber v-model:value="codeGraphDraft.max_files" :min="100" :max="50000" /></div>
                    <div class="f1"><label>{{ it('单文件大小上限（KB，64~4096）') }}</label>
                      <NInputNumber v-model:value="codeGraphDraft.max_file_kb" :min="64" :max="4096" /></div>
                  </div>

                  <div style="border-top: 1px solid var(--line); margin: 10px 0;"></div>
                  <label class="checkline stack" style="margin: 0; padding: 0; border: none; background: none;">
                    <div style="display:flex;align-items:center;gap:8px">
                      <NSwitch v-model:value="lspDraft.enabled" />
                      <span style="font-weight: 600; font-size: 13px; color: var(--text);">{{ it('LSP 语义层') }}</span>
                    </div>
                    <span class="hint" style="margin-top: 6px;">{{ it('通过 multilspy 提供 definition / references / document_symbols / workspace_symbols；需安装对应语言服务器。默认关闭，建议只在可信项目启用。') }}</span>
                  </label>
                  <div v-if="lspDraft.enabled" class="frow" style="margin-top: 8px;">
                    <div class="f1"><label>{{ it('启用语言') }}</label>
                      <NSelect v-model:value="lspDraft.languages" multiple size="small"
                               :options="lspLanguageOptions" /></div>
                    <div class="f1"><label>{{ it('启动/查询超时（秒）') }}</label>
                      <NInputNumber v-model:value="lspDraft.timeout_seconds" :min="5" :max="300" /></div>
                    <div class="f1"><label>{{ it('单次最多结果') }}</label>
                      <NInputNumber v-model:value="lspDraft.max_results" :min="1" :max="500" /></div>
                  </div>
                  <div style="border-top: 1px solid var(--line); margin: 10px 0;"></div>
                  <label class="checkline stack" style="margin: 0; padding: 0; border: none; background: none;">
                    <div style="display:flex;align-items:center;gap:8px">
                      <NSwitch v-model:value="replanDraft.enabled" />
                      <span style="font-weight: 600; font-size: 13px; color: var(--text);">{{ it('动态重规划') }}</span>
                    </div>
                    <span class="hint" style="margin-top: 6px;">{{ it('记录计划快照；显式失效标记、连续同类型失败或耗时超预估时创建 PM 重规划任务，并阻止下游级联失败。') }}</span>
                  </label>
                  <div v-if="replanDraft.enabled" class="frow" style="margin-top: 8px;">
                    <div class="f1"><label>{{ it('每个计划最多重规划次数（1~10）') }}</label>
                      <NInputNumber v-model:value="replanDraft.max_replans" :min="1" :max="10" /></div>
                    <div class="f1"><label>{{ it('耗时触发倍数（1.0~10.0）') }}</label>
                      <NInputNumber v-model:value="replanDraft.time_multiplier" :min="1" :max="10" :step="0.5" /></div>
                  </div>

                  <div style="border-top: 1px solid var(--line); margin: 10px 0;"></div>
                  <label class="checkline stack" style="margin: 0; padding: 0; border: none; background: none;">
                    <div style="display:flex;align-items:center;gap:8px">
                      <NSwitch v-model:value="txSandboxDraft.enabled" />
                      <span style="font-weight: 600; font-size: 13px; color: var(--text);">{{ it('任务级事务沙盒') }}</span>
                    </div>
                    <span class="hint" style="margin-top: 6px;">{{ it('仅对启用每任务 Git worktree 的代码任务生效：任务取消或执行异常时回滚 worktree 文件，并终止本次任务登记的进程、释放端口；审查/CI/质量门失败默认保留成果供返工。强隔离仍由 Runner 容器或命令前缀提供（配置了才生效），本功能只做清理，不是 OS 沙箱；数据库、外部 API 与系统其他目录的副作用不在回滚范围。') }}</span>
                  </label>
                  <div v-if="txSandboxDraft.enabled" style="margin-top: 8px;">
                    <label>{{ it('回滚触发条件') }}</label>
                    <NSelect v-model:value="txSandboxDraft.rollback_on" multiple
                             :options="txRollbackOptions"
                             :placeholder="it('选择需要自动回滚的任务结局')" />
                  </div>
                </div>

                <div class="group-card" style="margin-bottom: 12px; padding: 12px;">
                  <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom: 8px;">
                    <div style="font-size: 13px; font-weight: 600; color: var(--text);">
                      <i class="ms sm">extension</i> {{ it('外部 Harness 注册表') }}
                    </div>
                    <div style="display:flex; align-items:center; gap:6px;">
                      <NButton size="tiny" quaternary type="primary" :loading="harnessDetecting"
                               @click="detectHarnessPresets">
                        <i class="ms sm">search</i> {{ it('检测本机 CLI') }}
                      </NButton>
                      <NButton size="tiny" quaternary type="primary" @click="toggleHarnessJsonMode">
                        {{ harnessJsonMode ? it('可视化编辑') : it('JSON 编辑') }}
                      </NButton>
                    </div>
                  </div>
                  <div class="hint" style="margin-bottom: 8px;">
                    {{ it('名称 → 启动契约。executable 必须是绝对路径；output=jsonl 时终结事件需为 {"type":"result","status":"completed|blocked|error","summary":"..."}。') }}
                  </div>
                  <template v-if="!harnessJsonMode">
                    <div v-if="harnessRows.length === 0" class="hint" style="margin-bottom: 8px;">
                      {{ it('尚未注册任何 Harness。点击「添加 Harness」填写启动契约，保存后即可在项目设置里选择 external。') }}
                    </div>
                    <div v-for="(h, i) in harnessRows" :key="h.id"
                         style="border:1px solid var(--line); border-radius:6px; margin-bottom:8px; background:var(--card);">
                      <div style="display:flex; align-items:center; gap:8px; padding:8px 10px; cursor:pointer;"
                           @click="h.expanded = !h.expanded">
                        <i class="ms sm" :style="{ transform: h.expanded ? 'rotate(180deg)' : 'none', transition: 'transform .15s' }">expand_more</i>
                        <span style="font-weight:600; font-size:12.5px; white-space:nowrap;">{{ h.name.trim() || it('未命名 Harness') }}</span>
                        <span class="hint" style="flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; margin:0;">
                          {{ h.executable.trim() || it('未设置可执行文件') }}
                        </span>
                        <NTag v-if="h.reports_usage" size="tiny" round :bordered="false" type="info">usage</NTag>
                        <NButton size="tiny" quaternary type="error" @click.stop="harnessRows.splice(i, 1)">{{ it('删除') }}</NButton>
                      </div>
                      <div v-show="h.expanded" style="padding:0 10px 10px;">
                        <div class="duo">
                          <div class="f1">
                            <label>{{ it('名称（字母/数字/下划线/连字符）') }}</label>
                            <NInput v-model:value="h.name" placeholder="local-coder" />
                          </div>
                          <div class="f2">
                            <label>{{ it('可执行文件（绝对路径）') }}</label>
                            <NInput v-model:value="h.executable" placeholder="/opt/coder/bin/coder 或 D:/tools/coder.exe" />
                          </div>
                        </div>
                        <label>{{ it('参数 argv（每行一个，按顺序传给可执行文件）') }}</label>
                        <NInput v-model:value="h.argsText" type="textarea" :rows="3"
                                :placeholder="it('每行一个参数，例如：') + '\nrun\n--output\njsonl'" />
                        <div class="duo">
                          <div class="f1">
                            <label>{{ it('输入方式') }}</label>
                            <NSelect v-model:value="h.input" :options="harnessInputOptions" />
                          </div>
                          <div class="f2">
                            <label>{{ it('输出格式') }}</label>
                            <NSelect v-model:value="h.output" :options="harnessOutputOptions" />
                          </div>
                          <div class="f1">
                            <label>{{ it('超时（秒，1~86400）') }}</label>
                            <NInputNumber v-model:value="h.timeout_seconds" :min="1" :max="86400" />
                          </div>
                        </div>
                        <div class="duo">
                          <div class="f1">
                            <label>{{ it('模型身份（开启审查时必填）') }}</label>
                            <NInput v-model:value="h.model_identity" placeholder="claude-sonnet-4-5" />
                          </div>
                          <div class="f2" style="display:flex; align-items:flex-end;">
                            <label class="checkline" style="margin:0;">
                              <NSwitch size="small" v-model:value="h.reports_usage" />
                              <span style="font-size:12px">{{ it('终结事件报告可信用量（硬预算必需）') }}</span>
                            </label>
                          </div>
                        </div>
                      </div>
                    </div>
                    <div style="display:flex; justify-content:space-between; align-items:center;">
                      <NButton size="small" @click="addHarnessRow">{{ it('+ 添加 Harness') }}</NButton>
                      <NButton size="small" type="primary" :loading="harnessSaving"
                               @click="saveHarnessRegistry">{{ it('保存 Harness 注册表') }}</NButton>
                    </div>
                  </template>
                  <template v-else>
                    <NInput v-model:value="harnessDraft" type="textarea" :rows="8"
                            :placeholder="harnessExample" />
                    <div style="display:flex; justify-content:flex-end; margin-top:8px;">
                      <NButton size="small" type="primary" :loading="harnessSaving"
                               @click="saveHarnessRegistry">{{ it('保存 Harness 注册表') }}</NButton>
                    </div>
                  </template>
                </div>

                <div class="group-card" style="padding: 12px;">
                  <div style="font-size: 13px; font-weight: 600; margin-bottom: 8px; color: var(--text);">
                    <i class="ms sm">terminal</i> {{ it('Agent 子进程环境变量与 PATH 引导') }}
                  </div>
                  <label style="font-size: 12px; color: var(--dim); margin-bottom: 4px; display: block;">{{ it('自定义环境变量（代理 / 国内镜像，每行 KEY=VALUE）') }}</label>
                  <NInput v-model:value="envDraft" type="textarea" :rows="3"
                          :placeholder="it('每行一个 KEY=VALUE（也接受 KEY: VALUE），例如：') + '\nGOPROXY=https://goproxy.cn,direct\nHTTP_PROXY=http://127.0.0.1:7890'" />
                  <div class="hint tool-foot" style="margin-top: 6px;">
                    {{ it('注入 run_command 子进程：国内网络拉依赖失败时配 GOPROXY、npm registry（HTTP_PROXY）、PIP_INDEX_URL 即可；不允许覆盖 PATH/SYSTEMROOT 等系统变量。') }}
                  </div>
                  <label class="cmd-chip" style="margin-top: 6px;" :title="it('写入前备份旧值到日志，只增不删，可手动改回')">
                    <NSwitch size="small" v-model:value="pathAutofix" />
                    <span class="cmd-name">{{ it('任务启动时自动把缺失的工具目录写入用户 PATH') }}</span>
                  </label>
                  <div class="hint tool-foot" style="margin-top: 6px;">
                    {{ it('启动任务时扫描 node/npm/go/java 等常用命令：不在 PATH 的自动注入 Agent 会话并写进提示词；开启后还会把缺失目录持久写入用户 PATH。') }}
                  </div>
                </div>
              </div>

              </div>

            <!-- 统一底栏保存按钮 -->
            <div class="sfoot" style="margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--line);">
              <NButton type="primary" :loading="toolsSaving" @click="saveTools">{{ it('保存工具与权限') }}</NButton>
            </div>
          </NCard>
        </div>
        <div v-if="store.state && settingsSection === 'conc'">
          <NCard size="small" class="scard">
            <template #header>
              <div style="display:flex; align-items:center; gap:10px; flex:1; justify-content:space-between; flex-wrap:wrap;">
                <span><i class="ms">bolt</i> {{ it('子代理并发预算') }}</span>
                <div style="display:flex; align-items:center; gap:6px;">
                  <NTag size="small" round :type="subagentLiveLimit === null ? 'default' : 'info'">
                    {{ subagentLiveLimit === null ? it('尚未建立配额池') : tFmt('当前生效的并发上限 {p0}', { p0: subagentLiveLimit }) }}
                  </NTag>
                  <NTooltip trigger="hover" placement="top" :style="{ maxWidth: '320px' }">
                    <template #trigger>
                      <i class="ms sm" style="cursor:help; color: var(--dim, #8891a5); font-size:16px;" tabindex="0">help_outline</i>
                    </template>
                    {{ subagentLiveLimit === null
                      ? it('配额池在 Agent 首次发起 LLM 请求时自动创建（按 base_url + api_key + model 分池），无需手动建立。跑一轮任务后此处会显示实际生效的并发上限。')
                      : it('当前生效的并发上限——可能低于配置值（自适应降速撞 429 后会临时对半砍，成功后逐步爬回）。多个模型/密钥各有独立配额池，取最小值为瓶颈。') }}
                  </NTooltip>
                </div>
              </div>
            </template>
            <span class="hint">{{ it('限制真正打给厂商的在途请求数（与「单次最多派 4 个子代理」的熔断值无关）；厂商不公开并发上限，撞 429 自动对半降并发，成功后逐步爬回。保存后立即生效。') }}</span>
            <div style="display:flex; gap:22px; flex-wrap:wrap; align-items:flex-end; margin-top:12px; margin-bottom:14px;">
              <div class="f1" style="margin:0;">
                <label>{{ it('最大并发请求数（1~16，同一模型+密钥共享）') }}</label>
                <NInputNumber v-model:value="subagentDraft.max_parallel" :min="1" :max="16" style="width: 160px;" />
              </div>
              <div class="f1" style="margin:0;">
                <label>{{ it('按 429 / Retry-After 自适应降速（厂商不返回限流头时也有效）') }}</label>
                <NSwitch v-model:value="subagentDraft.adaptive" />
              </div>
            </div>
            <div class="sfoot"><NButton type="primary" @click="saveConc">{{ it('保存并发预算') }}</NButton></div>
          </NCard>
        </div>
        <div v-if="store.state && settingsSection === 'resilience'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">health_and_safety</i> {{ it('熔断与恢复') }}</template>
            <label class="checkline">
              <NSwitch v-model:value="draft.res_enabled" />
              {{ it('启用失败熔断（暂停项目）') }}
              <span class="hint">{{ it('连续失败或窗口失败率超阈值时，项目暂停领取新任务；正在跑的任务允许收尾。默认需要人工恢复，避免自动重启掩盖系统性故障。') }}</span>
            </label>
            <div v-show="settingsExpertOpen" class="expert-zone">
              <div class="frow">
                <div class="f1"><label>{{ it('连续失败阈值（0 = 不按此规则）') }}</label>
                  <NInputNumber v-model:value="draft.res_consec" :min="0" :max="100" /></div>
                <div class="f1"><label>{{ it('失败率统计窗口（分钟）') }}</label>
                  <NInputNumber v-model:value="draft.res_window" :min="1" :max="1440" /></div>
              </div>
              <div class="frow">
                <div class="f1"><label>{{ it('窗口失败率阈值（%，0 = 不按此规则）') }}</label>
                  <NInputNumber v-model:value="draft.res_rate_pct" :min="0" :max="100" /></div>
                <div class="f1"><label>{{ it('窗口最少样本数') }}</label>
                  <NInputNumber v-model:value="draft.res_samples" :min="1" :max="1000" /></div>
              </div>
              <label class="checkline">
                <NSwitch v-model:value="draft.res_auto" />
                {{ it('窗口结束后自动恢复') }}
                <span class="hint">{{ it('默认关闭：熔断后必须人工点「恢复」。开启后暂停满一个窗口自动恢复一次（清空旧失败记录）。') }}</span>
              </label>
            </div>
            <label style="margin-top:6px">{{ it('当前暂停的项目') }}</label>
            <div class="budget-today">
              <div v-for="p in pausedProjects" :key="p.name" class="budget-row">
                <span class="budget-name">{{ p.name }} · {{ p.health?.pause_reason || it('已暂停') }}</span>
                <NButton size="tiny" type="warning" @click="resumeProject(p.name)">{{ it('恢复') }}</NButton>
              </div>
              <div v-if="!pausedProjects.length" class="hint">{{ it('当前没有暂停的项目') }}</div>
            </div>
            <div class="sfoot"><NButton type="primary" :loading="resilienceSaving" @click="saveResilience">{{ it('保存熔断设置') }}</NButton></div>
          </NCard>
        </div>
</template>
