<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import { ElMessage } from 'element-plus';
import { ArrowLeft, BookOpenText, CircleCheckBig, ClipboardCheck, Download, FileSearch, FileText, History, Play, Search, Upload } from '@vben/icons';

import { baseRequestClient } from '#/api/request';
import { getRuleNameEnglish, getRuleTypeLabel } from '#/config/rule-type';
import {
  alignFeiJianResultsApi,
  buildFeiJianAuditTaskApi,
  confirmFeiJianImportApi,
  downloadFeiJianExampleApi,
  getFeiJianReplayReadinessApi,
  uploadFeiJianFileApi,
} from '#/api/feijian';
import { getTaskResultListApi } from '#/api/result';
import {
  createTaskApi,
  executeTaskApi,
  getDemoCaseListApi,
  getRuleListApi,
} from '#/api/task';
import AuditDetail from '#/views/result/AuditDetail.vue';

type Mode = 'case' | 'replay';
type ReviewAction = 'system_feedback' | 'violation_appeal';
const router = useRouter();
const route = useRoute();
interface RuleItem { id: number; drug_name?: string; drugName?: string; description?: string; type: string; rule_code?: string }
interface DemoCase { hospitalization_id: string; patient_name?: string }
interface TaskRun { id: number; name: string; status: string; hospitalization_ids?: string[]; selectedSchemas?: string[]; rules?: any[] }

const mode = computed<Mode>(() => route.name === 'HistoricalInspectionReplay' ? 'replay' : 'case');
const pageTitle = computed(() => mode.value === 'replay' ? 'External Audit Finding Verification' : 'Task Execution');
const openInspectionReplay = () => {
  void router.push('/task/historical-replay');
};
const cases = ref<DemoCase[]>([]);
const rules = ref<RuleItem[]>([]);
const selectedCases = ref<string[]>([]);
const selectedRuleIds = ref<number[]>([]);
const ruleSearch = ref('');
const loadingSetup = ref(false);
const uploadingCase = ref(false);
const running = ref(false);
const activeTask = ref<TaskRun | null>(null);
const activeRunMode = ref<Mode | null>(null);
const resultRows = ref<any[]>([]);
const activeCaseId = ref('');
const activeResultId = ref<number | string>('');
const caseDetailOpen = ref(false);
let poller: number | undefined;

const replayFile = ref<File | null>(null);
const replayBatch = ref<any | null>(null);
const replayAnalysis = ref<any | null>(null);
const replayColumnMapping = ref<Record<string, string>>({});
const replayImporting = ref(false);
const replayRunning = ref(false);
const alignment = ref<any | null>(null);
const replayReadiness = ref<any | null>(null);
const replayError = ref('');
const replayUploadKey = ref(0);
const medicalRecordOpen = ref(false);
const medicalRecordLoading = ref(false);
const medicalRecord = ref<any | null>(null);
const reviewRequestOpen = ref(false);
const reviewRow = ref<any | null>(null);
const reviewNote = ref('');
const reviewAction = ref<ReviewAction>('violation_appeal');
const submittingReview = ref(false);

const supportedTypes = new Set(['超限定用药', '超标准收费', '超频次收费', '重复收费']);
function isCompiledRule(rule: RuleItem) {
  return Boolean(String(rule.rule_code ?? '').trim());
}
const selectedRules = computed(() => rules.value.filter(
  (item) => selectedRuleIds.value.includes(item.id) && isCompiledRule(item),
));
const filteredRules = computed(() => {
  const query = ruleSearch.value.trim().toLowerCase();
  return query ? rules.value.filter((rule) => [rule.drug_name, rule.drugName, labelRule(rule), rule.description, rule.type, labelRuleType(rule)].join(' ').toLowerCase().includes(query)) : rules.value;
});
const selectableFilteredRules = computed(() => filteredRules.value.filter(isCompiledRule));
const allVisibleRulesSelected = computed(() => (
  selectableFilteredRules.value.length > 0
  && selectableFilteredRules.value.every((rule) => selectedRuleIds.value.includes(rule.id))
));
// Audited cases must be derived from the task payload, NOT from the result rows:
// a case that produced zero violations still has no row in `resultRows`, which
// previously made the header report "0 cases" even though cases were executed.
const auditedCases = computed(() => {
  const taskCases = activeTask.value?.hospitalization_ids;
  if (Array.isArray(taskCases) && taskCases.length) return new Set(taskCases.map(normalizeId)).size;
  if (resultRows.value.length) return new Set(resultRows.value.map((row) => row.hospitalization_id)).size;
  return selectedCases.value.length;
});
// Rules actually dispatched for the current run. Prefer the rules attached to
// the task itself; the checkbox state can drift after the run started.
const executedRuleCount = computed(() => {
  const taskRules = activeTask.value?.rules;
  if (Array.isArray(taskRules) && taskRules.length) return taskRules.length;
  if (selectedRuleIds.value.length) return selectedRuleIds.value.length;
  return activeTask.value?.selectedSchemas?.length ?? 0;
});
// Rules that were selected but carry no executable code. The backend rule
// engine skips these, so a run built only from such rules always returns zero
// violations. Surfacing this keeps "0 violations" from looking like a clean pass.
const nonExecutableRuleCount = computed(() =>
  selectedRules.value.filter((rule) => !String(rule.rule_code ?? '').trim()).length,
);
const executionProgress = computed(() => activeTask.value?.status === 'completed' ? 100 : activeTask.value?.status === 'failed' ? 100 : activeTask.value?.status === 'running' ? 60 : 15);
const replayMappings = computed(() => replayAnalysis.value?.analysis?.mappings || []);
const replayColumns = computed(() => replayAnalysis.value?.analysis?.columns || []);
const replayUploadState = computed(() => {
  if (replayImporting.value) return 'analyzing';
  if (replayBatch.value) return 'completed';
  return replayFile.value ? 'selected' : 'empty';
});

function labelRule(rule: RuleItem) {
  const raw = rule.drugName || rule.drug_name || '';
  return getRuleNameEnglish(raw) || raw || 'Unnamed rule';
}
function labelRuleType(rule: RuleItem) { return getRuleTypeLabel(rule.type) || rule.type; }

/**
 * Rule types carry a clinical severity, so they get a status tone rather
 * than a neutral one. The tone is a MODIFIER on the neutral chip - the
 * chip keeps its own shape and the colour sits on a soft background, so
 * the list does not turn into a row of saturated blocks.
 */
const RULE_TYPE_TONE: Record<string, string> = {
  超限定用药: 'warn',
  超频次收费: 'warn',
  超标准收费: 'violation',
  重复收费: 'violation',
  过度医疗: 'review',
  其他: 'neutral',
};
function ruleTypeTone(rule: RuleItem) {
  return RULE_TYPE_TONE[rule.type] || 'neutral';
}
function displayTaskName(task?: TaskRun | null) {
  const name = task?.name || 'Audit run';
  return /飞检自动审查/.test(name) ? 'Historical Inspection Replay' : name;
}
function alignmentStatus(row: any) {
  const labels: Record<string, string> = {
    matched: 'Matched', disagreement: 'Disagreement', not_evaluated: 'Not Evaluated',
    partial: 'Disagreement', unmatched: 'Disagreement', 'system-only': 'System Only',
  };
  return labels[row?.comparisonStatus || row?.matchStatus] || row?.matchStatusLabel || 'Unknown';
}
function alignmentTagType(row: any) {
  const status = row?.comparisonStatus || row?.matchStatus;
  if (status === 'matched') return 'success';
  if (status === 'not_evaluated') return 'info';
  if (status === 'system-only') return 'warning';
  return 'danger';
}
function readinessStatus(status: string) {
  const labels: Record<string, string> = {
    ready: 'Ready', case_unavailable: 'Case Unavailable', rule_unavailable: 'Rule Unavailable',
    case_and_rule_unavailable: 'Case & Rule Unavailable',
  };
  return labels[status] || 'Not Evaluated';
}
function toggleAllCases() {
  selectedCases.value = selectedCases.value.length === cases.value.length
    ? [] : cases.value.map((item) => item.hospitalization_id);
}
function toggleVisibleRules() {
  const visibleIds = selectableFilteredRules.value.map((rule) => rule.id);
  const allSelected = visibleIds.length > 0 && visibleIds.every((id) => selectedRuleIds.value.includes(id));
  selectedRuleIds.value = allSelected
    ? selectedRuleIds.value.filter((id) => !visibleIds.includes(id))
    : [...new Set([...selectedRuleIds.value, ...visibleIds])];
}
function normalizeId(value: string) { return value.includes(':') ? value.split(':').pop()!.trim() : value.trim(); }
function taskResponse(value: any) { return value?.data || value; }

async function uploadCase(file: any) {
  if (!file?.raw || uploadingCase.value) return;
  const form = new FormData();
  form.append('file', file.raw);
  uploadingCase.value = true;
  try {
    // NOTE: baseRequestClient defaults to 'Content-Type: application/json;charset=utf-8'.
    // Axios 1.x then serializes FormData via formDataToJSON (File -> {}), so the
    // Django view never receives request.FILES. Override the header per request
    // so the browser can set the multipart boundary itself.
    const response = await baseRequestClient.post<any>('/cases/upload/', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    const item = response.data as DemoCase;
    cases.value.push(item);
    selectedCases.value = [...new Set([...selectedCases.value, item.hospitalization_id])];
    ElMessage.success('Medical record uploaded and selected.');
  } catch (error: any) {
    ElMessage.error(error?.response?.data?.error || 'Unable to upload the medical record.');
  } finally { uploadingCase.value = false; }
}

async function loadSetup() {
  loadingSetup.value = true;
  try {
    const [demoCases, allRules] = await Promise.all([getDemoCaseListApi(), getRuleListApi({ paginate: 'false' })]);
    cases.value = (demoCases || [])
      .map((item: DemoCase) => ({ ...item, hospitalization_id: normalizeId(item.hospitalization_id) }))
      .sort((a: DemoCase, b: DemoCase) =>
        Number(b.hospitalization_id === 'ZY00002314') - Number(a.hospitalization_id === 'ZY00002314'));
    rules.value = Array.isArray(allRules) ? allRules.filter((rule) => supportedTypes.has(rule.type)) : [];
    const compiledRuleIds = new Set(rules.value.filter(isCompiledRule).map((rule) => rule.id));
    selectedRuleIds.value = selectedRuleIds.value.filter((id) => compiledRuleIds.has(id));
    if (!selectedCases.value.length && cases.value.length) {
      const defaultCase = cases.value.find((item) => item.hospitalization_id === 'ZY00002314') || cases.value[0];
      if (defaultCase) selectedCases.value = [defaultCase.hospitalization_id];
    }
    if (!selectedRuleIds.value.length && compiledRuleIds.size) {
      const defaultRule = rules.value.find(
        (rule) => isCompiledRule(rule)
          && labelRule(rule).trim().toLowerCase() === 'entecavir oral solution',
      ) || rules.value.find(isCompiledRule);
      if (defaultRule) selectedRuleIds.value = [defaultRule.id];
    }
  } catch {
    ElMessage.error('Unable to load demo cases or the rule library.');
  } finally { loadingSetup.value = false; }
}

async function loadTaskResults(taskId: number | string) {
  const response = await getTaskResultListApi({ task_id: taskId, page: 1, page_size: 500 });
  resultRows.value = response.data?.results || [];
  caseDetailOpen.value = false;
  const first = resultRows.value[0];
  activeCaseId.value = first?.hospitalization_id || activeTask.value?.hospitalization_ids?.[0] || '';
  activeResultId.value = first?.id || '';
}

function stopPolling() { if (poller) window.clearInterval(poller); poller = undefined; }
async function refreshActiveTask() {
  const currentTask = activeTask.value;
  if (!currentTask) return;
  try {
    const response = await baseRequestClient.get<any>(`/tasks/${currentTask.id}/`);
    const refreshedTask = taskResponse(response) as TaskRun;
    activeTask.value = refreshedTask;
    if (refreshedTask.status === 'completed' || refreshedTask.status === 'failed') {
      stopPolling();
      running.value = false;
      replayRunning.value = false;
      await loadTaskResults(refreshedTask.id);
      if (activeRunMode.value === 'replay' && replayBatch.value) await loadAlignment();
    }
  } catch {
    stopPolling();
    running.value = false;
    replayRunning.value = false;
  }
}
function startPolling() { stopPolling(); void refreshActiveTask(); poller = window.setInterval(() => void refreshActiveTask(), 2500); }

async function runCaseAudit() {
  const unavailableRuleIds = selectedRuleIds.value.filter(
    (id) => !rules.value.some((rule) => rule.id === id && isCompiledRule(rule)),
  );
  if (unavailableRuleIds.length) {
    selectedRuleIds.value = selectedRuleIds.value.filter((id) => !unavailableRuleIds.includes(id));
    return ElMessage.warning('Uncompiled rules cannot be used. Compile them before starting an audit.');
  }
  if (!selectedCases.value.length || !selectedRules.value.length) return ElMessage.warning('Select at least one case and one rule.');
  running.value = true;
  activeRunMode.value = 'case';
  activeTask.value = null;
  resultRows.value = [];
  activeCaseId.value = '';
  activeResultId.value = '';
  try {
    const schemas = [...new Set(selectedRules.value.map((rule) => rule.type))];
    const response = await createTaskApi({
      name: `Demo audit · ${new Date().toLocaleString('en-US', { hour12: false })}`,
      hospitalization_ids: selectedCases.value.map(normalizeId),
      mdc_org_cd: '', rule_ids: selectedRules.value.map((rule) => rule.id),
      selectedSchemas: schemas, selected_schemas: schemas,
      repeatChargingChildCodes: [], repeatChargingPairs: [],
    });
    activeTask.value = taskResponse(response);
    await executeTaskApi(activeTask.value!.id);
    activeTask.value = { ...activeTask.value!, status: 'pending' };
    ElMessage.success('Audit queued. Results will appear here when execution completes.');
    startPolling();
  } catch (error: any) {
    running.value = false;
    ElMessage.error(error?.response?.data?.rule_ids?.[0] || error?.response?.data?.error || 'Unable to start the audit.');
  }
}

async function downloadReplayExample() {
  const blob = await downloadFeiJianExampleApi('1');
  const url = URL.createObjectURL(blob); const link = document.createElement('a');
  link.href = url; link.download = 'Historical Audit Results 1.xlsx';
  link.click(); URL.revokeObjectURL(url);
}

const replayFieldLabels: Record<string, string> = {
  hospitalization_no: 'Hospitalization ID', patient_name: 'Patient Name',
  hospital_name: 'Medical Institution', admission_date: 'Admission Date',
  discharge_date: 'Discharge Date', issue_category: 'Issue Category',
  issue_description: 'Issue Description', involved_amount: 'Involved Amount',
  audit_org: 'Inspection Agency', audit_date: 'Inspection Date',
};

function selectReplayFile(file: any) {
  if (replayRunning.value) return ElMessage.warning('Wait for the current replay to finish before replacing its file.');
  if (!file?.raw) return;
  replayFile.value = file.raw;
  replayAnalysis.value = null;
  replayBatch.value = null;
  replayReadiness.value = null;
  replayError.value = '';
  alignment.value = null;
  resultRows.value = [];
  activeTask.value = null;
  activeRunMode.value = null;
  activeCaseId.value = '';
  activeResultId.value = '';
  replayUploadKey.value += 1;
}

async function analyzeReplayFile() {
  if (!replayFile.value) return ElMessage.warning('Choose an inspection Excel file first.');
  replayImporting.value = true; replayError.value = ''; alignment.value = null; replayAnalysis.value = null; replayBatch.value = null; replayReadiness.value = null;
  try {
    const uploaded = await uploadFeiJianFileApi(replayFile.value);
    replayAnalysis.value = uploaded;
    replayColumnMapping.value = {};
    for (const item of uploaded.analysis.mappings || []) replayColumnMapping.value[item.field_key] = item.column_name;
    ElMessage.success('File analyzed. Review the detected column mapping before importing.');
  } catch (error: any) {
    replayError.value = error?.response?.data?.error || error?.message || 'Unable to analyze the inspection file.';
    ElMessage.error(replayError.value);
  } finally { replayImporting.value = false; }
}

async function confirmReplayImport() {
  const analysis = replayAnalysis.value;
  if (!analysis) return;
  replayImporting.value = true;
  try {
    const confirmed = await confirmFeiJianImportApi({
      batch_id: analysis.batch.id,
      column_mapping: replayColumnMapping.value,
    });
    replayBatch.value = confirmed.batch;
    replayAnalysis.value = null;
    replayReadiness.value = await getFeiJianReplayReadinessApi(confirmed.batch.id);
    ElMessage.success(`Imported ${confirmed.summary.success} historical inspection records.`);
  } catch (error: any) {
    replayError.value = error?.response?.data?.error || error?.message || 'Unable to import the inspection file.';
    ElMessage.error(replayError.value);
  } finally { replayImporting.value = false; }
}

async function runReplay() {
  if (!replayBatch.value) return ElMessage.warning('Import a historical inspection file first.');
  if (!replayReadiness.value?.summary?.ready) return ElMessage.warning('No historical findings are ready to execute. Review unavailable records below.');
  replayRunning.value = true; activeRunMode.value = 'replay'; activeTask.value = null; resultRows.value = []; alignment.value = null; activeCaseId.value = ''; activeResultId.value = '';
  try {
    const response = await buildFeiJianAuditTaskApi(replayBatch.value.id, { execute: true });
    activeTask.value = response.task;
    ElMessage.success(`Replay queued for ${response.hospitalization_count} cases.`);
    startPolling();
  } catch (error: any) {
    replayRunning.value = false;
    ElMessage.error(error?.response?.data?.error || 'Unable to start the inspection replay.');
  }
}

async function loadAlignment() {
  if (!replayBatch.value || !activeTask.value) return;
  try { alignment.value = await alignFeiJianResultsApi(replayBatch.value.id, { task_id: activeTask.value.id, page: 1, page_size: 100 }); }
  catch { ElMessage.warning('The audit finished, but historical alignment could not be loaded.'); }
}

async function openMedicalRecord(row: any) {
  reviewRow.value = row;
  medicalRecordOpen.value = true;
  medicalRecordLoading.value = true;
  medicalRecord.value = null;
  try {
    const response = await baseRequestClient.get<any>('/cases/patient-case/', {
      params: { hospitalization_id: row.hospitalizationNo, task_id: activeTask.value?.id },
    });
    medicalRecord.value = taskResponse(response);
  } catch (error: any) {
    ElMessage.error(error?.response?.data?.error || 'Unable to load the original medical record.');
  } finally {
    medicalRecordLoading.value = false;
  }
}

const reviewActionCopy = computed(() => reviewAction.value === 'violation_appeal' ? {
  title: 'Submit Violation Appeal',
  description: 'RuleFlow is correct and the historical violation should be reconsidered.',
  noteLabel: 'Appeal reason',
  placeholder: 'Explain why the medical record supports the RuleFlow decision.',
  submitLabel: 'Submit Appeal',
} : {
  title: 'Submit System Feedback',
  description: 'The historical finding is correct and the RuleFlow decision needs review.',
  noteLabel: 'Feedback',
  placeholder: 'Describe the evidence the system missed or interpreted incorrectly.',
  submitLabel: 'Submit Feedback',
});

function openReviewRequest(action: ReviewAction) {
  reviewAction.value = action;
  reviewNote.value = '';
  medicalRecordOpen.value = false;
  reviewRequestOpen.value = true;
}

async function submitReviewRequest() {
  if (!replayBatch.value || !reviewRow.value?.feijianRecordId) return;
  if (!reviewNote.value.trim()) return ElMessage.warning(`${reviewActionCopy.value.noteLabel} is required.`);
  submittingReview.value = true;
  try {
    await baseRequestClient.post(`/feijian/import-batches/${replayBatch.value.id}/review-requests/`, {
      raw_record_id: reviewRow.value.feijianRecordId,
      audit_task_id: activeTask.value?.id,
      comparison_status: reviewRow.value.comparisonStatus || reviewRow.value.matchStatus,
      request_type: reviewAction.value,
      note: reviewNote.value.trim(),
    });
    reviewRequestOpen.value = false;
    ElMessage.success(reviewAction.value === 'violation_appeal'
      ? 'Violation appeal submitted. Status: Under Review.'
      : 'System feedback submitted. Status: Under Review.');
  } catch (error: any) {
    ElMessage.error(error?.response?.data?.error || 'Unable to submit the manual review request.');
  } finally {
    submittingReview.value = false;
  }
}

function chooseResult(row: any) { activeCaseId.value = row.hospitalization_id; activeResultId.value = row.id; caseDetailOpen.value = true; }
function openResultDetail(hospitalizationId: string, resultId: number | string) {
  activeCaseId.value = hospitalizationId;
  activeResultId.value = resultId;
  caseDetailOpen.value = true;
}
function resultRuleName(row: any) {
  const name = row.rule?.drug_name || row.rule?.drugName || '';
  return getRuleNameEnglish(name) || name || 'Rule';
}
function findingSummary(row: any) {
  const evidence = row.audit_evidence || {};
  const ids = [...(evidence.failed_atomic_ids || []), ...(evidence.insufficient_atomic_ids || [])];
  const conditions = ids.map((id: string) => evidence.atomic_results?.[id]).filter(Boolean);
  const metric = conditions.map((item: any) => item.metrics).find((item: any) => item?.kind);
  if (metric?.kind === 'frequency_limit' && metric.actual_quantity != null && metric.allowed_quantity != null && metric.window_days != null) {
    return `${metric.actual_quantity} charges in ${metric.window_days} days (limit: ${metric.allowed_quantity})`;
  }
  if (metric?.kind === 'surcharge_limit' && metric.actual_surcharge != null && metric.allowed_maximum != null) {
    return `Surcharge ¥${metric.actual_surcharge} (limit: ¥${metric.allowed_maximum})`;
  }
  if (metric?.kind === 'same_day_relation' && metric.overlapping_dates?.length) {
    return `Related charges on ${metric.overlapping_dates.join(', ')}`;
  }
  const summaries = conditions.map((item: any) => {
    const description = String(item.normalized_constraint || '').trim();
    if (!description || /[\u3400-\u9fff]/.test(description)) return '';
    const diagnosis = description.match(/^The patient has (?:a )?diagnosis of (.+?)\.?$/i);
    if (diagnosis && item.status === 'unsatisfied') return `Required diagnosis not found: ${diagnosis[1]}`;
    return `${item.status === 'insufficient_evidence' ? 'Insufficient evidence' : 'Requirement not met'}: ${description.replace(/\.$/, '')}`;
  }).filter(Boolean);
  return summaries.length ? summaries.join('; ') : 'See finding details';
}

onMounted(loadSetup);
onUnmounted(stopPolling);
</script>

<template>
  <div class="workbench">
    <header class="workbench-header">
      <span class="workbench-header__icon" aria-hidden="true"><ClipboardCheck :size="24" :stroke-width="1.75" /></span>
      <div class="workbench-header__copy">
        <h1>{{ pageTitle }}</h1>
        <p v-if="mode === 'replay'" class="workbench-header__subtitle">Re-execute matched rules on the corresponding EMRs and compare RuleFlow outputs with externally reported audit findings.</p>
      </div>
      <div v-if="mode === 'case'" class="workbench-header__actions">
        <el-button class="historical-upload-button" @click="openInspectionReplay">
          <Upload :size="15" :stroke-width="1.8" aria-hidden="true" />
          Verify External Findings
        </el-button>
      </div>
    </header>
    <section v-if="mode === 'case'" class="config-card" v-loading="loadingSetup">
      <div class="config-grid">
        <div class="config-panel config-panel--cases">
          <div class="section-heading">
            <div class="section-heading__title">
              <span class="panel-icon panel-icon--clinical" aria-hidden="true"><FileText :size="19" :stroke-width="1.75" /></span>
              <h2>Demo Cases</h2>
            </div>
          </div>
          <p class="section-heading__desc">Select demo cases or upload your own medical records.</p>
          <el-checkbox-group v-model="selectedCases" class="choice-list case-list">
            <el-checkbox v-for="item in cases" :key="item.hospitalization_id" :label="item.hospitalization_id" class="choice-item" :class="{ 'is-selected': selectedCases.includes(item.hospitalization_id) }">
              <span class="case-item__id">{{ item.hospitalization_id }}</span>
              <span v-if="item.patient_name" class="case-item__name">{{ item.patient_name }}</span>
            </el-checkbox>
          </el-checkbox-group>
          <el-empty v-if="!loadingSetup && cases.length === 0" description="No demo cases available" :image-size="72" />
          <div class="panel-actions">
            <el-upload :auto-upload="false" :show-file-list="false" accept=".json,application/json" :on-change="uploadCase" :disabled="uploadingCase" class="case-upload"><el-button class="compact-action" :loading="uploadingCase"><Upload :size="15" :stroke-width="1.8" aria-hidden="true" />Upload Case</el-button></el-upload>
            <el-button class="compact-action" @click="toggleAllCases">{{ selectedCases.length === cases.length && cases.length ? 'Clear' : 'Select all' }}</el-button>
          </div>
        </div>
        <div class="config-panel config-panel--rules">
          <div class="section-heading">
            <div class="section-heading__title">
              <span class="panel-icon panel-icon--clinical" aria-hidden="true"><BookOpenText :size="19" :stroke-width="1.75" /></span>
              <h2>Rule Library</h2>
            </div>
            <el-input v-model="ruleSearch" placeholder="Search rules" clearable class="rule-search rule-search--header"><template #prefix><Search :size="16" aria-hidden="true" /></template></el-input>
          </div>
          <p class="section-heading__desc">Select existing rules or add new rules.</p>
          <el-checkbox-group v-model="selectedRuleIds" class="choice-list rule-list">
            <el-checkbox v-for="rule in filteredRules" :key="rule.id" :label="rule.id" :disabled="!isCompiledRule(rule)" class="choice-item choice-item--rule" :class="{ 'is-selected': selectedRuleIds.includes(rule.id), 'is-uncompiled': !isCompiledRule(rule) }">
              <strong>{{ labelRule(rule) }}</strong>
              <span class="rule-card__meta">
                <span class="rule-type" :class="`rule-type--${ruleTypeTone(rule)}`">{{ labelRuleType(rule) }}</span>
                <span v-if="!isCompiledRule(rule)" class="rule-compile-status">Not compiled</span>
              </span>
            </el-checkbox>
          </el-checkbox-group>
          <el-empty v-if="!loadingSetup && filteredRules.length === 0" description="No rules match the current search" :image-size="72" />
          <div class="panel-actions">
            <el-button class="compact-action" @click="router.push('/rule-discovery/entry')">Add Rule</el-button>
            <el-button class="compact-action" :disabled="selectableFilteredRules.length === 0" @click="toggleVisibleRules">{{ allVisibleRulesSelected ? 'Clear visible' : 'Select all' }}</el-button>
          </div>
        </div>
      </div>
      <div class="config-footer">
        <div class="config-footer__counts">
          <span class="count"><i class="count__mark" aria-hidden="true"></i><b>{{ selectedCases.length }}</b> case{{ selectedCases.length === 1 ? '' : 's' }}</span>
          <span class="count count--rules"><i class="count__mark" aria-hidden="true"></i><b>{{ selectedRules.length }}</b> rule{{ selectedRules.length === 1 ? '' : 's' }} selected</span>
        </div>
        <el-button class="run-audit-button" type="primary" :loading="running" :disabled="!selectedCases.length || !selectedRules.length" @click="runCaseAudit"><Play v-if="!running" :size="16" aria-hidden="true" />Run Audit</el-button>
      </div>
    </section>

    <section v-else class="config-card replay-card">
      <div class="replay-content-row">
      <el-upload :key="replayUploadKey" class="replay-uploader" :auto-upload="false" :show-file-list="false" accept=".xlsx,.xls" :disabled="replayRunning" :on-change="selectReplayFile">
        <div v-if="replayUploadState === 'empty'" class="upload-empty">
          <span class="upload-icon"><Upload :size="22" :stroke-width="1.75" aria-hidden="true" /></span>
          <div class="upload-empty__copy">
            <strong>Upload External Audit Findings</strong>
            <span>Upload an Excel file (.xlsx) containing findings from external inspections, manual reviews, or other audit systems.</span>
          </div>
          <el-button>Choose File</el-button>
        </div>
        <div v-else class="upload-file-row"><span class="upload-icon"><FileText :size="22" aria-hidden="true" /></span><div class="file-meta"><el-tooltip :content="replayFile?.name" placement="top"><strong>{{ replayFile?.name }}</strong></el-tooltip><span v-if="replayUploadState === 'analyzing'">Analyzing file…</span><span v-else-if="replayUploadState === 'completed'">Analysis completed · {{ replayBatch?.success_count || 0 }} historical records imported</span><span v-else>Ready to analyze</span></div><div class="file-actions"><el-button :disabled="replayImporting || replayRunning">Replace</el-button><el-button v-if="replayUploadState === 'selected'" type="primary" :loading="replayImporting" @click.stop="analyzeReplayFile">Analyze File</el-button></div></div>
      </el-upload>
        <div class="replay-heading__actions">
          <el-button class="download-example" @click="downloadReplayExample"><Download :size="16" aria-hidden="true" />Download Example</el-button>
        </div>
      </div>
      <p v-if="replayError" class="replay-error">{{ replayError }}</p>
      <div v-if="replayAnalysis" class="mapping-review">
        <div class="mapping-review__heading">
          <span class="panel-icon panel-icon--clinical" aria-hidden="true"><FileSearch :size="18" :stroke-width="1.75" /></span>
          <h3>Review Column Mapping</h3>
        </div>
        <p class="mapping-review__desc">System recommendations are preselected. Adjust any mapping before importing.</p>
        <el-table :data="replayMappings" size="small" max-height="260"><el-table-column label="Required field" min-width="180"><template #default="{ row }">{{ replayFieldLabels[row.field_key] || row.field_label || row.field_key }}</template></el-table-column><el-table-column label="Spreadsheet column" min-width="240"><template #default="{ row }"><el-select v-model="replayColumnMapping[row.field_key]" placeholder="Not mapped" clearable style="width: 100%"><el-option v-for="column in replayColumns" :key="column" :label="column" :value="column" /></el-select></template></el-table-column><el-table-column label="Detection" width="130"><template #default="{ row }">{{ row.method }} · {{ Math.round(row.confidence * 100) }}%</template></el-table-column></el-table><div class="mapping-actions"><el-button @click="replayAnalysis = null">Cancel</el-button><el-button type="primary" :loading="replayImporting" @click="confirmReplayImport">Confirm Import</el-button></div>
      </div>
      <div v-if="replayBatch" class="replay-preview">
        <div v-if="replayReadiness" class="readiness-counts">
          <div class="readiness-count readiness-count--total">
            <span class="readiness-count__label">Historical records</span>
            <b class="readiness-count__value">{{ replayReadiness.summary.historicalRecords }}</b>
          </div>
          <div class="readiness-count readiness-count--ready">
            <span class="readiness-count__label">Ready to execute</span>
            <b class="readiness-count__value">{{ replayReadiness.summary.ready }}</b>
          </div>
          <div class="readiness-count readiness-count--blocked">
            <span class="readiness-count__label">Unavailable</span>
            <b class="readiness-count__value">{{ replayReadiness.summary.unavailable }}</b>
          </div>
        </div>
        <el-button type="primary" :disabled="!replayReadiness?.summary?.ready" :loading="replayRunning" @click="runReplay">Verify Findings</el-button>
      </div>
      <el-collapse v-if="replayReadiness?.summary?.unavailable" class="unavailable-list"><el-collapse-item title="Unavailable historical records"><el-table :data="replayReadiness.items.filter((item: any) => item.status !== 'ready')" size="small"><el-table-column prop="hospitalizationNo" label="Hospitalization ID" width="180" /><el-table-column label="Status" width="190"><template #default="{ row }">{{ readinessStatus(row.status) }}</template></el-table-column><el-table-column prop="reason" label="Reason" min-width="360" /></el-table></el-collapse-item></el-collapse>
    </section>

    <section v-if="activeTask && activeRunMode === mode && activeTask.status !== 'completed'" class="run-status"><div class="run-status__heading"><span class="panel-icon"><ClipboardCheck :size="18" aria-hidden="true" /></span><div><strong>{{ displayTaskName(activeTask) }}</strong><span>Task #{{ activeTask.id }}</span></div><el-tag size="small" :type="activeTask.status === 'failed' ? 'danger' : 'info'">{{ activeTask.status }}</el-tag></div><el-progress :percentage="executionProgress" :status="activeTask.status === 'failed' ? 'exception' : undefined" :indeterminate="activeTask.status === 'pending' || activeTask.status === 'running'" /></section>

    <section v-if="mode === 'replay' && alignment" class="alignment-summary"><h2><History :size="18" aria-hidden="true" />Historical Comparison Summary</h2><div class="summary-grid summary-grid--replay"><div><span>Historical records</span><strong>{{ alignment.summary.total }}</strong></div><div><span>Matched</span><strong>{{ alignment.summary.matched }}</strong></div><div><span>Disagreement</span><strong>{{ alignment.summary.disagreement }}</strong></div><div><span>Not evaluated</span><strong>{{ alignment.summary.notEvaluated }}</strong></div></div><el-table :data="alignment.items" size="small" max-height="320"><el-table-column prop="hospitalizationNo" label="Hospitalization ID" width="170" /><el-table-column prop="feijianIssue" label="Historical finding" min-width="260" show-overflow-tooltip /><el-table-column label="Comparison status" width="160"><template #default="{ row }"><el-tag size="small" effect="light" :type="alignmentTagType(row)" :class="`alignment-status--${row.comparisonStatus || row.matchStatus}`">{{ alignmentStatus(row) }}</el-tag></template></el-table-column><el-table-column label="Details" min-width="270"><template #default="{ row }">{{ row.comparisonReason || row.matchReasons?.[0] || '—' }}</template></el-table-column><el-table-column label="Evidence" width="180"><template #default="{ row }"><el-button v-if="row.matchStatus === 'matched' && row.systemResultId" link type="primary" @click="openResultDetail(row.hospitalizationNo, row.systemResultId)">View evidence</el-button><el-button v-else-if="row.comparisonStatus === 'disagreement' || row.matchStatus === 'disagreement' || row.matchStatus === 'partial' || row.matchStatus === 'unmatched'" link type="primary" @click="openMedicalRecord(row)">View medical record</el-button><el-button v-else-if="row.systemResultId" link type="primary" @click="openResultDetail(row.hospitalizationNo, row.systemResultId)">View evidence</el-button><span v-else>—</span></template></el-table-column></el-table></section>

    <section v-if="activeTask && activeRunMode === mode && (activeTask.status === 'completed' || resultRows.length)" class="results-section"><div class="results-header"><span class="panel-icon"><FileSearch :size="18" aria-hidden="true" /></span><div><h2>Audit Results</h2><p>{{ auditedCases }} audited case{{ auditedCases === 1 ? '' : 's' }} · {{ executedRuleCount }} executed rule{{ executedRuleCount === 1 ? '' : 's' }} · {{ resultRows.length }} violation{{ resultRows.length === 1 ? '' : 's' }} found</p></div><span v-if="resultRows.length" class="result-count">{{ resultRows.length }} violation{{ resultRows.length === 1 ? '' : 's' }}</span></div>
      <template v-if="resultRows.length">
        <el-table v-if="!caseDetailOpen" :data="resultRows" class="case-results-table" size="small">
          <el-table-column prop="hospitalization_id" label="Hospitalization ID" min-width="150" />
          <el-table-column label="Rule" min-width="190"><template #default="{ row }">{{ resultRuleName(row) }}</template></el-table-column>
          <el-table-column label="Category" min-width="170"><template #default="{ row }">{{ getRuleTypeLabel(row.rule?.type) || row.rule?.type || '—' }}</template></el-table-column>
          <el-table-column label="Finding Summary" min-width="300"><template #default="{ row }"><span class="finding-summary">{{ findingSummary(row) }}</span></template></el-table-column>
          <el-table-column label="Action" width="135"><template #default="{ row }"><el-button link type="primary" @click="chooseResult(row)"><FileSearch :size="15" aria-hidden="true" />View Details</el-button></template></el-table-column>
        </el-table>
        <template v-else><el-button class="back-results" link type="primary" @click="caseDetailOpen = false"><ArrowLeft :size="16" aria-hidden="true" />Back to Results</el-button><AuditDetail v-if="activeCaseId" :key="`${activeTask.id}-${activeResultId}`" embedded condition-record-view :initial-task-id="activeTask.id" :initial-hospitalization-id="activeCaseId" :initial-result-id="activeResultId" /></template>
      </template>
      <div v-else-if="activeTask.status === 'completed'" class="no-violations"><CircleCheckBig :size="22" aria-hidden="true" /><div><strong>No violations detected</strong><p v-if="nonExecutableRuleCount > 0">{{ nonExecutableRuleCount }} of the {{ executedRuleCount }} selected rule{{ executedRuleCount === 1 ? '' : 's' }} ha{{ nonExecutableRuleCount === 1 ? 's' : 've' }} no executable code and {{ nonExecutableRuleCount === 1 ? 'was' : 'were' }} skipped, so this run did not evaluate every rule.</p><p v-else>The audit completed without detecting any violations.</p></div></div>
    </section>

    <el-dialog v-model="medicalRecordOpen" title="Original Medical Record" width="76%"><p class="record-context">Review the source medical record, then decide whether RuleFlow or the historical finding is correct.</p><div v-loading="medicalRecordLoading" class="medical-record"><pre v-if="medicalRecord">{{ JSON.stringify(medicalRecord, null, 2) }}</pre><el-empty v-else-if="!medicalRecordLoading" description="Medical record unavailable" /></div><template #footer><el-button @click="medicalRecordOpen = false">Close</el-button><el-button type="warning" plain :disabled="medicalRecordLoading || !medicalRecord || !reviewRow" @click="openReviewRequest('system_feedback')">System Incorrect · Submit Feedback</el-button><el-button type="primary" :disabled="medicalRecordLoading || !medicalRecord || !reviewRow" @click="openReviewRequest('violation_appeal')">System Correct · Violation Appeal</el-button></template></el-dialog>
    <el-dialog v-model="reviewRequestOpen" :title="reviewActionCopy.title" width="520px"><p class="record-context">{{ reviewActionCopy.description }}</p><el-form label-position="top"><el-form-item label="Review target"><el-input :model-value="`${reviewRow?.hospitalizationNo || ''} · ${reviewRow?.feijianIssue || ''}`" readonly /></el-form-item><el-form-item :label="reviewActionCopy.noteLabel" required><el-input v-model="reviewNote" type="textarea" :rows="5" maxlength="1000" show-word-limit :placeholder="reviewActionCopy.placeholder" /></el-form-item></el-form><template #footer><el-button @click="reviewRequestOpen = false">Cancel</el-button><el-button type="primary" :loading="submittingReview" :disabled="!reviewNote.trim()" @click="submitReviewRequest">{{ reviewActionCopy.submitLabel }}</el-button></template></el-dialog>
  </div>
</template>

<style scoped>
/* =========================================================
   RuleFlow execution workspace.

   Layout contract
   ---------------
   1. .workbench is a full-bleed canvas; every direct child is
      width-capped and centred so panels never stretch past a
      comfortable reading measure.
   2. Every flex / grid container declares its own structural
      properties (display, direction, gap, sizing). Later rules
      may only restate a property - never drop one - otherwise
      the container silently collapses to block layout.
   3. Selection state is carried by the native checkbox plus a
      tinted surface. No inset "spine" shadow.
   ========================================================= */

/* ---------- Canvas ---------- */
.workbench {
  --rf-ink: #0f172a;
  --rf-muted: #64748b;
  --rf-line: #e2e8f0;
  /* The workbench is the page canvas, so it has to reach the bottom
     of the viewport. Without this it only covers its own content and
     the layout wrapper grey shows underneath. */
  min-height: 100%;
  padding: 16px clamp(16px, 2vw, 32px) 32px;
  color: var(--rf-ink);
  background: #f5f7fb;
}
.workbench > .workbench-header,
.workbench > .config-card,
.workbench > .run-status,
.workbench > .alignment-summary,
.workbench > .results-section {
  width: 100%;
  max-width: 1400px;
  margin-inline: auto;
}

/* ---------- Page header ---------- */
.workbench-header {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 56px;
  margin-bottom: 12px;
  padding: 0 0 8px;
  border-bottom: 1px solid #e2e8f0;
}
.workbench-header__icon,
.panel-icon {
  display: grid;
  flex: none;
  place-items: center;
  color: #0e7490;
  background: #ecfeff;
  border: 1px solid #c8eaf0;
}
.workbench-header__icon {
  width: 32px;
  height: 32px;
  border-radius: 8px;
}
.workbench-header h1 {
  margin: 0;
  color: #0f172a;
  font-size: 24px;
  font-weight: 650;
  line-height: 1.18;
  letter-spacing: -0.015em;
}
.workbench-header__copy { min-width: 0; }
.workbench-header__subtitle {
  margin: 3px 0 0;
  color: #64748b;
  font-size: 13px;
  line-height: 19px;
}
.workbench-header__actions {
  display: flex;
  align-items: center;
  margin-left: auto;
}
.historical-upload-button {
  display: inline-flex;
  gap: 6px;
  min-height: 32px;
  align-items: center;
  padding: 0 11px;
  color: #334155;
  background: #fff;
  border-color: #cbd5e1;
  border-radius: 8px;
  font-size: 12px;
  font-weight: 600;
}
.historical-upload-button:hover,
.historical-upload-button:focus-visible {
  color: #1e293b;
  background: #f8fafc;
  border-color: #94a3b8;
}
.workbench-header p {
  margin: 5px 0 0;
  color: #475569;
  font-size: 13px;
  line-height: 20px;
}

.panel-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  margin-top: auto;
  padding-top: 8px;
  border-top: 1px solid #e2e8f0;
}
.panel-actions .el-button {
  min-height: 40px;
  padding: 0 16px;
  border-radius: 8px;
  font-size: 14px;
}
.panel-actions .el-button svg {
  flex: none;
  margin-right: 6px;
}
.panel-actions .case-upload {
  display: inline-flex;
  margin-right: 0;
}
.panel-actions .el-button--primary {
  background: #2563eb;
  border-color: #2563eb;
  font-weight: 600;
}
.panel-actions .el-button--primary:not(.is-disabled):hover {
  background: #1d4ed8;
  border-color: #1d4ed8;
}

/* ---------- Surfaces ---------- */
.config-card,
.run-status,
.alignment-summary,
.results-section {
  margin-top: 0;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  box-shadow: none;
}
.config-card:not(.replay-card) {
  padding: 0;
  background: transparent;
  border: 0;
}
.replay-card {
  display: block;
  padding: 20px;
  background: #fff;
  box-shadow: none;
}
.run-status {
  display: block;
  margin-top: 16px;
  padding: 12px 16px;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
}
.alignment-summary,
.results-section {
  display: block;
  margin-top: 20px;
  padding: 20px;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  box-shadow: none;
}

/* ---------- Setup grid: narrow cases rail + wide rule panel ---------- */
.config-grid {
  display: grid;
  grid-template-columns: minmax(340px, 380px) minmax(0, 1fr);
  grid-auto-rows: 350px;
  gap: 20px;
  align-items: stretch;
}
/* The PANEL surface: white ground, hairline border, no shadow. */
.config-grid > div {
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
  height: 100%;
  min-width: 0;
  padding: 18px;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  box-shadow: none;
}
/* One border tone for the whole setup area: panel frames, case rows,
   rule cards and the search field all use 1px #e2e8f0. */
.config-panel {
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.config-panel--cases {
  min-height: 0;
}
.config-panel--rules {
  height: 100%;
}

/* ---------- Section heading ---------- */
.section-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
}
.section-heading__title {
  display: flex;
  align-items: center;
  gap: 12px;
  flex: 1 1 auto;
  min-width: 0;
}
.section-heading__title h2 {
  margin: 0;
  color: #0f172a;
  font-size: 18px;
  font-weight: 600;
  line-height: 26px;
  letter-spacing: -0.01em;
}
/* The description sits on its own full-width line under the heading row,
   so the title + actions row never has to compete for horizontal space. */
.section-heading__desc {
  margin: 8px 0 0;
  color: #64748b;
  font-size: 13px;
  line-height: 20px;
}
.section-heading__actions {
  display: flex;
  flex: none;
  align-items: center;
  gap: 4px;
}
/* Both panels share one heading structure: title on the left, actions on
   the right, description on its own line below. */
.config-panel--cases .section-heading__actions {
  gap: 6px;
}
.alignment-summary h2,
.results-header h2 {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  margin: 0;
  color: #0f172a;
  font-size: 15px;
  font-weight: 600;
  line-height: 22px;
}
.section-heading h2 svg,
.alignment-summary h2 svg {
  color: #1d4ed8;
}
/* Teal marks clinical context only. Navy is reserved for action, so a
   teal icon never implies something is clickable. */
.panel-icon--clinical {
  color: #0e7490;
  background: #ecfeff;
  border-color: #c8eaf0;
}
.panel-icon {
  color: #0e7490;
  background: #ecfeff;
  border-color: #c8eaf0;
}
.config-grid p,
.replay-card p {
  margin: 5px 0 0;
  color: #64748b;
  font-size: 13px;
  line-height: 20px;
}
.config-grid .section-heading__desc {
  margin: 4px 0 0;
  color: #64748b;
  font-size: 13px;
  line-height: 18px;
}
.section-heading .el-button {
  min-height: 32px;
  padding: 0 4px;
  font-size: 13px;
}
.section-heading .el-button svg,
.config-footer .el-button svg,
.download-example svg,
.back-results svg,
.case-results-table .el-button svg {
  flex: none;
  margin-right: 6px;
}
.case-upload {
  display: inline-flex;
  margin-right: 8px;
}
.compact-action {
  min-height: 30px !important;
  margin: 0 !important;
  padding: 0 10px !important;
  color: #334155 !important;
  background: #fff !important;
  border-color: #cbd5e1 !important;
  border-radius: 7px !important;
  font-size: 12px !important;
}
.compact-action:not(.is-disabled):hover,
.compact-action:not(.is-disabled):focus-visible {
  color: #1e293b !important;
  background: #f8fafc !important;
  border-color: #94a3b8 !important;
}
.run-audit-button {
  min-height: 36px;
  padding: 0 14px;
  border-radius: 8px;
  font-size: 13px;
}
.compact-action :deep(svg) {
  width: 14px;
  height: 14px;
  margin-right: 5px;
}

/* ---------- Choice list: shared structure ---------- */
.choice-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 14px;
}
/* One card treatment for both panels: real 1px border, 10px radius,
   white surface. Selection = tint + border, never a spine. */
.choice-list :deep(.choice-item) {
  box-sizing: border-box;
  width: 100%;
  height: auto;
  margin: 0;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  color: #334155;
  line-height: 20px;
  transition: background-color .14s ease, border-color .14s ease, box-shadow .14s ease;
}
.choice-list :deep(.choice-item:hover) {
  background: #f8fafc;
  border-color: #cbd5e1;
  box-shadow: 0 2px 8px rgb(15 23 42 / 6%);
}
.choice-list :deep(.choice-item.is-selected) {
  background: #eff6ff;
  border-color: #93c5fd;
}
/* Focus handling.
   The card never paints an outline: an outward outline was clipped by the
   scroll container and also appeared on plain mouse clicks, where it
   carried no meaning. Keyboard users get an INSET ring instead - inset
   shadows are never clipped - and Element Plus keeps its own ring on the
   checkbox itself. */
.choice-list :deep(.choice-item) {
  outline: none;
}
.choice-list :deep(.choice-item):has(:focus-visible) {
  border-color: #93c5fd;
  box-shadow: inset 0 0 0 2px rgb(30 64 175 / 45%);
}
.choice-list :deep(.el-checkbox__label) {
  min-width: 0;
  color: #334155;
  font-size: 14px;
}
.choice-list :deep(.choice-item.is-selected .el-checkbox__label) {
  color: #1e40af;
}

/* ---------- Cases rail: single-line rows ---------- */
.case-list {
  flex: 1 1 auto;
  min-height: 0;
  max-height: min(52vh, 560px);
  overflow-y: auto;
  padding: 2px 6px 4px 0;
}
.config-panel--cases .case-list {
  flex: 0 0 auto;
  max-height: 190px;
}
.config-panel--cases .panel-actions {
  margin-top: 8px;
}
.case-list :deep(.choice-item) {
  display: flex;
  align-items: center;
  min-height: 40px;
  padding: 9px 12px;
}
.case-list :deep(.el-checkbox__input) {
  flex: none;
  margin-top: 0;
}
.case-list :deep(.el-checkbox__label) {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex: 1;
}
.case-item__id {
  flex: none;
  font-family: var(--rf-font-mono);
  font-size: 13px;
  letter-spacing: .01em;
}
.case-item__name {
  min-width: 0;
  overflow: hidden;
  color: #64748b;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ---------- Rule library: card grid ---------- */
.rule-search {
  margin-top: 16px;
}
.rule-search--header {
  flex: 0 1 220px;
  width: 220px;
  margin-top: 0;
}
.rule-search :deep(.el-input__wrapper) {
  min-height: 38px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  box-shadow: none;
  transition: border-color .14s ease, box-shadow .14s ease;
}
.rule-search :deep(.el-input__wrapper:hover) {
  border-color: #cbd5e1;
}
.rule-search :deep(.el-input__wrapper.is-focus) {
  border-color: #93c5fd;
  box-shadow: 0 0 0 3px rgb(147 197 253 / 22%);
}
.rule-search :deep(.el-input__prefix) {
  color: #64748b;
}
.rule-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 10px;
  flex: 1 1 auto;
  min-height: 0;
  max-height: min(52vh, 560px);
  margin-top: 12px;
  overflow-y: auto;
  padding: 2px 8px 4px 0;
}
.config-panel--rules .rule-search :deep(.el-input__wrapper) {
  min-height: 36px;
}
.config-panel--rules .rule-list {
  flex: 1 1 auto;
  gap: 8px;
  margin-top: 10px;
  max-height: none;
}
.rule-list :deep(.choice-item) {
  display: flex;
  align-items: flex-start;
  min-height: 58px;
  padding: 9px 11px;
}
.rule-list :deep(.choice-item.is-uncompiled),
.rule-list :deep(.choice-item.is-uncompiled:hover) {
  background: #f8fafc;
  border-color: #e2e8f0;
  box-shadow: none;
  cursor: not-allowed;
}
/* Centre the 14px checkbox box against the 20px first text line. */
.rule-list :deep(.el-checkbox__input) {
  flex: none;
  margin-top: 3px;
}
.rule-list :deep(.el-checkbox__label) {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 3px;
}
.rule-list :deep(.el-checkbox__label strong) {
  color: #0f172a;
  font-size: 14px;
  font-weight: 600;
  line-height: 20px;
  overflow-wrap: anywhere;
}
.rule-list :deep(.choice-item.is-uncompiled .el-checkbox__label strong) {
  color: #64748b;
}
/* The plain sub-line rule must not reach the type chip - the chip sets
   its own colour, so it is scoped out of the generic `span` selector. */
.rule-list :deep(.el-checkbox__label > span:not(.rule-type)) {
  color: #64748b;
  font-size: 12px;
  line-height: 17px;
  overflow-wrap: anywhere;
}
/* The rule type reads as a chip rather than as loose text, so the type
   can be scanned down the column instead of read one rule at a time.
   The chip shape, colour and type come from the shared `.rule-type`
   rule in global.css: a rule category is metadata, not a status, so
   it gets one neutral tone rather than a severity palette. */
.rule-type {
  align-self: flex-start;
}
.rule-card__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}
.rule-compile-status {
  display: inline-flex;
  align-items: center;
  min-height: 20px;
  padding: 1px 7px;
  border: 1px solid #cbd5e1;
  border-radius: 999px;
  color: #475569;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
  white-space: nowrap;
}
.rule-list :deep(.choice-item.is-selected .el-checkbox__label strong) {
  color: #1e40af;
}

/* ---------- Footer: counts -> action ----------
   The footer is a working bar, not a card. It carries no frame of its
   own: an inset surface plus a single hairline on top separates it from
   the selection panels above.

   The counts are not boxed either. Each is a gradient mark plus a label -
   the same mark language the metric band uses in Rule Feedback. The
   gradient carries the tone: the case count fades from neutral slate,
   the rule count from the navy of the action it feeds.
   --------------------------------------------------------------- */
.config-footer {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  min-height: 60px;
  margin-top: 16px;
  padding: 12px 16px;
  color: #475569;
  /* The band keeps no surface of its own - it sits straight on the canvas.
     Structure comes from the two hairlines above and below, in the same
     #e2e8f0 the rest of the page uses for separators, so the strip reads
     as part of the panel it belongs to rather than a block of its own. */
  background: transparent;
  border: 0;
  border-top: 1px solid #e2e8f0;
  border-bottom: 1px solid #e2e8f0;
  border-radius: 0;
  box-shadow: none;
  font-size: 13px;
}
.config-footer__counts {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 18px;
}
.count {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: #64748b;
  font-size: 13px;
  white-space: nowrap;
}
.count__mark {
  width: 2px;
  height: 16px;
  border-radius: 1px;
  background: #cbd5e1;
}
.count b {
  color: #0f172a;
  font-size: 18px;
  font-weight: 600;
  line-height: 1;
  font-variant-numeric: tabular-nums;
}
/* Navy stays reserved for what will actually be executed. */
.count--rules .count__mark {
  background: #1e40af;
}
.count--rules b {
  color: #1e40af;
}
/* The counts are not boxed. Each is a mark plus a label, and the mark
   carries a gradient so the colour reads as continuous rather than as
   a flat block.

   Two earlier attempts used a drawn line across the gap - first a
   tapering `clip-path` band, then a funnel of three strokes converging
   on the action. Both were dropped: over this span the geometry either
   did not read at all or turned into a bowtie, and the space is better
   carried by the marks themselves than by a connector.

   The case mark fades from the neutral slate of a passive count to
   nothing. The rule mark does the same but ends on the navy that
   belongs to the action it feeds. */
.count__mark {
  width: 3px;
  height: 18px;
  border-radius: 2px;
  background: linear-gradient(180deg, #94a3b8 0%, #cbd5e1 100%);
}
.count b {
  color: #0f172a;
  font-size: 18px;
  font-weight: 600;
  line-height: 1;
  font-variant-numeric: tabular-nums;
}
/* Navy stays reserved for what will actually be executed. */
.count--rules .count__mark {
  background: linear-gradient(180deg, #1e40af 0%, #93c5fd 100%);
}
.count--rules b {
  color: #1e40af;
}
.summary-grid strong,
.readiness-counts b {
  font-variant-numeric: tabular-nums;
}
.config-footer .el-button,
.replay-preview > .el-button {
  min-height: 40px;
  padding: 0 18px;
  border-radius: 8px;
  font-size: 14px;
}
/* The mapping actions sit on their own row under the table, separated by
   a hairline so they read as the footer of this block. */
.mapping-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px solid #e2e8f0;
}
.mapping-actions .el-button {
  min-height: 40px;
  padding: 0 16px;
  border-radius: 8px;
  font-size: 14px;
}
.config-footer .el-button {
  flex: none;
  margin-left: auto;
}
.config-footer .el-button--primary,
.replay-preview .el-button--primary,
.mapping-actions .el-button--primary {
  background: #2563eb;
  border-color: #2563eb;
  font-weight: 600;
}
.config-footer .el-button--primary:not(.is-disabled):hover,
.replay-preview .el-button--primary:not(.is-disabled):hover,
.mapping-actions .el-button--primary:not(.is-disabled):hover {
  background: #1d4ed8;
  border-color: #1d4ed8;
}

/* ---------- Historical inspection replay ---------- */
/* The replay heading follows the same recipe as the Case-based Audit
   panels: an icon block plus the title on the left, the action on the
   right, and the description on its own full-width line underneath.

   Previously the button was a direct child of the flex row, so at
   narrow widths it wrapped onto a line of its own and pushed the
   heading to three rows. Giving the title its own flex child and
   pinning the action to the right keeps the two on one row. */
.replay-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
.replay-heading__title {
  display: flex;
  align-items: center;
  gap: 12px;
  flex: 1 1 auto;
  min-width: 0;
}
.replay-heading__title h2 {
  margin: 0;
  color: #0f172a;
  font-size: 18px;
  font-weight: 600;
  line-height: 26px;
  letter-spacing: -0.01em;
}
.replay-heading__actions {
  display: flex;
  flex: none;
  align-items: center;
  gap: 10px;
}
.replay-heading__desc {
  flex: 1 1 auto;
  min-width: 0;
  margin: 0;
  color: #64748b;
  font-size: 13px;
  line-height: 20px;
}
.replay-heading--actions-only { justify-content: flex-end; }
.download-example {
  min-height: 38px;
  padding: 0 12px;
  color: #475569;
  border-color: #cbd5e1;
  border-radius: 8px;
}
.replay-content-row {
  display: flex;
  align-items: center;
  gap: 16px;
  margin-top: 20px;
}
.replay-uploader {
  display: block;
  flex: 1 1 auto;
  min-width: 0;
}
/* Element Plus renders the upload trigger as inline-flex, which lets it
   shrink-wrap to its content. Pinning it to the full width keeps the
   drop zone flush with the panel edges. */
.replay-uploader :deep(.el-upload) {
  display: block;
  width: 100%;
}
.upload-empty,
.upload-file-row {
  display: flex;
  align-items: center;
  width: 100%;
  box-sizing: border-box;
  gap: 14px;
  min-height: 88px;
  padding: 16px 18px;
  background: #f8fafc;
  border: 1px dashed #8aa0bb;
  border-radius: 8px;
  transition: background .14s ease, border-color .14s ease, border-style .14s ease;
}
.upload-empty:hover,
.upload-file-row:hover {
  background: #f0f9fc;
  border-color: #0e7490;
  border-style: solid;
}
.upload-file-row {
  border-style: solid;
  border-color: #c8eaf0;
}
/* The upload zone is an INSET: a recessed grey well that the file is
   dropped into. Its icon is teal, because the historical findings are a
   clinical context - navy stays reserved for things you click to act. */
.upload-icon {
  display: grid;
  flex: 0 0 40px;
  width: 40px;
  height: 40px;
  place-items: center;
  color: #0e7490;
  background: #ecfeff;
  border: 1px solid #c8eaf0;
  border-radius: 8px;
}
.upload-empty > div,
.file-meta {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.upload-empty strong,
.file-meta strong {
  overflow: hidden;
  color: #0f172a;
  font-size: 15px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.upload-empty span,
.file-meta span {
  color: #64748b;
  font-size: 13px;
  line-height: 20px;
}
.file-actions {
  display: flex;
  flex: none;
  align-items: center;
  gap: 8px;
}
.upload-empty .el-button,
.file-actions .el-button {
  min-height: 36px;
  border-radius: 8px;
}
/* The mapping review is a sibling block inside the panel, separated by a
   hairline rule. Its heading mirrors the panel heading: icon block, then
   title, then the description on its own line. */
.mapping-review {
  padding: 20px 0 0;
  border-top: 1px solid #e2e8f0;
}
.mapping-review__heading {
  display: flex;
  align-items: center;
  gap: 12px;
}
.mapping-review__heading h3 {
  margin: 0;
  color: #0f172a;
  font-size: 16px;
  font-weight: 600;
  line-height: 24px;
}
.mapping-review__desc {
  margin: 6px 0 0;
  color: #64748b;
  font-size: 13px;
  line-height: 20px;
}
.mapping-review :deep(.el-table) {
  margin-top: 16px;
}
.mapping-review :deep(.el-table),
.alignment-summary :deep(.el-table),
.results-section :deep(.el-table) {
  margin-top: 16px;
  overflow: hidden;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
}
.mapping-review :deep(.el-table__cell),
.alignment-summary :deep(.el-table__cell),
.results-section :deep(.el-table__cell) {
  border-right: none;
}
.mapping-review :deep(th.el-table__cell),
.alignment-summary :deep(th.el-table__cell),
.results-section :deep(th.el-table__cell) {
  height: 40px;
  color: #64748b;
  background: #f8fafc;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: .01em;
}
.results-section :deep(th.el-table__cell) {
  color: #0f172a;
  font-weight: 700;
}
.mapping-review :deep(td.el-table__cell),
.alignment-summary :deep(td.el-table__cell),
.results-section :deep(td.el-table__cell) {
  padding: 11px 0;
  color: #334155;
  font-size: 13px;
  line-height: 20px;
}
.mapping-review :deep(.el-table__row:hover > td.el-table__cell),
.alignment-summary :deep(.el-table__row:hover > td.el-table__cell),
.results-section :deep(.el-table__row:hover > td.el-table__cell) {
  background: #f8fafc;
}
.replay-preview {
  display: grid;
  grid-template-columns: minmax(0, 1fr) max-content;
  align-items: center;
  gap: 20px;
  margin-top: 18px;
  padding: 14px 18px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
}
.readiness-counts {
  display: flex;
  flex: 1 1 auto;
  flex-wrap: wrap;
  align-items: stretch;
  min-width: 0;
}
/* Each count is a stat, not a bordered chip. A short vertical gradient
   bar acts as the accent so the three figures read as one measurement
   row instead of three loose labels.

   Accent meaning:
     slate - neutral total, no judgement
     navy  - the actionable subset (the action colour)
     amber - records that cannot be executed (review colour) */
.readiness-count {
  position: relative;
  display: flex;
  flex: 1 1 0;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  padding: 0 20px 0 16px;
  border-left: 1px solid #e2e8f0;
}
.readiness-count + .readiness-count {
  margin-left: 20px;
}
/* The accent bar is a gradient that fades out at both ends, so the
   stats read as a connected measurement strip rather than boxes. */
.readiness-count::before {
  position: absolute;
  top: 2px;
  bottom: 2px;
  left: 0;
  width: 3px;
  border-radius: 2px;
  background: linear-gradient(180deg, transparent 0%, currentcolor 40%, currentcolor 60%, transparent 100%);
  content: '';
}
.readiness-count--total {
  color: #94a3b8;
  padding-left: 16px;
  border-left: 0;
}
.readiness-count--ready {
  color: #1e40af;
}
.readiness-count--blocked {
  color: #b45309;
}
.readiness-count__label {
  color: #64748b;
  font-size: 12px;
  line-height: 16px;
}
.readiness-count__value {
  color: #0f172a;
  font-size: 24px;
  font-weight: 650;
  line-height: 30px;
  font-variant-numeric: tabular-nums;
}
.readiness-count--ready .readiness-count__value {
  color: #1e40af;
}
.readiness-count--blocked .readiness-count__value {
  color: #b45309;
}
.unavailable-list {
  margin-top: 16px;
}

/* ---------- Run status ---------- */
.run-status__heading {
  display: flex;
  flex-direction: row;
  align-items: center;
  gap: 10px;
}
.run-status__heading > div {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.run-status__heading strong {
  color: #0f172a;
  font-size: 14px;
}
.run-status__heading .el-tag {
  margin-left: auto;
  text-transform: capitalize;
}
.run-status__heading :deep(.el-tag) {
  min-height: 24px;
  padding: 0 8px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 600;
}
.run-status__heading :deep(.el-tag--success) {
  color: #15803d;
  background: #f0fdf4;
  border-color: #bbebc9;
}
.run-status__heading :deep(.el-tag--danger) {
  color: #b91c1c;
  background: #fef2f2;
  border-color: #fecaca;
}
.run-status__heading :deep(.el-tag--info) {
  color: #475569;
  background: #f1f5f9;
  border-color: #e2e8f0;
}
.run-status > :deep(.el-progress) {
  display: flex;
  flex-direction: row;
  align-items: center;
  width: 100%;
  margin-top: 10px;
}
.run-status :deep(.el-progress-bar) {
  flex: 1;
  width: auto;
}
.run-status :deep(.el-progress-bar__outer) {
  height: 7px !important;
  background: #e9eef5;
}
/* The icon block carries the section title, so it scales with it. */
.panel-icon {
  width: 34px;
  height: 34px;
  border-radius: 9px;
}

/* ---------- Alignment summary ---------- */
/* A recessed band, not a raised card. */
.summary-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(110px, 1fr));
  gap: 0;
  margin: 16px 0;
  padding: 14px 0;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
}
.summary-grid--replay {
  grid-template-columns: repeat(4, minmax(110px, 1fr));
}
.summary-grid div {
  min-width: 0;
  padding: 0 18px;
  background: transparent;
  border-right: 1px solid #e2e8f0;
  border-radius: 0;
}
.summary-grid div:last-child {
  border: 0;
}
.summary-grid span {
  display: block;
  color: #64748b;
  font-size: 12px;
}
.summary-grid strong {
  color: #0f172a;
  font-size: 25px;
  font-weight: 650;
  line-height: 32px;
  font-variant-numeric: tabular-nums;
}
.summary-grid--replay div:nth-child(2) strong {
  color: #15803d;
}
.summary-grid--replay div:nth-child(3) strong {
  color: #b45309;
}
.summary-grid--replay div:nth-child(4) strong {
  color: #64748b;
}
.alignment-summary :deep(.el-tag) {
  min-height: 24px;
  padding: 0 8px;
  border-radius: 6px;
  font-size: 12px;
}
.alignment-summary :deep(.alignment-status--matched) {
  color: #15803d;
  background: #f0fdf4;
  border-color: #bbebc9;
}
.alignment-summary :deep(.alignment-status--disagreement),
.alignment-summary :deep(.alignment-status--partial),
.alignment-summary :deep(.alignment-status--unmatched) {
  color: #92400e;
  background: #fffbeb;
  border-color: #fde68a;
}
.alignment-summary :deep(.alignment-status--not_evaluated) {
  color: #475569;
  background: #f1f5f9;
  border-color: #e2e8f0;
}

/* ---------- Results ---------- */
.results-header {
  display: flex;
  align-items: center;
  justify-content: flex-start;
  gap: 12px;
  flex-wrap: wrap;
}
.results-header h2 {
  margin: 0;
  color: #0f172a;
  font-size: 18px;
  font-weight: 600;
}
.results-header p {
  margin-top: 3px;
  color: #64748b;
  font-size: 13px;
  line-height: 20px;
}
.result-count {
  margin-left: auto;
  padding: 5px 9px;
  color: #b91c1c;
  background: #fef2f2;
  border: 1px solid #fecaca;
  border-radius: 7px;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}
.finding-summary {
  display: -webkit-box;
  overflow: hidden;
  color: #334155;
  line-height: 22px;
  overflow-wrap: anywhere;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}
.case-results-table :deep(.el-button),
.back-results {
  font-weight: 600;
}
.back-results {
  margin: 16px 0;
}
.no-violations {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 18px;
  padding: 16px;
  border: 1px solid #bbebc9;
  border-radius: 9px;
  background: #f0fdf4;
}
.no-violations svg {
  flex: none;
  color: #15803d;
}

/* ---------- Dialogs ---------- */
.record-context {
  color: #475569;
  font-size: 13px;
  line-height: 20px;
}
.medical-record {
  max-height: 58vh;
  overflow: auto;
  border: 1px solid #e2e8f0;
  border-radius: 9px;
  background: #f8fafc;
}
.medical-record pre {
  padding: 20px;
  color: #334155;
  font-size: 13px;
  line-height: 22px;
}

/* ---------- Responsive ---------- */
@media (max-width: 900px) {
  .config-grid {
    grid-template-columns: minmax(0, 1fr);
    grid-auto-rows: auto;
    align-items: start;
  }
  .config-grid > div {
    height: auto;
    min-height: 0;
  }
  .config-panel--cases .case-list {
    max-height: min(36vh, 320px);
  }
  .config-panel--rules {
    height: auto;
  }
  .rule-search--header {
    flex-basis: 200px;
    width: 200px;
  }
  .case-list {
    max-height: min(36vh, 320px);
  }
}
@media (max-width: 900px) {
  .readiness-count {
    min-width: 110px;
  }
  .replay-preview {
    grid-template-columns: 1fr;
    gap: 12px;
  }
  .replay-preview > .el-button {
    justify-self: end;
  }
  .upload-empty,
  .upload-file-row {
    align-items: flex-start;
    flex-wrap: wrap;
  }
  .upload-empty > div,
  .file-meta {
    flex-basis: calc(100% - 64px);
  }
  .file-actions {
    width: 100%;
    justify-content: flex-end;
  }
  .replay-content-row {
    align-items: stretch;
    flex-direction: column;
  }
  .replay-content-row .replay-heading__actions {
    justify-content: flex-end;
  }
}
@media (max-width: 768px) {
  .rule-list {
    grid-template-columns: minmax(0, 1fr);
    max-height: min(58vh, 420px);
  }
  .config-footer {
    flex-direction: column;
    align-items: stretch;
    gap: 12px;
  }
  /* Once the footer stacks, the hairlines still frame it correctly. */
  .config-footer .el-button {
    width: 100%;
    margin-left: 0;
  }
}
@media (max-width: 640px) {
  .workbench-header h1 {
    font-size: 24px;
  }
  .config-grid > div,
  .replay-card,
  .alignment-summary,
  .results-section {
    padding: 16px;
  }
  .section-heading {
    align-items: flex-start;
  }
  .rule-search--header {
    flex-basis: 100%;
    width: 100%;
  }
  .section-heading__actions {
    width: 100%;
  }
  .summary-grid,
  .summary-grid--replay {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    row-gap: 16px;
  }
  .summary-grid div:nth-child(2) {
    border: 0;
  }
  .readiness-count {
    min-width: 0;
    padding-right: 12px;
  }
  .upload-empty > div,
  .file-meta {
    flex-basis: calc(100% - 70px);
  }
  .result-count {
    margin-left: 44px;
  }
}
@media (prefers-reduced-motion: reduce) {
  .choice-list :deep(.choice-item),
  .upload-empty,
  .upload-file-row {
    transition: none;
  }
}

/* Replay error banner - the error state must never be silent. */
.replay-error {
  margin: 10px 0 0;
  padding: 10px 14px;
  color: #b91c1c;
  background: #fef2f2;
  border: 1px solid #fecaca;
  border-radius: 10px;
  font-size: 13px;
  line-height: 20px;
}
</style>
