<script setup lang="ts">
import { NButton, NCard, NModal, NTag } from 'naive-ui'
import {
  activeProfileName, applyingProfile, cancelProfileApply, chooseProfile, confirmApplyProfile,
  currentProfileDisabled, currentProfileEnabled, it, pendingProfile, profileConfirmVisible,
  profileToggleLabel, settingsProfiles, settingsProfilesError, settingsProfilesLoading,
  settingsRecommendedProfile, tFmt,
} from './settingsState'
</script>

<template>
  <NCard size="small" class="scard profile-banner">
    <template #header><i class="ms">tune</i> {{ it('配置场景预设') }}</template>
    <div class="hint" style="margin-bottom:10px">
      {{ it('一键套用只读预设：保留已有 API Key / 凭据引用与项目列表；应用前会显示将开启 / 关闭的配置项摘要。') }}
    </div>
    <div v-if="settingsProfilesError" class="err">{{ settingsProfilesError }}</div>
    <div v-if="settingsProfilesLoading && !settingsProfiles.length" class="hint">{{ it('正在加载配置场景预设…') }}</div>
    <div v-else class="profile-grid">
      <div v-for="p in settingsProfiles" :key="p.name" class="profile-card"
           :class="{ current: p.name === activeProfileName }">
        <div class="profile-title">
          {{ it(p.title) }}
          <NTag v-if="p.name === settingsRecommendedProfile" size="tiny" type="success" round :bordered="false">
            {{ it('推荐') }}
          </NTag>
          <NTag v-if="p.name === activeProfileName" size="tiny" type="info" round :bordered="false">
            {{ it('当前') }}
          </NTag>
        </div>
        <div class="hint">{{ it(p.description) }}</div>
        <div class="profile-toggles">
          <span v-for="k in p.enabled" :key="k" class="ptag on">{{ it(profileToggleLabel(k)) }}</span>
          <span v-for="k in p.disabled" :key="k" class="ptag off">{{ it(profileToggleLabel(k)) }}</span>
        </div>
        <div class="sfoot">
          <NButton size="small" type="primary" :loading="applyingProfile === p.name"
                   :disabled="!!applyingProfile" @click="chooseProfile(p.name)">
            {{ it('应用此预设') }}
          </NButton>
        </div>
      </div>
      <div class="profile-card profile-custom" :class="{ current: activeProfileName === 'custom' }">
        <div class="profile-title">
          {{ it('自定义') }}
          <NTag v-if="activeProfileName === 'custom'" size="tiny" type="info" round :bordered="false">
            {{ it('当前') }}
          </NTag>
        </div>
        <div class="hint">{{ it('当前配置与三种内置预设均不完全一致，保留你手动调整的开关组合。') }}</div>
        <div class="profile-toggles">
          <span v-for="k in currentProfileEnabled" :key="'on-' + k" class="ptag on">{{ it(profileToggleLabel(k)) }}</span>
          <span v-for="k in currentProfileDisabled" :key="'off-' + k" class="ptag off">{{ it(profileToggleLabel(k)) }}</span>
        </div>
        <div class="sfoot">
          <span class="hint">{{ it('在各设置分区手动调整') }}</span>
        </div>
      </div>
    </div>
    <NModal v-model:show="profileConfirmVisible" preset="card"
            style="width: 540px; max-width: 92vw;"
            :title="it('确认应用配置预设')">
      <template v-if="pendingProfile">
        <div class="hint">
          {{ tFmt('将应用「{p0}」。以下为预设模板将开启 / 关闭的配置项摘要：', { p0: it(pendingProfile.title) }) }}
        </div>
        <div class="frow" style="margin-top:10px">
          <div class="f1">
            <label>{{ it('将开启') }}</label>
            <div class="profile-toggles">
              <span v-for="k in pendingProfile.enabled" :key="k" class="ptag on">{{ it(profileToggleLabel(k)) }}</span>
              <span v-if="!pendingProfile.enabled.length" class="hint">{{ it('无') }}</span>
            </div>
          </div>
          <div class="f1">
            <label>{{ it('将关闭') }}</label>
            <div class="profile-toggles">
              <span v-for="k in pendingProfile.disabled" :key="k" class="ptag off">{{ it(profileToggleLabel(k)) }}</span>
              <span v-if="!pendingProfile.disabled.length" class="hint">{{ it('无') }}</span>
            </div>
          </div>
        </div>
        <div v-if="pendingProfile.budget_defaults && Object.keys(pendingProfile.budget_defaults).length"
             class="hint" style="margin-top:6px">
          {{ tFmt('预算默认上限：单任务 {p0} tokens，项目每日 {p1} tokens。', {
            p0: pendingProfile.budget_defaults.max_tokens_per_task ?? 0,
            p1: pendingProfile.budget_defaults.max_tokens_per_project_per_day ?? 0,
          }) }}
        </div>
        <div v-if="pendingProfile.project_defaults?.quality_gate?.enabled" class="hint" style="margin-top:6px">
          {{ it('未显式配置 quality_gate 的项目将默认开启确定性质量门。') }}
        </div>
        <div class="hint" style="margin-top:6px">
          {{ it('现有 API Key / 凭据引用与 projects 列表保持不变。') }}
        </div>
      </template>
      <template #footer>
        <div style="display:flex; justify-content:flex-end; gap:8px;">
          <NButton size="small" @click="cancelProfileApply">{{ it('取消') }}</NButton>
          <NButton size="small" type="primary" :loading="!!applyingProfile"
                   @click="confirmApplyProfile">{{ it('确认应用') }}</NButton>
        </div>
      </template>
    </NModal>
  </NCard>
</template>
