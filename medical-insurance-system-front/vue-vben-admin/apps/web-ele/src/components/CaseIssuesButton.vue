<script setup lang="ts">
import type { RuleIssue } from './rule-issue-csv';

import { onBeforeUnmount, onDeactivated, ref, shallowRef, watch } from 'vue';

import { baseRequestClient } from '../api/request';
import AuditExportButton from './AuditExportButton.vue';
import { readRuleIssues } from './read-rule-issues';
import TaskRuleIssues from './TaskRuleIssues.vue';

const props = defineProps<{
  taskId: number | string;
  taskName: string;
  link?: boolean;
}>();

const visible = ref(false);
const busy = ref(false);
const rows = shallowRef<RuleIssue[]>([]);
const message = ref('');
const failed = ref(false);
let request: AbortController | undefined;

function close() {
  request?.abort();
  request = undefined;
  visible.value = false;
  busy.value = false;
  rows.value = [];
  message.value = '';
}

watch(() => props.taskId, close);
onBeforeUnmount(close);
onDeactivated(close);

async function open() {
  if (busy.value) return;
  const controller = new AbortController();
  request = controller;
  visible.value = true;
  busy.value = true;
  failed.value = false;
  message.value = '正在读取病例问题…';
  try {
    const { data } = await baseRequestClient.get<any>(
      `/tasks/${props.taskId}/rule-issues/`,
      { signal: controller.signal },
    );
    if (controller.signal.aborted) return;
    const issues = readRuleIssues(data.rule_issues);
    if (!issues) throw new Error('无效的明细格式');
    rows.value = issues;
    const incomplete = /未完成\s*[1-9][\d,]*\s*次|审核部分完成/.test(
      [data.summary, data.self_reflection].join(' '),
    );
    message.value = incomplete
      ? '该任务有未完成记录，但未保存逐项明细。' + (data.summary || '')
      : '本次审核没有记录未完成的规则。';
  } catch {
    if (controller.signal.aborted) return;
    message.value = '病例问题读取失败，请重试。如果持续失败，请核对后端版本。';
    failed.value = true;
  } finally {
    if (request === controller) {
      request = undefined;
      busy.value = false;
    }
  }
}
</script>

<template>
  <el-button :link="link" type="primary" :disabled="!taskId" @click.stop="open">
    病例问题
  </el-button>
  <el-dialog
    v-if="visible"
    :model-value="visible"
    :title="'任务 #' + taskId + ' · 病例问题'"
    width="min(1120px, 94vw)"
    append-to-body
    destroy-on-close
    @close="close"
  >
    <TaskRuleIssues
      v-if="rows.length"
      :issues="rows"
      :task-id="String(taskId)"
      :task-name="taskName"
      case-picker
      hospital-query=""
    />
    <div v-else role="status">
      <p>{{ message }}</p>
      <el-button v-if="failed" @click="open">重试</el-button>
      <AuditExportButton v-else-if="!busy" :task-id="taskId" />
    </div>
  </el-dialog>
</template>
