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

/* Metrics are derived from the loaded page of feedback, not from a server
   total - the list endpoint exposes no aggregate. */
const metrics = computed(() => {
  const counts = { new: 0, in_progress: 0, resolved: 0 };
  for (const row of rows.value) {
    if (counts[row.status] !== undefined) counts[row.status] += 1;
  }
  return [
    { key: 'new', label: 'New', value: counts.new, hint: 'Awaiting first review', tone: 'info' },
    { key: 'in_progress', label: 'In Progress', value: counts.in_progress, hint: 'Under review', tone: 'review' },
    { key: 'resolved', label: 'Resolved', value: counts.resolved, hint: 'Closed', tone: 'compliant' },
    { key: 'total', label: 'Loaded', value: rows.value.length, hint: 'Feedback records', tone: 'neutral' },
  ];
});

/* Status is never encoded by colour alone - each state carries a glyph. */
const statusGlyph: Record<Feedback['status'], string> = {
  new: '\u25CB',
  in_progress: '\u25D0',
  resolved: '\u2713',
};

const decisionTone: Record<string, string> = {
  compliant: 'compliant',
  violation: 'violation',
  needs_review: 'review',
};
const decisionToneOf = (decision?: string) => decisionTone[decision || ''] || 'neutral';

const timelineSteps = [
  { key: 'new', label: 'New' },
  { key: 'in_progress', label: 'In Progress' },
  { key: 'resolved', label: 'Resolved' },
] as const;
const timelineIndex = (status: Feedback['status']) =>
  timelineSteps.findIndex((step) => step.key === status);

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
        <h1 class="title-main">Rule Feedback</h1>
        <p class="title-sub">Review feedback submitted from audit results and update the related rule.</p>
      </div>
      <el-button class="refresh-button" @click="loadFeedback"><RotateCw :size="16" aria-hidden="true" />Refresh</el-button>
    </header>

    <div class="metric-row">
      <div v-for="metric in metrics" :key="metric.key" class="metric-tile" :class="`metric-tile--${metric.tone}`">
        <div class="metric-tile__head">
          <span class="metric-tile__dot" aria-hidden="true" />
          <span class="metric-tile__label">{{ metric.label }}</span>
        </div>
        <strong class="metric-tile__value">{{ metric.value }}</strong>
        <span class="metric-tile__hint">{{ metric.hint }}</span>
      </div>
    </div>

    <el-card shadow="never" class="feedback-table-card">
      <el-table :data="rows" v-loading="loading" style="width: 100%" row-key="id" @row-click="openDetail">
        <el-table-column label="Rule" min-width="220">
          <template #default="{ row }">
            <span class="cell-rule__name">{{ getRuleNameEnglish(row.rule?.drug_name || row.rule?.drugName || '') || row.rule?.drug_name || row.rule?.drugName || 'Rule' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="Case" width="170">
          <template #default="{ row }"><span class="mono-id">{{ row.hospitalization_id }}</span></template>
        </el-table-column>
        <el-table-column label="Reviewer decision" min-width="190">
          <template #default="{ row }">
            <span class="tone-chip" :class="`tone-chip--${decisionToneOf(row.reviewer_decision)}`">
              {{ decisionLabels[row.reviewer_decision] || row.reviewer_decision }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="Feedback" min-width="220">
          <template #default="{ row }"><span class="type-tag">{{ typeLabels[row.feedback_type] || row.feedback_type }}</span></template>
        </el-table-column>
        <el-table-column label="Status" width="150">
          <template #default="{ row }">
            <span class="status-chip" :class="`status-chip--${row.status}`">
              <span class="status-chip__glyph" aria-hidden="true">{{ statusGlyph[row.status] }}</span>
              {{ statusLabel(row.status) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="Action" width="110" fixed="right"><template #default="{ row }"><el-button link type="primary" @click.stop="openDetail(row)">Review</el-button></template></el-table-column>
        <template #empty><el-empty description="No reviewer feedback yet." /></template>
      </el-table>
    </el-card>

    <el-drawer v-model="detailOpen" :with-header="false" size="560px" destroy-on-close>
      <div v-if="detail" class="feedback-detail">
        <div class="detail-heading">
          <span class="detail-heading__title">
            <span class="detail-heading__icon" aria-hidden="true"><ClipboardCheck :size="20" /></span>
            <span>Feedback details</span>
          </span>
          <span class="status-chip" :class="`status-chip--${detail.status}`">
            <span class="status-chip__glyph" aria-hidden="true">{{ statusGlyph[detail.status] }}</span>
            {{ statusLabel(detail.status) }}
          </span>
        </div>

        <ol class="timeline">
          <li
            v-for="(step, index) in timelineSteps"
            :key="step.key"
            class="timeline__step"
            :class="{
              'is-done': index < timelineIndex(detail.status),
              'is-current': index === timelineIndex(detail.status),
            }"
          >
            <span class="timeline__marker" aria-hidden="true" />
            <span class="timeline__label">{{ step.label }}</span>
          </li>
        </ol>

        <div class="context-grid">
          <div class="context-cell">
            <span class="context-cell__label">Rule</span>
            <span class="context-cell__value">{{ selectedRuleName }}</span>
          </div>
          <div class="context-cell">
            <span class="context-cell__label">Case</span>
            <span class="context-cell__value mono-id">{{ detail.hospitalization_id }}</span>
          </div>
          <div class="context-cell">
            <span class="context-cell__label">Reviewer assessment</span>
            <span class="context-cell__value">
              <span class="tone-chip" :class="`tone-chip--${decisionToneOf(detail.reviewer_decision)}`">
                {{ decisionLabels[detail.reviewer_decision] || detail.reviewer_decision }}
              </span>
            </span>
          </div>
          <div class="context-cell">
            <span class="context-cell__label">Issue type</span>
            <span class="context-cell__value">{{ typeLabels[detail.feedback_type] || detail.feedback_type }}</span>
          </div>
        </div>

        <div class="note-block">
          <span class="note-block__label">Reviewer note</span>
          <p class="note-block__body">{{ detail.note || 'No additional note provided.' }}</p>
        </div>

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
/* The page shell matches the other views: the header sits on the same
   24px page padding and the same 20px rule-to-content rhythm, so the
   block does not float away from the top of the page. */
.feedback-page { max-width: 1480px; margin: 0 auto; padding: 24px clamp(16px, 2vw, 32px) 40px; }
.page-title { display:flex; align-items:center; gap:16px; min-height:92px; padding:4px 0 18px; margin:0 0 20px; border-bottom:1px solid #e2e8f0; }
.page-title__icon { display:grid; flex:none; width:40px; height:40px; place-items:center; color:#0e7490; background:#ecfeff; border:1px solid #c8eaf0; border-radius:8px; }
.page-title__copy { min-width:0; }
.title-main { margin:0; color:#0f172a; font-size:28px; font-weight:650; line-height:1.18; letter-spacing:-.015em; }
.title-sub { margin:5px 0 0; color:#475569; font-size:13px; line-height:20px; }
.refresh-button { margin-left:auto; }
/* The icon and the word need a gap of their own - Element Plus puts the
   SVG inside the same span as the label, so the margin has to be applied
   to the glyph. */
.refresh-button :deep(svg) { flex:none; margin-right:7px; }

/* ---- metrics ---------------------------------------------------------- */
/* One summary band, not four cards. The four figures describe a single
   group, so the group should read as one object. Hairline dividers do the
   separating that four separate borders were doing badly. */
.metric-row {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin-bottom: 18px;
  overflow: hidden;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
}
.metric-tile {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 16px 20px;
  border-right: 1px solid #e2e8f0;
}
.metric-tile:last-child { border-right: 0; }
.metric-tile__head { display:flex; align-items:center; gap:8px; }
/* A solid 2px rule states the tone without the coloured halo. */
.metric-tile__dot { width:2px; height:12px; border-radius:1px; background:#64748b; }
.metric-tile__label { color:#475569; font-size:12px; font-weight:600; }
.metric-tile__value { color:#0f172a; font-size:26px; font-weight:600; line-height:1.05; font-variant-numeric: tabular-nums; }
.metric-tile__hint { color:#94a3b8; font-size:11px; }
.metric-tile--info .metric-tile__dot { background:#1e40af; }
.metric-tile--info .metric-tile__value { color:#1e40af; }
.metric-tile--review .metric-tile__dot { background:#b45309; }
.metric-tile--review .metric-tile__value { color:#b45309; }
.metric-tile--compliant .metric-tile__dot { background:#15803d; }
.metric-tile--compliant .metric-tile__value { color:#15803d; }

/* ---- table ------------------------------------------------------------ */
/* The table is a flat grid, so it should read as one sheet of paper
   inside the card - not as a smaller panel floating in it. The card
   padding is removed and the cell padding takes over, which also pulls
   the header band out to the card edges. */
.feedback-table-card { border-color:#e2e8f0; border-radius:10px; box-shadow:none; }
.feedback-table-card :deep(.el-card__body) { padding:0; }
.feedback-table-card :deep(.el-table__row) { transition:background-color .14s ease; }
.feedback-table-card :deep(.el-table__row:hover > td.el-table__cell) { background:#f8fafc; }
.feedback-table-card :deep(.el-table__cell) { border-right:none; }
.feedback-table-card :deep(th.el-table__cell) { height:40px; padding:0 16px; color:#64748b; background:#f8fafc; font-size:11px; font-weight:600; letter-spacing:.01em; }
.feedback-table-card :deep(td.el-table__cell) { padding:12px 16px; color:#334155; font-size:13px; line-height:20px; }
.feedback-table-card :deep(.el-table__inner-wrapper::after) { display:none; }
.mono-id { font-family:var(--rf-font-mono); font-size:12px; letter-spacing:.01em; color:#475569; }
.cell-rule__name { color:#0f172a; font-weight:600; }

/* Status chips carry a glyph so state never depends on colour alone. */
.status-chip { display:inline-flex; align-items:center; gap:6px; padding:4px 9px; border:1px solid transparent; border-radius:999px; font-size:12px; font-weight:600; white-space:nowrap; }
.status-chip__glyph { font-size:11px; line-height:1; }
.status-chip--new { color:#1e40af; background:#eff6ff; border-color:#bfdbfe; }
.status-chip--in_progress { color:#b45309; background:#fffbeb; border-color:#fde68a; }
.status-chip--resolved { color:#15803d; background:#f0fdf4; border-color:#bbebc9; }

/* Decision = state (filled); feedback type = value (outlined). */
.tone-chip { display:inline-flex; align-items:center; padding:4px 9px; border-radius:6px; font-size:12px; font-weight:600; white-space:nowrap; }
.tone-chip--compliant { color:#15803d; background:#f0fdf4; }
.tone-chip--violation { color:#b91c1c; background:#fef2f2; }
.tone-chip--review { color:#b45309; background:#fffbeb; }
.tone-chip--neutral { color:#475569; background:#f1f5f9; }
.type-tag { display:inline-flex; align-items:center; padding:4px 9px; color:#475569; background:transparent; border:1px solid #e2e8f0; border-radius:6px; font-size:12px; }

/* ---- drawer ----------------------------------------------------------- */
.feedback-detail { display:flex; flex-direction:column; min-height:100%; padding:8px 4px 0; }
.detail-heading { display:flex; justify-content:space-between; align-items:center; gap:12px; padding-bottom:16px; border-bottom:1px solid #e2e8f0; color:#0f172a; font-size:18px; font-weight:650; }
.detail-heading__title { display:flex; gap:10px; align-items:center; }
.detail-heading__icon { display:grid; flex:none; width:36px; height:36px; place-items:center; color:#0e7490; background:#ecfeff; border:1px solid #c8eaf0; border-radius:10px; }

/* Three-step workflow timeline. */
.timeline { display:flex; align-items:flex-start; gap:0; margin:22px 0 6px; padding:0; list-style:none; }
.timeline__step { position:relative; flex:1; display:flex; flex-direction:column; align-items:center; gap:8px; color:#cbd5e1; font-size:12px; font-weight:600; }
.timeline__step::before { content:''; position:absolute; top:7px; left:-50%; width:100%; height:2px; background:#e2e8f0; }
.timeline__step:first-child::before { display:none; }
.timeline__marker { position:relative; z-index:1; width:16px; height:16px; border:2px solid #cbd5e1; border-radius:50%; background:#fff; }
.timeline__step.is-done { color:#15803d; }
.timeline__step.is-done::before { background:#86efac; }
.timeline__step.is-done .timeline__marker { border-color:#15803d; background:#15803d; }
.timeline__step.is-current { color:#0e7490; }
.timeline__step.is-current .timeline__marker { border-color:#0e7490; box-shadow:0 0 0 4px #ecfeff; }

/* 2x2 context grid. */
.context-grid { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:10px; margin:20px 0 0; }
.context-cell { display:flex; flex-direction:column; gap:6px; padding:12px 14px; background:#f8fafc; border:1px solid #e2e8f0; border-radius:10px; }
.context-cell__label { color:#64748b; font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:.05em; }
.context-cell__value { color:#0f172a; font-size:14px; font-weight:600; line-height:1.5; overflow-wrap:anywhere; }

/* Reviewer note reads as a quotation, not a grey box. */
.note-block { margin:18px 0 0; padding:14px 16px; background:#f8fafc; border-left:3px solid #0e7490; border-radius:0 10px 10px 0; }
.note-block__label { display:block; margin-bottom:6px; color:#64748b; font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:.05em; }
.note-block__body { margin:0; color:#1e293b; font-size:14px; line-height:1.7; white-space:pre-wrap; overflow-wrap:anywhere; }

.detail-actions { position:sticky; bottom:0; display:flex; flex-wrap:wrap; gap:10px; margin-top:auto; padding:16px 0; background:linear-gradient(to bottom, rgb(255 255 255 / 0%), #fff 28%); }
.detail-actions .el-button { min-height:38px; padding:0 16px; border-radius:8px; }

@media (max-width: 1024px) {
  .metric-row { grid-template-columns:repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 768px) {
  .context-grid { grid-template-columns:minmax(0, 1fr); }
  .metric-row { grid-template-columns:repeat(2, minmax(0, 1fr)); }
  .page-title { align-items:flex-start; flex-wrap:wrap; }
  .title-main { font-size:24px; }
  .refresh-button { margin-left:0; }
}
@media (prefers-reduced-motion: reduce) {
  .feedback-table-card :deep(.el-table__row) { transition:none; }
}
</style>
