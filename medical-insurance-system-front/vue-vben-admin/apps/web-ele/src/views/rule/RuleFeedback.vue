<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';

import { ClipboardCheck, RotateCw } from '@vben/icons';
import { ChatDotRound, Tools } from '@element-plus/icons-vue';
import { ElMessage } from 'element-plus';

import { getRuleExecutionFeedback, updateRuleExecutionFeedback } from '#/api/result';
import { getRuleNameEnglish } from '#/config/rule-type';

type Feedback = {
  id: number;
  result: number;
  rule: { id: number; drug_name?: string; drugName?: string; description?: string };
  hospitalization_id: string;
  reviewer_decision: string;
  feedback_type: string;
  note: string;
  status: 'new' | 'in_progress' | 'resolved';
  created_at: string;
};

const router = useRouter();
const loading = ref(false);
const rows = ref<Feedback[]>([]);
const detail = ref<Feedback | null>(null);
const detailOpen = ref(false);

const statusLabels: Record<Feedback['status'], string> = {
  new: 'New', in_progress: 'In Progress', resolved: 'Resolved',
};
const statusLabel = (status: string) => statusLabels[status as Feedback['status']] || status;
const decisionLabels: Record<string, string> = {
  compliant: 'Case is compliant', violation: 'Case is a violation', needs_review: 'Needs review',
};
const typeLabels: Record<string, string> = {
  assessment_confirmed: 'Assessment confirmed',
  assessment_incorrect: 'Assessment marked wrong',
  evidence_missed: 'Relevant evidence was missed',
  evidence_interpreted_incorrectly: 'Evidence was interpreted incorrectly',
  rule_not_applicable: 'Rule should not apply',
  policy_compilation: 'Policy condition needs correction',
  explanation_unclear: 'Explanation is unclear', other: 'Other',
};

const selectedRuleName = computed(() => {
  const rule = detail.value?.rule;
  const raw = rule?.drug_name || rule?.drugName || 'Rule';
  return getRuleNameEnglish(raw) || raw;
});

async function loadFeedback() {
  loading.value = true;
  try {
    const response = await getRuleExecutionFeedback({ page_size: 100 });
    rows.value = response.results || response || [];
  } catch (error: any) {
    ElMessage.error(error?.response?.data?.detail || 'Unable to load rule feedback.');
  } finally {
    loading.value = false;
  }
}

async function setStatus(row: Feedback, status: Feedback['status']) {
  try {
    const updated = await updateRuleExecutionFeedback(row.id, { status });
    Object.assign(row, updated);
    if (detail.value?.id === row.id) detail.value = { ...row };
    ElMessage.success(`Feedback marked as ${statusLabels[status]}.`);
  } catch (error: any) {
    ElMessage.error(error?.response?.data?.detail || 'Unable to update feedback.');
  }
}

function editRule(row: Feedback) {
  void router.push({
    path: '/rule/import/compile',
    query: { ruleId: String(row.rule.id), feedbackId: String(row.id) },
  });
}

function openDetail(row: Feedback) {
  detail.value = row;
  detailOpen.value = true;
}

onMounted(loadFeedback);
</script>

<template>
  <div class="feedback-page">
    <header class="page-title">
      <span class="page-title__icon" aria-hidden="true"><el-icon :size="24"><ChatDotRound /></el-icon></span>
      <div class="page-title__copy">
        <div class="page-title__eyebrow">RULEFLOW / IMPROVEMENT</div>
        <h1 class="title-main">Rule Feedback</h1>
        <p class="title-sub">Review feedback submitted from audit results and update the related rule.</p>
      </div>
      <el-button class="refresh-button" @click="loadFeedback"><RotateCw :size="16" aria-hidden="true" />Refresh</el-button>
    </header>

    <el-card shadow="never" class="feedback-table-card">
      <el-table :data="rows" v-loading="loading" style="width: 100%" @row-click="openDetail">
        <el-table-column label="Rule" min-width="220">
          <template #default="{ row }">{{ getRuleNameEnglish(row.rule?.drug_name || row.rule?.drugName || '') || row.rule?.drug_name || row.rule?.drugName || 'Rule' }}</template>
        </el-table-column>
        <el-table-column prop="hospitalization_id" label="Case" width="160" />
        <el-table-column label="Reviewer decision" min-width="180"><template #default="{ row }">{{ decisionLabels[row.reviewer_decision] || row.reviewer_decision }}</template></el-table-column>
        <el-table-column label="Feedback" min-width="220"><template #default="{ row }">{{ typeLabels[row.feedback_type] || row.feedback_type }}</template></el-table-column>
        <el-table-column label="Status" width="130"><template #default="{ row }"><el-tag :type="row.status === 'resolved' ? 'success' : row.status === 'in_progress' ? 'warning' : 'info'">{{ statusLabel(row.status) }}</el-tag></template></el-table-column>
        <el-table-column label="Action" width="110" fixed="right"><template #default="{ row }"><el-button link type="primary" @click.stop="openDetail(row)">Review</el-button></template></el-table-column>
        <template #empty><el-empty description="No reviewer feedback yet." /></template>
      </el-table>
    </el-card>

    <el-drawer v-model="detailOpen" :with-header="false" size="520px" destroy-on-close>
      <div v-if="detail" class="feedback-detail">
        <div class="detail-heading"><span><ClipboardCheck :size="20" aria-hidden="true" />Feedback details</span><el-tag :type="detail.status === 'resolved' ? 'success' : detail.status === 'in_progress' ? 'warning' : 'info'">{{ statusLabel(detail.status) }}</el-tag></div>
        <dl>
          <div><dt>Rule</dt><dd>{{ selectedRuleName }}</dd></div>
          <div><dt>Case</dt><dd>{{ detail.hospitalization_id }}</dd></div>
          <div><dt>Reviewer assessment</dt><dd>{{ decisionLabels[detail.reviewer_decision] || detail.reviewer_decision }}</dd></div>
          <div><dt>Issue type</dt><dd>{{ typeLabels[detail.feedback_type] || detail.feedback_type }}</dd></div>
          <div><dt>Reviewer note</dt><dd class="note">{{ detail.note || 'No additional note provided.' }}</dd></div>
        </dl>
        <div class="detail-actions">
          <el-button v-if="detail.status === 'new'" @click="setStatus(detail, 'in_progress')">Start review</el-button>
          <el-button type="primary" @click="editRule(detail)"><el-icon aria-hidden="true"><Tools /></el-icon>Edit Rule</el-button>
          <el-button v-if="detail.status !== 'resolved'" type="success" plain @click="setStatus(detail, 'resolved')">Mark resolved</el-button>
        </div>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.feedback-page { max-width: 1480px; margin: 0 auto; padding: 8px 8px 32px; }
.page-title { display:flex; align-items:center; gap:14px; margin: 8px 0 24px; }
.page-title__icon { display:grid; width:48px; height:48px; place-items:center; color:#1d4ed8; background:#eff6ff; border-radius:12px; }
.page-title__copy { min-width:0; }
.page-title__eyebrow { color:#2563eb; font-size:12px; font-weight:700; letter-spacing:.08em; }
.title-main { margin:2px 0 3px; color:#172033; font-size:25px; font-weight:700; }
.title-sub { margin:0; color:#64748b; }
.refresh-button { margin-left:auto; }
.feedback-table-card { border-color:#e2e8f0; }
.feedback-detail { padding:8px; }
.detail-heading { display:flex; justify-content:space-between; align-items:center; color:#172033; font-size:18px; font-weight:700; }
.detail-heading > span { display:flex; gap:9px; align-items:center; }
dl { margin:28px 0; }
dl > div { padding:14px 0; border-bottom:1px solid #e8edf5; }
dt { margin-bottom:5px; color:#64748b; font-size:12px; font-weight:600; text-transform:uppercase; letter-spacing:.04em; }
dd { margin:0; color:#1e293b; line-height:1.65; }
.note { padding:12px; background:#f8fafc; border-radius:8px; white-space:pre-wrap; }
.detail-actions { display:flex; flex-wrap:wrap; gap:10px; }
</style>
