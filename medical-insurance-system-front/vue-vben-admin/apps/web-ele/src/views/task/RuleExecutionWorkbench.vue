<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue';
import { useRouter } from 'vue-router';

import { ElMessage } from 'element-plus';
import { ArrowDown, ArrowLeft, BookOpenText, CircleCheckBig, ClipboardCheck, Download, FileSearch, FileText, History, Play, Search, Upload } from '@vben/icons';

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
const router = useRouter();
interface RuleItem { id: number; drug_name?: string; drugName?: string; description?: string; type: string }
interface DemoCase { hospitalization_id: string; patient_name?: string }
interface TaskRun { id: number; name: string; status: string; hospitalization_ids?: string[]; selectedSchemas?: string[] }

const mode = ref<Mode>('case');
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
const submittingReview = ref(false);

const supportedTypes = new Set(['超限定用药', '超标准收费', '超频次收费', '重复收费']);
const selectedRules = computed(() => rules.value.filter((item) => selectedRuleIds.value.includes(item.id)));
const filteredRules = computed(() => {
  const query = ruleSearch.value.trim().toLowerCase();
  return query ? rules.value.filter((rule) => [rule.drug_name, rule.drugName, rule.description, rule.type].join(' ').toLowerCase().includes(query)) : rules.value;
});
const auditedCases = computed(() => new Set(resultRows.value.map((row) => row.hospitalization_id)).size);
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
  const visibleIds = filteredRules.value.map((rule) => rule.id);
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
    const response = await baseRequestClient.post<any>('/cases/upload/', form);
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
    cases.value = (demoCases || []).map((item: DemoCase) => ({ ...item, hospitalization_id: normalizeId(item.hospitalization_id) }));
    rules.value = Array.isArray(allRules) ? allRules.filter((rule) => supportedTypes.has(rule.type)) : [];
    if (!selectedCases.value.length && cases.value.length) {
      const defaultCase = cases.value.find((item) => item.hospitalization_id === 'ZY00002314') || cases.value[0];
      if (defaultCase) selectedCases.value = [defaultCase.hospitalization_id];
    }
    if (!selectedRuleIds.value.length && rules.value.length) {
      const defaultRule = rules.value.find(
        (rule) => labelRule(rule).trim().toLowerCase() === 'entecavir oral solution',
      ) || rules.value[0];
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
      name: `Demo audit · ${new Date().toLocaleString('en-CA')}`,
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
    ElMessage.error(error?.response?.data?.error || 'Unable to start the audit.');
  }
}

async function downloadReplayExample(example: '1' | '2') {
  const blob = await downloadFeiJianExampleApi(example);
  const url = URL.createObjectURL(blob); const link = document.createElement('a');
  link.href = url; link.download = `Historical Audit Results ${example}.xlsx`;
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

function openReviewRequest() {
  reviewNote.value = '';
  reviewRequestOpen.value = true;
}

async function submitReviewRequest() {
  if (!replayBatch.value || !reviewRow.value?.feijianRecordId) return;
  submittingReview.value = true;
  try {
    await baseRequestClient.post(`/feijian/import-batches/${replayBatch.value.id}/review-requests/`, {
      raw_record_id: reviewRow.value.feijianRecordId,
      audit_task_id: activeTask.value?.id,
      comparison_status: reviewRow.value.comparisonStatus || reviewRow.value.matchStatus,
      note: reviewNote.value.trim(),
    });
    reviewRequestOpen.value = false;
    ElMessage.success('Manual review request submitted. Status: Under Review.');
  } catch (error: any) {
    ElMessage.error(error?.response?.data?.error || 'Unable to submit the manual review request.');
  } finally {
    submittingReview.value = false;
  }
}

function chooseResult(row: any) { activeCaseId.value = row.hospitalization_id; activeResultId.value = row.id; caseDetailOpen.value = true; }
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
    <header class="workbench-header"><span class="workbench-header__icon" aria-hidden="true"><ClipboardCheck :size="24" :stroke-width="1.75" /></span><div><div class="workbench-header__eyebrow">RULEFLOW / EXECUTION</div><h1>Task Execution</h1><p>Run compiled rules on demo cases or replay historical inspection findings.</p></div></header>
    <el-tabs v-model="mode" class="mode-tabs">
      <el-tab-pane label="Case-based Audit" name="case" />
      <el-tab-pane label="Historical Inspection Replay" name="replay" />
    </el-tabs>

    <section v-if="mode === 'case'" class="config-card" v-loading="loadingSetup">
      <div class="config-grid">
        <div><div class="section-heading"><h2><FileText :size="18" aria-hidden="true" />Demo Cases</h2><div><el-upload :auto-upload="false" :show-file-list="false" accept=".json,application/json" :on-change="uploadCase" :disabled="uploadingCase" class="case-upload"><el-button link type="primary" :loading="uploadingCase"><Upload :size="15" aria-hidden="true" />Upload Case</el-button></el-upload><el-button link type="primary" @click="toggleAllCases">{{ selectedCases.length === cases.length && cases.length ? 'Clear' : 'Select all' }}</el-button></div></div><p>Select one or more anonymized cases, or upload a JSON medical record.</p>
          <el-checkbox-group v-model="selectedCases" class="choice-list case-list"><el-checkbox v-for="item in cases" :key="item.hospitalization_id" :label="item.hospitalization_id" class="choice-item" :class="{ 'is-selected': selectedCases.includes(item.hospitalization_id) }">{{ item.hospitalization_id }}<span v-if="item.patient_name"> · {{ item.patient_name }}</span></el-checkbox></el-checkbox-group>
        </div>
        <div><div class="section-heading"><h2><BookOpenText :size="18" aria-hidden="true" />Rule Library</h2><div><el-button link type="primary" @click="router.push({ name: 'PolicyUploadEntry' })">Add Rule</el-button><el-button link type="primary" @click="toggleVisibleRules">{{ filteredRules.length && filteredRules.every((rule) => selectedRuleIds.includes(rule.id)) ? 'Clear visible' : 'Select all' }}</el-button></div></div><el-input v-model="ruleSearch" placeholder="Search rules" clearable class="mb-2"><template #prefix><Search :size="16" aria-hidden="true" /></template></el-input>
          <el-checkbox-group v-model="selectedRuleIds" class="choice-list rule-list"><el-checkbox v-for="rule in filteredRules" :key="rule.id" :label="rule.id" class="choice-item" :class="{ 'is-selected': selectedRuleIds.includes(rule.id) }"><strong>{{ labelRule(rule) }}</strong><span>{{ labelRuleType(rule) }}</span></el-checkbox></el-checkbox-group>
        </div>
      </div>
      <div class="config-footer"><span>{{ selectedCases.length }} case{{ selectedCases.length === 1 ? '' : 's' }} · {{ selectedRules.length }} rule{{ selectedRules.length === 1 ? '' : 's' }} selected</span><el-button type="primary" :loading="running" :disabled="!selectedCases.length || !selectedRules.length" @click="runCaseAudit"><Play v-if="!running" :size="16" aria-hidden="true" />Run Audit</el-button></div>
    </section>

    <section v-else class="config-card replay-card">
      <div class="replay-heading"><div><h2><History :size="18" aria-hidden="true" />Historical Inspection Replay</h2><p>Replay audits from historical inspection findings and compare the results with RuleFlow.</p></div><el-dropdown trigger="click" @command="downloadReplayExample"><el-button class="download-example"><Download :size="16" aria-hidden="true" />Download Example<ArrowDown :size="14" aria-hidden="true" /></el-button><template #dropdown><el-dropdown-menu><el-dropdown-item command="1">Historical Audit Results 1.xlsx</el-dropdown-item><el-dropdown-item command="2">Historical Audit Results 2.xlsx</el-dropdown-item></el-dropdown-menu></template></el-dropdown></div>
      <el-upload :key="replayUploadKey" class="replay-uploader" :auto-upload="false" :show-file-list="false" accept=".xlsx,.xls" :disabled="replayRunning" :on-change="selectReplayFile">
        <div v-if="replayUploadState === 'empty'" class="upload-empty"><span class="upload-icon"><Upload :size="24" :stroke-width="1.75" aria-hidden="true" /></span><div><strong>Upload Historical Inspection Findings</strong><span>Select an Excel file (.xlsx) containing historical violation records.</span></div><el-button>Choose File</el-button></div>
        <div v-else class="upload-file-row"><span class="upload-icon"><FileText :size="22" aria-hidden="true" /></span><div class="file-meta"><el-tooltip :content="replayFile?.name" placement="top"><strong>{{ replayFile?.name }}</strong></el-tooltip><span v-if="replayUploadState === 'analyzing'">Analyzing file…</span><span v-else-if="replayUploadState === 'completed'">Analysis completed · {{ replayBatch?.success_count || 0 }} historical records imported</span><span v-else>Ready to analyze</span></div><div class="file-actions"><el-button :disabled="replayImporting || replayRunning">Replace</el-button><el-button v-if="replayUploadState === 'selected'" type="primary" :loading="replayImporting" @click.stop="analyzeReplayFile">Analyze File</el-button></div></div>
      </el-upload>
      <p v-if="replayError" class="replay-error">{{ replayError }}</p>
      <div v-if="replayAnalysis" class="mapping-review"><div><h3><FileSearch :size="18" aria-hidden="true" />Review Column Mapping</h3><p>System recommendations are preselected. Adjust any mapping before importing.</p></div><el-table :data="replayMappings" size="small" max-height="260"><el-table-column label="Required field" min-width="180"><template #default="{ row }">{{ replayFieldLabels[row.field_key] || row.field_label || row.field_key }}</template></el-table-column><el-table-column label="Spreadsheet column" min-width="240"><template #default="{ row }"><el-select v-model="replayColumnMapping[row.field_key]" placeholder="Not mapped" clearable style="width: 100%"><el-option v-for="column in replayColumns" :key="column" :label="column" :value="column" /></el-select></template></el-table-column><el-table-column label="Detection" width="130"><template #default="{ row }">{{ row.method }} · {{ Math.round(row.confidence * 100) }}%</template></el-table-column></el-table><div class="mapping-actions"><el-button @click="replayAnalysis = null">Cancel</el-button><el-button type="primary" :loading="replayImporting" @click="confirmReplayImport">Confirm Import</el-button></div></div>
      <div v-if="replayBatch" class="replay-preview"><div v-if="replayReadiness" class="readiness-counts"><span>Historical records <b>{{ replayReadiness.summary.historicalRecords }}</b></span><span>Ready to execute <b>{{ replayReadiness.summary.ready }}</b></span><span>Unavailable <b>{{ replayReadiness.summary.unavailable }}</b></span></div><el-button type="primary" :disabled="!replayReadiness?.summary?.ready" :loading="replayRunning" @click="runReplay">Run Inspection Replay</el-button></div>
      <el-collapse v-if="replayReadiness?.summary?.unavailable" class="unavailable-list"><el-collapse-item title="Unavailable historical records"><el-table :data="replayReadiness.items.filter((item: any) => item.status !== 'ready')" size="small"><el-table-column prop="hospitalizationNo" label="Hospitalization ID" width="180" /><el-table-column label="Status" width="190"><template #default="{ row }">{{ readinessStatus(row.status) }}</template></el-table-column><el-table-column prop="reason" label="Reason" min-width="360" /></el-table></el-collapse-item></el-collapse>
    </section>

    <section v-if="activeTask && activeRunMode === mode" class="run-status"><div class="run-status__heading"><span class="panel-icon"><ClipboardCheck :size="18" aria-hidden="true" /></span><div><strong>{{ displayTaskName(activeTask) }}</strong><span>Task #{{ activeTask.id }}</span></div><el-tag size="small" :type="activeTask.status === 'failed' ? 'danger' : activeTask.status === 'completed' ? 'success' : 'info'">{{ activeTask.status }}</el-tag></div><el-progress :percentage="executionProgress" :status="activeTask.status === 'failed' ? 'exception' : activeTask.status === 'completed' ? 'success' : undefined" :indeterminate="activeTask.status === 'pending' || activeTask.status === 'running'" /></section>

    <section v-if="mode === 'replay' && alignment" class="alignment-summary"><h2><History :size="18" aria-hidden="true" />Historical Comparison Summary</h2><div class="summary-grid summary-grid--replay"><div><span>Historical records</span><strong>{{ alignment.summary.total }}</strong></div><div><span>Matched</span><strong>{{ alignment.summary.matched }}</strong></div><div><span>Disagreement</span><strong>{{ alignment.summary.disagreement }}</strong></div><div><span>Not evaluated</span><strong>{{ alignment.summary.notEvaluated }}</strong></div></div><el-table :data="alignment.items" size="small" max-height="320"><el-table-column prop="hospitalizationNo" label="Hospitalization ID" width="170" /><el-table-column prop="feijianIssue" label="Historical finding" min-width="260" show-overflow-tooltip /><el-table-column label="Comparison status" width="160"><template #default="{ row }"><el-tag size="small" effect="light" :type="alignmentTagType(row)" :class="`alignment-status--${row.comparisonStatus || row.matchStatus}`">{{ alignmentStatus(row) }}</el-tag></template></el-table-column><el-table-column label="Details" min-width="270"><template #default="{ row }">{{ row.comparisonReason || row.matchReasons?.[0] || '—' }}</template></el-table-column><el-table-column label="Evidence" width="180"><template #default="{ row }"><el-button v-if="row.matchStatus === 'matched' && row.systemResultId" link type="primary" @click="activeCaseId = row.hospitalizationNo; activeResultId = row.systemResultId">View evidence</el-button><el-button v-else-if="row.comparisonStatus === 'disagreement' || row.matchStatus === 'disagreement' || row.matchStatus === 'partial' || row.matchStatus === 'unmatched'" link type="primary" @click="openMedicalRecord(row)">View medical record</el-button><el-button v-else-if="row.systemResultId" link type="primary" @click="activeCaseId = row.hospitalizationNo; activeResultId = row.systemResultId">View evidence</el-button><span v-else>—</span></template></el-table-column></el-table></section>

    <section v-if="activeTask && activeRunMode === mode && (activeTask.status === 'completed' || resultRows.length)" class="results-section"><div class="results-header"><span class="panel-icon"><FileSearch :size="18" aria-hidden="true" /></span><div><h2>Audit Results</h2><p>{{ auditedCases }} audited case{{ auditedCases === 1 ? '' : 's' }} · {{ selectedRules.length || activeTask.selectedSchemas?.length || 0 }} executed rule{{ (selectedRules.length || activeTask.selectedSchemas?.length || 0) === 1 ? '' : 's' }} · {{ resultRows.length }} violation{{ resultRows.length === 1 ? '' : 's' }} found</p></div><span v-if="resultRows.length" class="result-count">{{ resultRows.length }} violation{{ resultRows.length === 1 ? '' : 's' }}</span></div>
      <template v-if="mode === 'case' && resultRows.length">
        <el-table v-if="!caseDetailOpen" :data="resultRows" class="case-results-table" size="small">
          <el-table-column prop="hospitalization_id" label="Hospitalization ID" min-width="150" />
          <el-table-column label="Rule" min-width="190"><template #default="{ row }">{{ resultRuleName(row) }}</template></el-table-column>
          <el-table-column label="Category" min-width="170"><template #default="{ row }">{{ getRuleTypeLabel(row.rule?.type) || row.rule?.type || '—' }}</template></el-table-column>
          <el-table-column label="Finding Summary" min-width="300"><template #default="{ row }"><span class="finding-summary">{{ findingSummary(row) }}</span></template></el-table-column>
          <el-table-column label="Action" width="135"><template #default="{ row }"><el-button link type="primary" @click="chooseResult(row)"><FileSearch :size="15" aria-hidden="true" />View Details</el-button></template></el-table-column>
        </el-table>
        <template v-else><el-button class="back-results" link type="primary" @click="caseDetailOpen = false"><ArrowLeft :size="16" aria-hidden="true" />Back to Results</el-button><AuditDetail v-if="activeCaseId" :key="`${activeTask.id}-${activeResultId}`" embedded condition-record-view :initial-task-id="activeTask.id" :initial-hospitalization-id="activeCaseId" :initial-result-id="activeResultId" /></template>
      </template>
      <div v-else-if="mode === 'replay' && resultRows.length" class="result-picker"><el-button v-for="row in resultRows" :key="row.id" :type="row.id === activeResultId ? 'primary' : 'default'" plain @click="chooseResult(row)">{{ row.hospitalization_id }} · {{ row.rule?.drug_name || 'Finding' }}</el-button></div>
      <div v-else-if="activeTask.status === 'completed'" class="no-violations"><CircleCheckBig :size="22" aria-hidden="true" /><div><strong>No violations detected</strong><p>The audit completed without detecting any violations.</p></div></div>
      <AuditDetail v-if="mode === 'replay' && activeCaseId && resultRows.length" embedded :initial-task-id="activeTask.id" :initial-hospitalization-id="activeCaseId" :initial-result-id="activeResultId" />
    </section>

    <el-dialog v-model="medicalRecordOpen" title="Original Medical Record" width="76%"><p class="record-context">No corresponding violation was detected. This is the source medical record used for the replay.</p><div v-loading="medicalRecordLoading" class="medical-record"><pre v-if="medicalRecord">{{ JSON.stringify(medicalRecord, null, 2) }}</pre><el-empty v-else-if="!medicalRecordLoading" description="Medical record unavailable" /></div><template #footer><el-button @click="medicalRecordOpen = false">Close</el-button><el-button type="primary" :disabled="!reviewRow" @click="openReviewRequest">Request manual review</el-button></template></el-dialog>
    <el-dialog v-model="reviewRequestOpen" title="Request Manual Review" width="520px"><p class="record-context">This request does not change the historical finding or RuleFlow decision.</p><el-form label-position="top"><el-form-item label="Review target"><el-input :model-value="`${reviewRow?.hospitalizationNo || ''} · ${reviewRow?.feijianIssue || ''}`" readonly /></el-form-item><el-form-item label="Reviewer note"><el-input v-model="reviewNote" type="textarea" :rows="5" placeholder="Describe the mapping, evidence, or decision that should be reviewed." /></el-form-item></el-form><template #footer><el-button @click="reviewRequestOpen = false">Cancel</el-button><el-button type="primary" :loading="submittingReview" @click="submitReviewRequest">Submit review request</el-button></template></el-dialog>
  </div>
</template>

<style scoped>
.workbench { min-height: 100%; padding: 20px; background: #f5f7fb; color: #263445; }
.workbench-header { padding: 4px 0 18px; }
.workbench-header h1 { margin: 0; font-size: 22px; }
.workbench-header p, .config-card p, .results-header p, .mapping-review p { margin: 5px 0 0; color: #71839a; font-size: 13px; }
.mode-tabs, .config-card, .run-status, .alignment-summary, .results-section, .recent-section { margin-top: 14px; }
.config-card, .run-status, .alignment-summary, .results-section { padding: 18px; border: 1px solid #e4eaf1; border-radius: 9px; background: #fff; box-shadow: 0 2px 8px rgba(16,24,40,.04); }
.config-card { padding-top: 14px; padding-bottom: 12px; }
.config-grid { display: grid; grid-template-columns: minmax(220px, 3fr) minmax(0, 7fr); gap: 24px; }
.section-heading, .config-footer, .replay-actions, .replay-preview, .run-status, .results-header { display: flex; align-items: center; justify-content: space-between; gap: 14px; flex-wrap: wrap; }
.section-heading { gap: 10px; }
.case-upload { display: inline-flex; margin-right: 12px; }
.config-grid h2, .replay-card h2, .alignment-summary h2, .results-header h2, .mapping-review h3 { margin: 0; font-size: 16px; }
.choice-list { display: flex; flex-direction: column; gap: 4px; margin-top: 5px; }
.case-list { padding: 2px 0; }
.rule-list { max-height: 156px; overflow-y: auto; padding: 2px 5px 8px 0; }
.choice-list :deep(.choice-item) { box-sizing: border-box; width: 100%; min-height: 28px; height: auto; margin: 0; padding: 5px 8px; border-radius: 5px; line-height: 18px; transition: background-color .16s ease, box-shadow .16s ease; white-space: normal; }
.choice-list :deep(.choice-item:hover) { background: #f4f8fd; }
.choice-list :deep(.choice-item.is-selected) { background: #edf6ff; box-shadow: inset 2px 0 0 #409eff; }
.choice-list :deep(.el-checkbox__label) { min-width: 0; }
.rule-list :deep(.el-checkbox__label strong), .rule-list :deep(.el-checkbox__label span) { overflow-wrap: anywhere; }
.rule-list :deep(.el-checkbox__label) { display: flex; flex-direction: column; gap: 1px; }
.rule-list span, .replay-preview span, .run-status span { color: #71839a; font-size: 13px; }
.rule-list span { font-size: 12px; }
.config-footer { margin-top: 8px; padding-top: 10px; border-top: 1px solid #edf1f5; color: #667b95; }
.replay-actions { margin-top: 14px; justify-content: flex-start; }
.replay-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; }
.replay-uploader { display: block; margin-top: 16px; }
.replay-uploader :deep(.el-upload) { display: block; width: 100%; text-align: left; }
.upload-empty, .upload-file-row { display: flex; align-items: center; width: 100%; box-sizing: border-box; gap: 14px; border: 1px dashed #cbd7e5; border-radius: 8px; background: #f8fafc; }
.upload-empty { min-height: 78px; padding: 12px 16px; }
.upload-empty > .el-icon { color: #4b93e9; font-size: 25px; }
.upload-empty > div, .file-meta { display: flex; min-width: 0; flex: 1; flex-direction: column; gap: 3px; }
.upload-empty strong, .file-meta strong { overflow: hidden; color: #30445d; text-overflow: ellipsis; white-space: nowrap; }
.upload-empty span, .file-meta span { color: #71839a; font-size: 12px; }
.upload-file-row { min-height: 60px; padding: 10px 14px; border-style: solid; }
.file-icon { flex: 0 0 auto; color: #4b93e9; font-size: 23px; }
.file-actions { display: flex; flex: 0 0 auto; gap: 8px; }
.replay-error { margin: 8px 0 0 !important; color: #d14343 !important; }
.mapping-review { margin-top: 16px; padding-top: 14px; border-top: 1px solid #e8edf3; }
.mapping-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 12px; }
.replay-preview { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; margin-top: 16px; padding: 12px; border-radius: 6px; background: #f4f8fd; }
.replay-preview > div:first-child, .run-status > div { display: flex; flex-direction: column; gap: 3px; }
.replay-preview > .readiness-counts { display: inline-flex !important; flex: 1; flex-direction: row !important; align-items: center; gap: 18px; }
.readiness-counts { flex-wrap: nowrap; gap: 16px; color: #52677f; font-size: 13px; }
.readiness-counts span { white-space: nowrap; }
.readiness-counts b { color: #24364b; }
.unavailable-list { margin-top: 12px; }
.record-context { margin: 0 0 12px; color: #667b95; font-size: 13px; }
.medical-record { max-height: 58vh; overflow: auto; border: 1px solid #e5ebf2; border-radius: 6px; background: #f8fafc; }
.medical-record pre { margin: 0; padding: 14px; color: #34495e; white-space: pre-wrap; word-break: break-word; font: 12px/1.65 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.run-status :deep(.el-progress) { min-width: 260px; }
.summary-grid { display: grid; grid-template-columns: repeat(5, minmax(110px, 1fr)); gap: 10px; margin: 12px 0; }
.summary-grid--replay { grid-template-columns: repeat(4, minmax(110px, 1fr)); }
.summary-grid div { padding: 10px; background: #f7f9fc; border-radius: 6px; }
.summary-grid span { display: block; color: #71839a; font-size: 12px; }
.summary-grid strong { font-size: 18px; }
.result-picker { display: flex; gap: 8px; flex-wrap: wrap; margin: 14px 0; }
.case-results-table { margin-top: 14px; }.back-results { margin: 12px 0; }
.no-violations { display: flex; align-items: center; gap: 10px; margin-top: 14px; padding: 14px 16px; border: 1px solid #d9efdf; border-radius: 7px; background: #f6fcf7; }
.no-violations .el-icon { color: #58a66a; font-size: 22px; }
.no-violations strong { color: #2f5d3b; font-size: 14px; }
.no-violations p { margin: 3px 0 0; color: #647a6a; font-size: 13px; }
.recent-list { display: flex; flex-direction: column; align-items: flex-start; margin-top: 8px; }
.recent-list :deep(.el-button) { margin-left: 0; }
@media (max-width: 900px) { .config-grid { grid-template-columns: 1fr; }.summary-grid, .summary-grid--replay { grid-template-columns: repeat(2, 1fr); }.replay-heading { align-items: flex-start; }.replay-preview { grid-template-columns: 1fr; gap: 10px; }.replay-preview > .readiness-counts { flex-wrap: wrap; }.replay-preview > .el-button { justify-self: end; }.upload-empty, .upload-file-row { align-items: flex-start; flex-wrap: wrap; }.upload-empty > div, .file-meta { flex-basis: calc(100% - 45px); }.file-actions { width: 100%; justify-content: flex-end; } }

/* RuleFlow execution workspace: shared canvas and module blue. */
.workbench {
  --rf-ink: #0f172a;
  --rf-muted: #64748b;
  --rf-line: #e2e8f0;
  padding: 24px clamp(16px, 2vw, 32px) 40px;
  color: var(--rf-ink);
  background: #f5f7fb;
}
.workbench-header {
  display: flex;
  align-items: center;
  gap: 18px;
  min-height: 108px;
  margin-bottom: 20px;
  padding: 8px 0 20px;
  border-bottom: 1px solid #dfe5ef;
}
.workbench-header__icon, .panel-icon {
  display: grid;
  flex: none;
  place-items: center;
  color: #1d4ed8;
  background: #eff6ff;
  border: 1px solid #d6e5fc;
}
.workbench-header__icon { width: 48px; height: 48px; border-radius: 14px; }
.workbench-header__eyebrow {
  color: #64748b;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: .08em;
}
.workbench-header h1 {
  margin: 4px 0 0;
  color: #0f172a;
  font-size: 30px;
  font-weight: 650;
  line-height: 1.27;
}
.workbench-header p { margin: 5px 0 0; color: #475569; font-size: 14px; line-height: 22px; }
.mode-tabs { margin: 0 0 20px; }
.mode-tabs :deep(.el-tabs__header) { margin: 0; border-bottom: 1px solid #dfe5ef; }
.mode-tabs :deep(.el-tabs__nav-wrap::after) { display: none; }
.mode-tabs :deep(.el-tabs__item) { height: 44px; padding: 0 22px; color: #475569; font-size: 14px; font-weight: 500; }
.mode-tabs :deep(.el-tabs__item.is-active) { color: #1d4ed8; font-weight: 600; }
.mode-tabs :deep(.el-tabs__active-bar) { height: 2px; background: #2563eb; }
.config-card, .run-status, .alignment-summary, .results-section {
  margin-top: 0;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  box-shadow: none;
}
.config-card:not(.replay-card) { padding: 0; background: transparent; border: 0; }
.config-grid { grid-template-columns: minmax(260px, 3fr) minmax(0, 7fr); gap: 20px; }
.config-grid > div {
  min-width: 0;
  padding: 20px;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
}
.section-heading { align-items: center; gap: 12px; }
.section-heading h2, .replay-heading h2, .alignment-summary h2, .mapping-review h3 {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  color: #0f172a;
  font-size: 16px;
  font-weight: 600;
  line-height: 24px;
}
.section-heading h2 svg, .replay-heading h2 svg, .alignment-summary h2 svg, .mapping-review h3 svg { color: #1d4ed8; }
.config-grid p, .replay-card p, .mapping-review p { margin: 5px 0 0; color: #64748b; font-size: 13px; line-height: 20px; }
.section-heading .el-button { min-height: 32px; padding: 0 4px; font-size: 13px; }
.section-heading .el-button svg, .config-footer .el-button svg, .download-example svg, .back-results svg, .case-results-table .el-button svg { flex: none; margin-right: 6px; }
.case-upload { margin-right: 8px; }
.choice-list { gap: 6px; margin-top: 14px; }
.rule-list { max-height: 260px; padding: 2px 4px 4px 0; }
.case-list { max-height: 260px; overflow-y: auto; }
.choice-list :deep(.choice-item) {
  min-height: 40px;
  padding: 9px 12px;
  border: 1px solid transparent;
  border-radius: 8px;
  color: #334155;
  line-height: 20px;
  transition: background-color .14s ease, border-color .14s ease, box-shadow .14s ease;
}
.choice-list :deep(.choice-item:hover) { background: #f8fafc; border-color: #e2e8f0; }
.choice-list :deep(.choice-item.is-selected) { background: #eff6ff; border-color: #bfdbfe; box-shadow: inset 3px 0 0 #2563eb; }
.choice-list :deep(.choice-item:focus-within) { outline: 2px solid #2563eb; outline-offset: 2px; }
.choice-list :deep(.el-checkbox__label) { color: #334155; font-size: 14px; }
.choice-list :deep(.choice-item.is-selected .el-checkbox__label) { color: #1e40af; }
.rule-list span { color: #64748b; font-size: 12px; }
.config-grid :deep(.el-input__wrapper) { min-height: 38px; margin-top: 12px; border-radius: 8px; }
.config-grid :deep(.el-input__prefix) { color: #64748b; }
.config-footer {
  min-height: 64px;
  margin-top: 16px;
  padding: 12px 16px;
  color: #475569;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  font-size: 13px;
}
.config-footer .el-button, .replay-preview > .el-button, .mapping-actions .el-button { min-height: 40px; padding: 0 16px; border-radius: 8px; font-size: 14px; }
.config-footer .el-button--primary, .replay-preview .el-button--primary, .mapping-actions .el-button--primary { background: #2563eb; border-color: #2563eb; font-weight: 600; }
.config-footer .el-button--primary:not(.is-disabled):hover, .replay-preview .el-button--primary:not(.is-disabled):hover, .mapping-actions .el-button--primary:not(.is-disabled):hover { background: #1d4ed8; border-color: #1d4ed8; }
.replay-card { padding: 20px; background: #fff; }
.replay-heading { align-items: center; }
.download-example { min-height: 38px; padding: 0 12px; color: #475569; border-color: #cbd5e1; border-radius: 8px; }
.replay-uploader { margin-top: 20px; }
.upload-empty, .upload-file-row { min-height: 104px; padding: 18px 20px; gap: 16px; background: #f8fafc; border: 1px dashed #8aa0bb; border-radius: 12px; transition: background .14s ease, border-color .14s ease; }
.upload-empty:hover, .upload-file-row:hover { background: #eff6ff; border-color: #2563eb; }
.upload-file-row { border-style: solid; border-color: #d6e5fc; }
.upload-icon { display: grid; flex: 0 0 48px; width: 48px; height: 48px; place-items: center; color: #1d4ed8; background: #eff6ff; border: 1px solid #d6e5fc; border-radius: 12px; }
.upload-empty strong, .file-meta strong { color: #0f172a; font-size: 15px; font-weight: 600; }
.upload-empty span, .file-meta span { color: #64748b; font-size: 13px; line-height: 20px; }
.upload-empty .upload-icon, .upload-file-row .upload-icon { color: #1d4ed8; }
.upload-empty .el-button, .file-actions .el-button { min-height: 36px; border-radius: 8px; }
.mapping-review { padding: 18px 0 0; border-top: 1px solid #e2e8f0; }
.mapping-review :deep(.el-table), .alignment-summary :deep(.el-table), .results-section :deep(.el-table) { margin-top: 14px; border: 1px solid #e2e8f0; border-radius: 10px; overflow: hidden; }
.mapping-review :deep(th.el-table__cell), .alignment-summary :deep(th.el-table__cell), .results-section :deep(th.el-table__cell) { height: 44px; color: #475569; background: #f8fafc; font-size: 12px; font-weight: 600; }
.mapping-review :deep(td.el-table__cell), .alignment-summary :deep(td.el-table__cell), .results-section :deep(td.el-table__cell) { padding: 11px 0; color: #334155; font-size: 14px; line-height: 22px; }
.mapping-review :deep(.el-table__row:hover > td.el-table__cell), .alignment-summary :deep(.el-table__row:hover > td.el-table__cell), .results-section :deep(.el-table__row:hover > td.el-table__cell) { background: #f8fafc; }
.replay-preview { padding: 16px 18px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; }
.replay-preview > .readiness-counts { gap: 0; }
.readiness-counts span { display: flex; flex-direction: column; gap: 2px; min-width: 140px; padding: 0 18px; border-right: 1px solid #e2e8f0; color: #64748b; font-size: 12px; }
.readiness-counts span:first-child { padding-left: 0; }
.readiness-counts span:last-child { border: 0; }
.readiness-counts b { color: #0f172a; font-size: 23px; font-weight: 650; line-height: 30px; font-variant-numeric: tabular-nums; }
.readiness-counts span:nth-child(2) b { color: #1d4ed8; }
.readiness-counts span:nth-child(3) b { color: #b45309; }
.unavailable-list { margin-top: 16px; }
.run-status { display: block; margin-top: 20px; padding: 16px 20px; background: #fff; }
.run-status__heading { display: flex !important; flex-direction: row !important; align-items: center; gap: 10px !important; }
.run-status__heading > div { display: flex; flex-direction: column; gap: 2px; }
.run-status__heading strong { color: #0f172a; font-size: 14px; }
.run-status__heading .el-tag { margin-left: auto; text-transform: capitalize; }
.run-status__heading :deep(.el-tag) { min-height: 24px; padding: 0 8px; border-radius: 6px; font-size: 12px; font-weight: 600; }
.run-status__heading :deep(.el-tag--success) { color: #15803d; background: #f0fdf4; border-color: #bbebc9; }
.run-status__heading :deep(.el-tag--danger) { color: #b91c1c; background: #fef2f2; border-color: #fecaca; }
.run-status__heading :deep(.el-tag--info) { color: #475569; background: #f1f5f9; border-color: #e2e8f0; }
.run-status > :deep(.el-progress) { display: flex; flex-direction: row; align-items: center; width: 100%; margin-top: 14px; }
.run-status :deep(.el-progress-bar) { flex: 1; width: auto; }
.run-status :deep(.el-progress-bar__outer) { height: 7px !important; background: #e9eef5; }
.panel-icon { width: 32px; height: 32px; border-radius: 8px; }
.alignment-summary, .results-section { margin-top: 20px; padding: 20px; background: #fff; }
.alignment-summary h2 { margin: 0; }
.summary-grid { gap: 0; margin: 16px 0; padding: 14px 0; border: 1px solid #e2e8f0; border-radius: 10px; }
.summary-grid div { min-width: 0; padding: 0 18px; background: transparent; border-right: 1px solid #e2e8f0; border-radius: 0; }
.summary-grid div:last-child { border: 0; }
.summary-grid span { color: #64748b; font-size: 12px; }
.summary-grid strong { color: #0f172a; font-size: 25px; font-weight: 650; line-height: 32px; font-variant-numeric: tabular-nums; }
.summary-grid--replay div:nth-child(2) strong { color: #15803d; }
.summary-grid--replay div:nth-child(3) strong { color: #b45309; }
.summary-grid--replay div:nth-child(4) strong { color: #64748b; }
.alignment-summary :deep(.el-tag) { min-height: 24px; padding: 0 8px; border-radius: 6px; font-size: 12px; }
.alignment-summary :deep(.alignment-status--matched) { color: #15803d; background: #f0fdf4; border-color: #bbebc9; }
.alignment-summary :deep(.alignment-status--disagreement), .alignment-summary :deep(.alignment-status--partial), .alignment-summary :deep(.alignment-status--unmatched) { color: #92400e; background: #fffbeb; border-color: #fde68a; }
.alignment-summary :deep(.alignment-status--not_evaluated) { color: #475569; background: #f1f5f9; border-color: #e2e8f0; }
.results-section { border-color: #d6e5fc; box-shadow: 0 4px 20px rgb(15 23 42 / 5%); }
.results-header { justify-content: flex-start; gap: 12px; }
.results-header h2 { margin: 0; color: #0f172a; font-size: 18px; font-weight: 600; }
.results-header p { margin-top: 3px; color: #64748b; font-size: 13px; line-height: 20px; }
.result-count { margin-left: auto; padding: 5px 9px; color: #b91c1c; background: #fef2f2; border: 1px solid #fecaca; border-radius: 7px; font-size: 12px; font-weight: 600; white-space: nowrap; }
.finding-summary { display: -webkit-box; overflow: hidden; color: #334155; line-height: 22px; overflow-wrap: anywhere; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
.case-results-table :deep(.el-button), .back-results { font-weight: 600; }
.back-results { margin: 16px 0; }
.result-picker { margin: 18px 0; }
.result-picker .el-button { height: auto; min-height: 36px; padding: 8px 12px; border-radius: 8px; white-space: normal; text-align: left; }
.no-violations { margin-top: 18px; padding: 16px; border-color: #bbebc9; border-radius: 9px; background: #f0fdf4; }
.no-violations svg { flex: none; color: #15803d; }
.record-context { color: #475569; font-size: 13px; line-height: 20px; }
.medical-record { border-color: #e2e8f0; border-radius: 9px; background: #f8fafc; }
.medical-record pre { padding: 20px; color: #334155; font-size: 13px; line-height: 22px; }
@media (max-width: 900px) {
  .config-grid { grid-template-columns: minmax(0, 1fr); }
  .readiness-counts span { min-width: 100px; }
}
@media (max-width: 640px) {
  .workbench-header h1 { font-size: 24px; }
  .config-grid > div, .replay-card, .alignment-summary, .results-section { padding: 16px; }
  .section-heading { align-items: flex-start; flex-wrap: wrap; }
  .summary-grid, .summary-grid--replay { grid-template-columns: repeat(2, minmax(0, 1fr)); row-gap: 16px; }
  .summary-grid div:nth-child(2) { border: 0; }
  .readiness-counts span { min-width: 0; padding: 0 10px; }
  .upload-empty > div, .file-meta { flex-basis: calc(100% - 70px); }
  .result-count { margin-left: 44px; }
}
@media (prefers-reduced-motion: reduce) { .choice-list :deep(.choice-item), .upload-empty, .upload-file-row { transition: none; } }
</style>
