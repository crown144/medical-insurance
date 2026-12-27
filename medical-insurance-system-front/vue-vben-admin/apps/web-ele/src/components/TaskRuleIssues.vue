<script setup lang="ts">
import type { RuleIssue } from './rule-issue-csv';

import { computed, ref, shallowRef, watch } from 'vue';

import { downloadFileFromBlob } from '@vben/utils';

import AuditExportButton from './AuditExportButton.vue';
import { issueCsv } from './rule-issue-csv';

const props = defineProps<{
  issues: RuleIssue[];
  hospitalQuery: string;
  casePicker?: boolean;
  taskId: string;
  taskName: string;
}>();
const keyword = ref('');
const selectedVisit = ref('');
const visits = computed(() => {
  const counts = new Map<string, number>();
  for (const row of props.issues) {
    for (const id of row.hospitalization_ids) {
      counts.set(id, (counts.get(id) ?? 0) + 1);
    }
  }
  return [...counts].map(([value, count]) => ({
    value,
    label: value + '（' + count + ' 次未完成）',
  }));
});
const page = ref(1);
const pageSizes = [2, 10, 20, 50];
const pageSize = ref(2);
const selected = shallowRef<RuleIssue>();
const casePage = ref(1);
const casePageSize = 50;

const matches = computed(() => {
  const hospital = props.hospitalQuery.trim().toLowerCase();
  const query = keyword.value.trim().toLowerCase();
  const rows: RuleIssue[] = [];
  for (const issue of props.issues) {
    if (
      query &&
      ![issue.rule_id, issue.name, issue.type, issue.reason, ...Object.values(issue.diagnostic ?? {})].some((value) =>
        String(value || '')
          .toLowerCase()
          .includes(query),
      )
    )
      continue;
    if (selectedVisit.value) {
      const ids = issue.hospitalization_ids.filter(
        (id) => id === selectedVisit.value,
      );
      if (ids.length) rows.push({ ...issue, hospitalization_ids: ids });
      continue;
    }
    if (!hospital) {
      rows.push(issue);
      continue;
    }
    const ids = issue.hospitalization_ids.filter((id) =>
      id.toLowerCase().includes(hospital),
    );
    if (ids.length) rows.push({ ...issue, hospitalization_ids: ids });
  }
  return rows.sort(
    (a, b) => b.hospitalization_ids.length - a.hospitalization_ids.length,
  );
});
const checks = computed(() =>
  matches.value.reduce((sum, row) => sum + row.hospitalization_ids.length, 0),
);
const visibleRows = computed(() =>
  matches.value.slice(
    (page.value - 1) * pageSize.value,
    page.value * pageSize.value,
  ),
);
const visibleIds = computed(() =>
  selected.value?.hospitalization_ids.slice(
    (casePage.value - 1) * casePageSize,
    casePage.value * casePageSize,
  ),
);

watch([keyword, selectedVisit, pageSize, () => props.hospitalQuery], () => {
  page.value = 1;
});
watch(matches, (rows) => {
  page.value = Math.min(
    page.value,
    Math.max(1, Math.ceil(rows.length / pageSize.value)),
  );
  selected.value = undefined;
});
function showCases(row: RuleIssue) {
  casePage.value = 1;
  selected.value = row;
}
function downloadFilteredIssues() {
  downloadFileFromBlob({
    source: issueCsv(props.taskId, props.taskName, matches.value),
    fileName: `未完成规则明细_任务${props.taskId}_筛选结果.csv`,
  });
}
</script>

<template>
  <section class="issues" aria-label="未完成规则明细">
    <div v-if="casePicker" class="case-picker">
      <strong>按住院号查看病例问题</strong>
      <el-select-v2
        v-model="selectedVisit"
        :options="visits"
        clearable
        filterable
        style="width: min(340px, 100%)"
        placeholder="输入或选择住院号，查看该病例的未完成原因"
      />
      <span>共 {{ visits.length }} 个住院号</span>
    </div>
    <div class="issue-header">
      <h3>未完成规则明细</h3>
      <span
        >{{ selectedVisit || hospitalQuery || keyword ? '筛选后' : '共' }}
        {{ checks.toLocaleString('zh-CN') }} 次未完成，按规则和原因合并为
        {{ matches.length }} 组</span
      >
      <div class="issue-actions">
        <el-input
          v-model="keyword"
          class="issue-search"
          clearable
          placeholder="搜索规则编号、名称、类型或报错原因"
          aria-label="搜索未完成规则"
        />
        <el-button
          v-if="selectedVisit || hospitalQuery || keyword.trim()"
          :disabled="!matches.length"
          @click="downloadFilteredIssues"
          >下载筛选结果</el-button
        >
        <AuditExportButton :task-id="taskId" />
      </div>
    </div>
    <div class="issue-table-wrap">
      <table>
        <thead>
          <tr>
            <th style="width: 26%">规则编号 / 名称</th>
            <th style="width: 14%">规则类型</th>
            <th style="width: 36%">报错原因</th>
            <th>受影响住院号</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in visibleRows"
            :key="JSON.stringify([row.rule_id, row.reason, row.diagnostic])"
          >
            <td>
              <strong>{{ row.rule_id }}</strong>
              <div v-if="row.name">{{ row.name }}</div>
            </td>
            <td>{{ row.type }}</td>
            <td class="reason">
              {{ row.reason }}
              <details v-if="row.diagnostic" class="location">
                <summary>
                  {{ row.diagnostic.error_type }}
                  <template v-if="row.diagnostic.line">
                    · 第 {{ row.diagnostic.line }} 行
                    <template v-if="row.diagnostic.column">第 {{ row.diagnostic.column }} 列</template>
                  </template>
                </summary>
                <div v-if="row.diagnostic.message !== row.reason">{{ row.diagnostic.message }}</div>
                <div>{{ [row.diagnostic.source, row.diagnostic.function, row.diagnostic.version].filter(Boolean).join(' · ') }}</div>
                <code v-if="row.diagnostic.snippet">{{ row.diagnostic.snippet }}</code>
                <div>{{ row.diagnostic.basis }}</div>
              </details>
            </td>
            <td>
              {{ row.hospitalization_ids.slice(0, 3).join('、') }}
              <div v-if="row.hospitalization_ids.length > 3">
                <el-button type="primary" link @click="showCases(row)">
                  查看全部 {{ row.hospitalization_ids.length }} 个住院号
                </el-button>
              </div>
            </td>
          </tr>
          <tr v-if="!matches.length">
            <td colspan="4" class="empty">
              没有匹配的未完成规则，请检查住院号或搜索条件。
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <el-pagination
      v-if="matches.length > 2 || pageSize > 2"
      v-model:current-page="page"
      background
      v-model:page-size="pageSize"
      :page-sizes="pageSizes"
      :total="matches.length"
      layout="sizes, prev, pager, next, jumper"
    />
    <el-dialog
      v-if="selected"
      :model-value="true"
      title="受影响住院号"
      width="min(720px, 92vw)"
      append-to-body
      @close="selected = undefined"
    >
      <strong>{{ selected.rule_id }}　{{ selected.name }}</strong>
      <p class="reason">{{ selected.reason }}</p>
      <div class="case-list">{{ visibleIds?.join('、') }}</div>
      <el-pagination
        v-if="selected.hospitalization_ids.length > casePageSize"
        v-model:current-page="casePage"
        :page-size="casePageSize"
        :total="selected.hospitalization_ids.length"
        layout="total, prev, pager, next"
      />
    </el-dialog>
  </section>
</template>

<style scoped>
.issues {
  margin: 16px 0;
  color: #34465f;
  font-size: 14px;
}
.case-picker {
  display: flex;
  gap: 12px;
  align-items: center;
  flex-wrap: wrap;
  margin-bottom: 16px;
  padding: 12px;
  background: #f5f8ff;
}
.issue-header {
  display: flex;
  gap: 8px 14px;
  align-items: center;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.issue-header h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: #1f2d3d;
}
.issue-header span {
  font-size: 13px;
  color: #586980;
}
.issue-actions {
  margin-left: auto;
  justify-content: flex-end;
  max-width: 100%;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.issue-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}
.issue-search {
  width: 300px;
  max-width: 100%;
}
.issue-table-wrap {
  overflow-x: auto;
}
table {
  width: 100%;
  min-width: 760px;
  table-layout: fixed;
  border-collapse: collapse;
}
th,
td {
  padding: 10px 14px;
  border: 1px solid #e4e9f2;
  text-align: left;
  overflow-wrap: anywhere;
  line-height: 1.6;
}
th {
  background: #f5f7fb;
  font-weight: 600;
}
.reason {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  color: #a43a19;
}
.location {
  margin-top: 6px;
  color: #34465f;
  font-size: 13px;
  white-space: normal;
}
.location summary {
  cursor: pointer;
  color: #235da6;
}
.location code {
  display: block;
  margin: 5px 0;
  padding: 6px;
  background: #f5f7fb;
  white-space: pre-wrap;
}
.empty {
  text-align: center;
  color: #606e83;
}
.case-list {
  margin: 12px 0;
  line-height: 1.9;
  overflow-wrap: anywhere;
  max-height: 45vh;
  overflow-y: auto;
}
.el-pagination {
  margin-top: 12px;
  justify-content: flex-end;
  flex-wrap: wrap;
}
</style>
