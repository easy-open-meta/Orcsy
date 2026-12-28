<script setup lang="ts">
import './dialogs/dialogs.css'
import ApprovalDialog from './dialogs/ApprovalDialog.vue'
import ConnectDialog from './dialogs/ConnectDialog.vue'
import MiscDialogs from './dialogs/MiscDialogs.vue'
import ProjectDialog from './dialogs/ProjectDialog.vue'
import SkillDialogs from './dialogs/SkillDialogs.vue'
import TaskBatchDialog from './dialogs/TaskBatchDialog.vue'
import TaskDialog from './dialogs/TaskDialog.vue'
import TaskSourceSyncDialog from './dialogs/TaskSourceSyncDialog.vue'
import { initDialogsState } from './dialogs/dialogsState'

initDialogsState()
</script>

<template>
  <ProjectDialog />
  <TaskDialog />
  <TaskBatchDialog />
  <TaskSourceSyncDialog />
  <ConnectDialog />
  <MiscDialogs />
  <SkillDialogs />
  <ApprovalDialog />
</template>
