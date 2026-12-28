<script setup lang="ts">
import { NAutoComplete, NButton, NCheckbox, NModal, NSelect, NTag } from 'naive-ui'
import { computed, onMounted, onUnmounted } from 'vue'
import SettingsExecutionSection from '../components/settings/SettingsExecutionSection.vue'
import SettingsLlmSection from '../components/settings/SettingsLlmSection.vue'
import SettingsOpsSection from '../components/settings/SettingsOpsSection.vue'
import SettingsProfileBanner from '../components/settings/SettingsProfileBanner.vue'
import SettingsReviewSection from '../components/settings/SettingsReviewSection.vue'
import SettingsSecuritySection from '../components/settings/SettingsSecuritySection.vue'
import SettingsUpdateSection from '../components/settings/SettingsUpdateSection.vue'
import '../components/settings/settings.css'
import {
  SETTING_GROUPS,
  confirmHarnessPick,
  disposeSettingsState,
  groupOptions,
  harnessPickRows,
  harnessPickVisible,
  initSettingsProfiles,
  it,
  jumpToSetting,
  mobileGroup,
  mobileGroupItems,
  openGroups,
  selectSection,
  settingsExpertOpen,
  settingsSearch,
  settingsSearchOptions,
  settingsSection,
  store,
  toggleExpertSettings,
  toolsTab,
  toggleGroup,
} from '../components/settings/settingsState'

onMounted(() => { void initSettingsProfiles() })
onUnmounted(disposeSettingsState)

// 只在当前分区确有「高级 / 专家」折叠内容时显示顶部开关，避免无内容的页面点了没反应
const EXPERT_SECTIONS = new Set([
  'llm', 'review', 'comments', 'sched', 'budget', 'resilience', 'risk',
  'git', 'masking', 'runlog', 'egress', 'alerts',
])
const expertBarVisible = computed(() =>
  settingsSection.value === 'tools'
    ? toolsTab.value === 'perms'
    : EXPERT_SECTIONS.has(settingsSection.value))
</script>

<template>
  <div class="settings" v-if="store.state">
    <div class="settings-search">
      <NAutoComplete v-model:value="settingsSearch" :options="settingsSearchOptions"
                     :clear-after-select="true"
                     :placeholder="it('搜索设置项，例如 API Key、预算、日志、沙箱...')"
                     @select="(v: string) => jumpToSetting(v)">
        <template #prefix><i class="ms">search</i></template>
      </NAutoComplete>
      <span class="hint">{{ it('输入关键词，跳转到对应设置并高亮；也可直接搜索开关名称') }}</span>
    </div>
    <div class="layout">
      <!-- 移动端：分类下拉 + 子项胶囊（窄屏隐藏左侧手风琴，省出纵向空间） -->
      <div class="mobile-menu">
        <NSelect v-model:value="mobileGroup" :options="groupOptions" size="small" />
        <div class="mchips">
          <button v-for="si in mobileGroupItems" :key="si.key" type="button"
                  class="mchip" :class="{ active: settingsSection === si.key }"
                  @click="selectSection(si.key)">{{ it(si.label) }}</button>
        </div>
      </div>
      <!-- 左：功能分区手风琴（单开；key 与 settingsSection 联动支持跨页定位） -->
      <aside class="menu">
        <div v-for="g in SETTING_GROUPS" :key="g.key" class="mgroup">
          <button type="button" class="mgroup-head" :class="{ open: openGroups[g.key] }"
                  @click="toggleGroup(g.key)">
            <i class="ms">{{ g.icon }}</i>
            <span class="mgroup-label">{{ it(g.label) }}</span>
            <i class="ms mchev">{{ openGroups[g.key] ? 'expand_less' : 'expand_more' }}</i>
          </button>
          <div v-show="openGroups[g.key]" class="mchildren">
            <button v-for="si in g.items" :key="si.key" type="button"
                    class="mchild" :class="{ active: settingsSection === si.key }"
                    :title="it(si.desc)" @click="selectSection(si.key)">
              <i class="ms">{{ si.icon }}</i><span>{{ it(si.label) }}</span>
            </button>
          </div>
        </div>
      </aside>
      <!-- 右：当前分区内容（v-if 懒加载，未选中不挂载不轮询开销） -->
      <section class="content">
        <SettingsProfileBanner />
        <div v-if="expertBarVisible" class="expert-bar">
          <NButton size="small" secondary @click="toggleExpertSettings">
            <i class="ms">{{ settingsExpertOpen ? 'expand_less' : 'expand_more' }}</i>
            {{ settingsExpertOpen ? it('收起高级 / 专家设置') : it('展开高级 / 专家设置') }}
          </NButton>
          <span class="hint">{{ it('低频专家参数默认折叠，展开后可直接编辑；所有字段仍保持原有保存与热重载语义。') }}</span>
        </div>
        <SettingsLlmSection />
        <SettingsReviewSection />
        <SettingsSecuritySection />
        <SettingsExecutionSection />
        <SettingsOpsSection />
        <SettingsUpdateSection />
      </section>
    </div>
  </div>
    <NModal v-model:show="harnessPickVisible" preset="card"
            style="width: 560px; max-width: 92vw;"
            :title="it('选择要添加的外部 CLI')">
      <div class="hint" style="margin-bottom: 10px;">
        {{ it('检测到多个本机 CLI。勾选需要注册的项目，确认后会填入表单（尚未保存）。') }}
      </div>
      <div v-for="row in harnessPickRows" :key="row.preset.name"
           style="border:1px solid var(--line); border-radius:6px; padding:10px; margin-bottom:8px;">
        <label class="checkline" style="margin:0;">
          <NCheckbox v-model:checked="row.selected" />
          <span style="font-weight:600;">{{ row.preset.label }}</span>
          <NTag size="tiny" round type="info">{{ row.preset.version }}</NTag>
        </label>
        <div class="hint" style="margin-top:4px;">{{ row.preset.notes }}</div>
      </div>
      <template #footer>
        <div style="display:flex; justify-content:flex-end; gap:8px;">
          <NButton size="small" @click="harnessPickVisible = false">{{ it('取消') }}</NButton>
          <NButton size="small" type="primary" @click="confirmHarnessPick">{{ it('添加选中项') }}</NButton>
        </div>
      </template>
    </NModal>
</template>
