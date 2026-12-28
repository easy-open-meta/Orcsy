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
        <div v-if="store.state && settingsSection === 'llm'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">smart_toy</i> {{ it('大模型接入') }}</template>
      <div class="frow">
        <div class="f1"><label>{{ it('协议 provider') }}</label>
          <NSelect v-model:value="draft.provider" :options="providerOptions" /></div>
        <div class="f2"><label>{{ it('模型 model（下拉选择或输入过滤，支持自定义 id）') }}</label>
          <NSelect v-model:value="draft.model" :options="modelOptions" filterable tag
                   :placeholder="it('deepseek-chat 或获取列表后选择')" @update:value="onModelPick" /></div>
        <div class="f0"><label>&nbsp;</label>
          <div class="btnrow">
            <NButton :loading="fetching" @click="fetchModels">{{ it('获取列表') }}</NButton>
            <NButton :loading="testing" :title="it('发送一条极短对话，验证网络/密钥/模型名是否可用')" @click="testModel">{{ it('测试连接') }}</NButton>
          </div></div>
      </div>
      <div class="modelspec" v-if="selectedSpec && (selectedSpec.context_window || selectedSpec.max_output_tokens)">
        {{ it('该模型规格：上下文') }} {{ fmtTokens(selectedSpec.context_window) || it('未知') }} ·
        {{ it('最大输出') }} {{ fmtTokens(selectedSpec.max_output_tokens) || it('未知') }}（{{ it('已自动填充到下方，可手改') }}）
      </div>
      <div class="frow">
        <div class="f2"><label>{{ it('API 地址 base_url') }}</label><NInput v-model:value="draft.base_url" :placeholder="draft.provider === 'anthropic' ? 'https://api.anthropic.com（自动补 /v1）' : 'https://api.deepseek.com/v1'" /></div>
        <div class="f14"><label>API Key</label>
          <NInput v-model:value="draft.api_key" type="password"
                  :show-password-on="draft.api_key ? 'click' : undefined"
                  :placeholder="apiKeyConfigured
                    ? tFmt('已配置：{p0}（留空保持不变）', { p0: apiKeyMasked }) : 'sk-...'"
                  @update:value="apiKeyTouched = true" /></div>
      </div>
      <div class="hint" v-if="secretStore">
        {{ tFmt('凭据存储：{p0}', { p0: secretStoreLabel }) }}
        <span v-if="secretStore.backend === 'file'"> · {{ it('0600 文件降级仅避免 Key 写入 config.yaml/备份，不防同一 OS 用户读取；Docker/Linux headless 可用 ORCSY_SECRET_BACKEND=env 注入。') }}</span>
      </div>
      <div class="hint" v-if="draft.provider === 'anthropic'">
        {{ it('Anthropic 协议：直接填官方/兼容服务公布的根地址即可，程序自动补 /v1（已含 /v1 则不重复）；多数兼容服务不提供 /models 列表端点，拉取 404 时直接手填模型名即可。') }}
      </div>
      <div class="frow">
        <div class="f1"><label>{{ it('采样温度 temperature') }}</label><NInputNumber v-model:value="draft.temperature" :step="0.1" :min="0" :max="2" /></div>
        <div class="f1"><label>{{ it('最大输出 max_tokens（拉取过模型列表时，上限跟随模型上报值）') }}</label><NInputNumber v-model:value="draft.max_tokens" :step="256" :min="256" :max="selectedSpec?.max_output_tokens || 200000" /></div>
      </div>
      <div v-show="settingsExpertOpen" class="expert-zone">
        <div class="frow">
          <div class="f1"><label>{{ it('上下文窗口 max_context_tokens（上限同样跟随模型上报值）') }}</label><NInputNumber v-model:value="draft.max_context_tokens" :step="1024" :min="4096" :max="selectedSpec?.context_window || 2000000" /></div>
          <div class="f1"><label>{{ it('请求超时（秒，-1 = 不超时，挂起时可用看板「强制停止」打断）') }}</label><NInputNumber v-model:value="draft.timeout_seconds" :min="-1" :max="3600" /></div>
        </div>
        <div class="frow">
          <div class="f1"><label>{{ it('厂商故障重试次数（429/5xx/超时/网络错误，不含首次）') }}</label><NInputNumber v-model:value="draft.retry_count" :min="0" :max="19" /></div>
          <div class="f1"><label>{{ it('重试冷却时间（秒，0 = 内置指数退避；每次重试前至少等待）') }}</label><NInputNumber v-model:value="draft.retry_cooldown_seconds" :min="0" :max="3600" /></div>
        </div>
        <p class="hint" style="margin: -4px 0 10px">{{ it('厂商故障时任务保持在执行中等待重试，不会立刻标受阻；达到次数上限才按原逻辑阻断。') }}</p>
        <p class="hint" style="margin: -4px 0 10px">{{ it('请求超时设为 -1 表示不自动超时：厂商/中转卡死会一直等待，请在任务卡片点「强制停止」；建议设为 600~1800 秒并配合上面的重试。') }}</p>
        <label class="checkline" style="margin-bottom: 10px">
          <NSwitch v-model:value="draft.enable_thinking" />
          {{ it('请求侧开启模型思考') }}
          <span class="hint">{{ it('默认关闭：DeepSeek-R1 等推理模型会自动返回思考内容，无需开启。anthropic 需此项才会返回 thinking 块（默认预留一半 max_tokens，可在下方选择档位调整）；OpenAI 兼容服务按 Qwen（enable_thinking）/ GLM（thinking）约定传参，不支持的服务请勿开启。') }}</span>
        </label>
        <div class="frow" v-if="llmTierCap.supported" style="margin-bottom: 10px">
          <div class="f1">
            <label>{{ it('模型推理档位 reasoning_effort（仅支持的厂商模型显示）') }}</label>
            <NSelect v-model:value="draft.reasoning_effort" :options="tierOptions"
                     :disabled="llmTierCap.needsThinking && !draft.enable_thinking" />
            <div class="hint">{{ tierHintText(llmTierCap) }}</div>
          </div>
        </div>
        <div class="frow" style="margin-bottom: 10px">
          <div class="f1">
            <label>{{ it('工具调用协议（OpenAI 兼容协议）') }}</label>
            <NSelect v-model:value="draft.tool_protocol" :options="protocolOptions" />
            <div class="hint">{{ it('native = 原生 function calling（默认，官方/主流服务用这个）。text = 文本协议兜底：请求不带 tools，工具清单注入 system，模型在正文输出 <<TOOL_CALLS>> 标记块由程序解析执行——用于服务端工具解析器与推理输出互斥的中转（think 混入正文导致解析 400）。') }}</div>
          </div>
        </div>
        <div class="f1" style="margin-bottom: 10px">
          <label>{{ it('扩展请求体 extra_body（JSON 对象，可选；逐键合并进 chat/completions 请求，同名键覆盖内置字段）') }}</label>
          <NInput v-model:value="draft.extra_body_json" type="textarea" :autosize="{ minRows: 2, maxRows: 8 }"
                  placeholder='{"tool_choice": "required", "enable_thinking": false}' />
          <div class="hint">{{ it('中转/自建服务兼容开关。例：部分 vLLM 系中转 auto 工具选择下不返回结构化 tool_calls（或 <think> 混入正文导致解析 400），需 {"tool_choice": "required", "enable_thinking": false}。留空 = 不透传。') }}</div>
        </div>
      </div>
      <div class="sfoot">
        <NButton type="primary" @click="saveLlm">{{ it('保存模型配置') }}</NButton>
      </div>
          </NCard>
        </div>
        <div v-if="store.state && settingsSection === 'profiles'">
          <NCard size="small" class="scard">
            <template #header><i class="ms">group</i> {{ it('多模型项目小组 (Team Profiles)') }}</template>
            <div class="team-banner" style="background: rgba(91, 140, 255, 0.08); border: 1px solid rgba(91, 140, 255, 0.25); border-radius: 8px; padding: 10px 14px; margin-bottom: 14px; font-size: 12.5px; line-height: 1.6; color: var(--text);">
              <div style="font-weight: 600; color: #5b8cff; margin-bottom: 4px;"><i class="ms sm">lightbulb</i> {{ it('多模型 Agent 项目小组模式 (Team) 配置说明') }}</div>
              <div>
                {{ it('系统采用') }}<b>{{ it('「全局角色预设池 + 项目小队自由进驻」') }}</b>{{ it('的双层架构：') }}
                <ul style="margin: 4px 0 0 16px; padding: 0;">
                  <li><b>{{ it('全局层（此处）') }}</b>{{ it('：统一配置') }} <b>{{ it('项目经理 (PM)') }}</b>、<b>{{ it('系统架构师') }}</b>、<b>{{ it('后端工程师') }}</b>、<b>{{ it('前端工程师') }}</b>、<b>{{ it('测试工程师 (QA)') }}</b> {{ it('各自绑定的专属大模型（如 DeepSeek-R1、Claude 3.7、GPT-4o）与独立 API 密钥，一次配置后全系统共享；') }}</li>
                  <li><b>{{ it('项目层进驻') }}</b>{{ it('：每个项目可独立决定是否启用小组模式。在「项目」页或「看板」卡片点击') }}<b>{{ it('「设置」→「多模型 Agent 项目小组模式 (Team)」') }}</b>{{ it('即可一键勾选启用小队进驻并自由调整成员名单。') }}</li>
                </ul>
              </div>
            </div>
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px; gap:8px; flex-wrap:wrap;">
              <span class="hint">{{ it('配置不同专业职能角色的专属大模型与能力边界，进驻任意项目时可自由选用或局部微调。') }}</span>
              <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin-left:auto;">
                <NButton size="small" secondary @click="fillBuiltinProfiles">{{ it('补齐全部内置角色预设') }}</NButton>
                <NButton size="small" type="primary" secondary @click="addProfile">{{ it('+ 新建角色预设') }}</NButton>
              </div>
            </div>

            <div class="profiles-container">
              <div v-for="(prof, pid) in profilesDraft" :key="pid" class="group-card profile-card" :class="{ 'active-card': editingProfileId === pid }">
                <div class="group-header" style="cursor: pointer" @click="editingProfileId = editingProfileId === pid ? null : pid">
                  <div class="group-title-wrap" style="display:flex; align-items:center; gap:6px;">
                    <span class="group-icon"><i class="ms">{{ getRoleIcon(prof.role) }}</i></span>
                    <span class="group-title">{{ prof.name }}</span>
                    <NTag size="tiny" round type="info">{{ prof.role.toUpperCase() }}</NTag>
                    <NTag size="tiny" round :bordered="false" style="font-family:Consolas, monospace; font-size:10.5px; background:rgba(128,128,160,0.12); color:var(--dim);">ID: {{ pid }}</NTag>
                    <span class="hint" v-if="prof.llm?.model" style="display:inline-flex; align-items:center;">· {{ it('模型') }}: {{ prof.llm.model }}</span>
                    <span class="hint" v-else style="display:inline-flex; align-items:center;">{{ it('· 继承全局模型') }}</span>
                  </div>
                  <div class="group-ops" @click.stop>
                    <NButton size="tiny" secondary :loading="profileFetchingId === pid" @click="fetchProfileModelList(pid)">{{ it('获取模型列表') }}</NButton>
                    <NButton size="tiny" secondary :loading="profileTestingId === pid" @click="testProfileModel(pid)">{{ it('测试连接') }}</NButton>
                    <NButton size="tiny" quaternary type="error" @click="removeProfile(pid)">{{ it('删除') }}</NButton>
                    <span style="font-size: 12px; color: var(--dim)"><i class="ms sm">{{ editingProfileId === pid ? 'expand_less' : 'edit' }}</i> {{ editingProfileId === pid ? it('收起') : it('编辑') }}</span>
                  </div>
                </div>

                <div v-if="editingProfileId === pid" style="padding: 12px; border-top: 1px solid var(--line); background: var(--card);">
                  <div class="frow">
                    <div class="f1">
                      <label>{{ it('预设名称') }}</label>
                      <NInput v-model:value="prof.name" :placeholder="it('如 资深后端开发')" />
                    </div>
                    <div class="f1">
                      <label>{{ it('职能角色') }}</label>
                      <NSelect v-model:value="prof.role" :options="roleSelectOptions" />
                    </div>
                    <div class="f14">
                      <label>{{ it('职责简介（将展示在团队名册）') }}</label>
                      <NInput v-model:value="prof.description" :placeholder="it('负责接口与业务逻辑实现')" />
                    </div>
                  </div>

                  <div class="frow" style="margin-top: 8px">
                    <div class="f1">
                      <label>{{ it('协议 provider（留空继承全局）') }}</label>
                      <NSelect v-model:value="prof.llm.provider" :options="[
                        { label: it('继承全局'), value: '' },
                        { label: it('openai（兼容协议）'), value: 'openai' },
                        { label: 'anthropic', value: 'anthropic' },
                      ]" />
                    </div>
                    <div class="f1">
                      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:4px;">
                        <label style="margin:0">{{ it('模型名 model（留空继承全局）') }}</label>
                        <NButton size="tiny" quaternary type="primary" :loading="profileFetchingId === pid" @click="fetchProfileModelList(pid)" style="font-size:11px; padding:0 4px">{{ it('获取模型列表') }}</NButton>
                      </div>
                      <NSelect
                        v-model:value="prof.llm.model"
                        :options="profileModelOptions"
                        filterable
                        tag
                        clearable
                        :placeholder="it('留空继承全局（当前 ') + (draft.model || store.state?.llm?.model || '-') + it('）')"
                        @update:value="(v: string | null) => { prof.llm.model = v || '' }"
                      />
                    </div>
                    <div class="f14">
                      <label>{{ it('接口 base_url（留空继承全局）') }}</label>
                      <NInput v-model:value="prof.llm.base_url" placeholder="https://api.deepseek.com/v1" />
                    </div>
                  </div>

                  <div class="frow" v-if="profileTierCap(prof).supported" style="margin-top: 8px">
                    <div class="f1">
                      <label>{{ it('模型推理档位（留空继承上级）') }}</label>
                      <NSelect v-model:value="prof.llm.reasoning_effort" :options="profileTierOptions(prof)"
                               :disabled="profileTierCap(prof).needsThinking && !mainThinkingEnabled" />
                      <div class="hint">{{ tierHintText(profileTierCap(prof)) }}</div>
                    </div>
                  </div>

                  <div class="frow" style="margin-top: 8px">
                    <div class="f2">
                      <label>{{ it('API Key（留空继承全局或保持已配置密钥）') }}</label>
                      <NInput v-model:value="prof.llm.api_key" type="password"
                              :show-password-on="prof.llm.api_key ? 'click' : undefined"
                              :placeholder="prof.llm.api_key_configured ? tFmt('已配置（{p0}），留空保持', { p0: prof.llm.api_key_masked }) : 'sk-...'"
                              @update:value="profilesTouchedKeys[pid] = true" />
                    </div>
                    <div class="f1">
                      <label>{{ it('单任务轮数上限（留空用默认）') }}</label>
                      <NInputNumber v-model:value="prof.max_turns" :min="-1" :max="200" :placeholder="it('默认')" />
                    </div>
                  </div>

                  <div v-if="prof.role === 'qa'" style="margin-top: 6px;">
                    <label class="checkline">
                      <NSwitch size="small" v-model:value="prof.allow_test_scripts" />
                      <span>{{ it('允许测试工程师编写/补充自动化测试脚本（开启后允许 QA 新增测试目录脚本并纳入提交）') }}</span>
                    </label>
                  </div>

                  <div style="margin-top: 8px;">
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px;">
                      <label style="font-size: 12px; color: var(--dim); margin: 0;">{{ it('角色专属补充提示词（注入该角色系统提示词）') }}</label>
                      <NButton size="tiny" quaternary type="primary" @click="loadRolePromptTemplate(prof)" style="font-size: 11.5px; padding: 0 4px;"><i class="ms sm">description</i> {{ it('载入内置角色模版（类似 AGENT.md）') }}</NButton>
                    </div>
                    <NInput v-model:value="prof.extra_prompt" type="textarea" :rows="4" :autosize="{ minRows: 3, maxRows: 14 }"
                            :placeholder="it('如：工作流与协作规范、测试要求、编码风格与交付验收标准...')" />
                  </div>
                </div>
              </div>
            </div>

            <div class="sfoot" style="margin-top: 14px;">
              <NButton type="primary" :loading="profilesSaving" @click="saveProfiles">{{ it('保存角色预设池') }}</NButton>
            </div>
          </NCard>
        </div>
</template>
