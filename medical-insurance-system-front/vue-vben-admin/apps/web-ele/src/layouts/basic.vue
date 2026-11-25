<script lang="ts" setup>
import { BasicLayout } from '@vben/layouts';
</script>

<template>
  <BasicLayout>
    <template #logo-text>
      <span class="ruleflow-brand">
        <span class="ruleflow-brand__name">RuleFlow</span>
        <span class="ruleflow-brand__descriptor">Policy Compilation &amp; Audit</span>
      </span>
    </template>

    <template #header-left-60>
      <div class="ruleflow-nav-context" aria-label="Application context">
        <span class="ruleflow-nav-context__signal" aria-hidden="true"></span>
        <span>AI Healthcare Research Workspace</span>
      </div>
    </template>
  </BasicLayout>
</template>
