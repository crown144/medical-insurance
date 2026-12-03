<script lang="ts" setup>
import { BasicLayout } from '@vben/layouts';
import { useTabbarStore } from '@vben/stores';

import { UserFilled } from '@element-plus/icons-vue';
import { useRouter } from 'vue-router';

import { demoRole, setDemoRole } from '#/config/demo-role';

const router = useRouter();
const tabbarStore = useTabbarStore();

async function switchRole(role: string) {
  const nextRole = role === 'engineer' ? 'engineer' : 'hospital';
  if (nextRole === demoRole.value) return;

  // Tabs belong to a role's working context. Clear the persisted tab list
  // before regenerating the role-specific routes, so hidden-role pages cannot
  // remain visible in the tab bar after a switch.
  tabbarStore.tabs = [];
  await tabbarStore.updateCacheTabs();
  setDemoRole(nextRole);
  const destination = nextRole === 'hospital' ? '/task/manage/execution' : '/rule/import/batch-convert';
  try {
    await router.replace(destination);
  } finally {
    window.location.reload();
  }
}
</script>

<template>
  <BasicLayout :sidebar-header-height="80">
    <template #logo-text>
      <span class="ruleflow-brand">
        <span class="ruleflow-brand__name">RuleFlow</span>
        <span class="ruleflow-brand__descriptor">Policy Compilation &amp; Audit</span>
      </span>
    </template>

    <template #header-left-60>
      <div class="demo-role-switcher" aria-label="Demo role switcher">
        <el-icon aria-hidden="true"><UserFilled /></el-icon>
        <span>Role</span>
        <el-select :model-value="demoRole" size="small" aria-label="Switch demo role" @update:model-value="switchRole">
          <el-option label="Hospital Reviewer" value="hospital" />
          <el-option label="Rule Engineer" value="engineer" />
        </el-select>
      </div>
    </template>
  </BasicLayout>
</template>

<style scoped>
.demo-role-switcher { position:fixed; top:8px; right:76px; z-index:2000; display:flex; align-items:center; gap:8px; height:40px; padding:0 10px; border:1px solid #dbe5f1; border-radius:8px; background:#fff; box-shadow:0 2px 8px rgba(15, 23, 42, .08); color:#475569; font-size:12px; font-weight:600; }
.demo-role-switcher :deep(.el-icon) { color:#2563eb; font-size:16px; }
.demo-role-switcher :deep(.el-select) { width:154px; }
@media (max-width: 768px) { .demo-role-switcher { right:10px; } .demo-role-switcher > span { display:none; } }
</style>
