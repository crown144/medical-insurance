<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue';

import { ElMessage } from 'element-plus';
import { ArrowDown, CircleCheck, Document, UploadFilled } from '@element-plus/icons-vue';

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
      selectedCases.value = [defaultCase.hospitalization_id];
    }
    if (!selectedRuleIds.value.length && rules.value.length) {
      const defaultRule = rules.value.find(
        (rule) => labelRule(rule).trim().toLowerCase() === 'entecavir oral solution',
      ) || rules.value[0];
      selectedRuleIds.value = [defaultRule.id];
    }
  } catch {
    ElMessage.error('Unable to load demo cases or the rule library.');
  } finally { loadingSetup.value = false; }
}

async function loadTaskResults(taskId: number | string) {
  const response = await getTaskResultListApi({ task_id: taskId, page: 1, page_size: 500 });
  resultRows.value = response.data?.results || [];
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

function chooseResult(row: any) { activeCaseId.value = row.hospitalization_id; activeResultId.value = row.id; }

onMounted(loadSetup);
onUnmounted(stopPolling);
</script>

<template>
  <div class="workbench">
    <header class="workbench-header"><div><h1>Rule Execution</h1><p>Run compiled rules on demo cases or replay historical inspection findings.</p></div></header>
    <el-tabs v-model="mode" class="mode-tabs">
      <el-tab-pane label="Case-based Audit" name="case" />
      <el-tab-pane label="Historical Inspection Replay" name="replay" />
    </el-tabs>

    <section v-if="mode === 'case'" class="config-card" v-loading="loadingSetup">
      <div class="config-grid">
        <div><div class="section-heading"><h2>Demo Cases</h2><div><el-upload :auto-upload="false" :show-file-list="false" accept=".json,application/json" :on-change="uploadCase" :disabled="uploadingCase" class="case-upload"><el-button link type="primary" :loading="uploadingCase">Upload Case</el-button></el-upload><el-button link type="primary" @click="toggleAllCases">{{ selectedCases.length === cases.length && cases.length ? 'Clear' : 'Select all' }}</el-button></div></div><p>Select one or more anonymized cases, or upload a JSON medical record.</p>
          <el-checkbox-group v-model="selectedCases" class="choice-list case-list"><el-checkbox v-for="item in cases" :key="item.hospitalization_id" :label="item.hospitalization_id" class="choice-item" :class="{ 'is-selected': selectedCases.includes(item.hospitalization_id) }">{{ item.hospitalization_id }}<span v-if="item.patient_name"> · {{ item.patient_name }}</span></el-checkbox></el-checkbox-group>
        </div>
        <div><div class="section-heading"><h2>Rule Library</h2><el-button link type="primary" @click="toggleVisibleRules">{{ filteredRules.length && filteredRules.every((rule) => selectedRuleIds.includes(rule.id)) ? 'Clear visible' : 'Select all' }}</el-button></div><el-input v-model="ruleSearch" placeholder="Search rules" clearable class="mb-2" />
          <el-checkbox-group v-model="selectedRuleIds" class="choice-list rule-list"><el-checkbox v-for="rule in filteredRules" :key="rule.id" :label="rule.id" class="choice-item" :class="{ 'is-selected': selectedRuleIds.includes(rule.id) }"><strong>{{ labelRule(rule) }}</strong><span>{{ labelRuleType(rule) }}</span></el-checkbox></el-checkbox-group>
        </div>
      </div>
      <div class="config-footer"><span>{{ selectedCases.length }} case{{ selectedCases.length === 1 ? '' : 's' }} · {{ selectedRules.length }} rule{{ selectedRules.length === 1 ? '' : 's' }} selected</span><el-button type="primary" :loading="running" :disabled="!selectedCases.length || !selectedRules.length" @click="runCaseAudit">Run Audit</el-button></div>
    </section>

    <section v-else class="config-card replay-card">
      <div class="replay-heading"><div><h2>Historical Inspection Replay</h2><p>Replay audits from historical inspection findings and compare the results with RuleFlow.</p></div><el-dropdown trigger="click" @command="downloadReplayExample"><el-button link type="primary">Download Example<el-icon class="download-caret"><ArrowDown /></el-icon></el-button><template #dropdown><el-dropdown-menu><el-dropdown-item command="1">Historical Audit Results 1.xlsx</el-dropdown-item><el-dropdown-item command="2">Historical Audit Results 2.xlsx</el-dropdown-item></el-dropdown-menu></template></el-dropdown></div>
      <el-upload :key="replayUploadKey" class="replay-uploader" :auto-upload="false" :show-file-list="false" accept=".xlsx,.xls" :disabled="replayRunning" :on-change="selectReplayFile">
        <div v-if="replayUploadState === 'empty'" class="upload-empty"><el-icon><UploadFilled /></el-icon><div><strong>Upload Historical Inspection Findings</strong><span>Select an Excel file (.xlsx) containing historical violation records.</span></div><el-button>Choose File</el-button></div>
        <div v-else class="upload-file-row"><el-icon class="file-icon"><Document /></el-icon><div class="file-meta"><el-tooltip :content="replayFile?.name" placement="top"><strong>{{ replayFile?.name }}</strong></el-tooltip><span v-if="replayUploadState === 'analyzing'">Analyzing file…</span><span v-else-if="replayUploadState === 'completed'">Analysis completed · {{ replayBatch?.success_count || 0 }} historical records imported</span><span v-else>Ready to analyze</span></div><div class="file-actions"><el-button :disabled="replayImporting || replayRunning">Replace</el-button><el-button v-if="replayUploadState === 'selected'" type="primary" :loading="replayImporting" @click.stop="analyzeReplayFile">Analyze File</el-button></div></div>
      </el-upload>
      <p v-if="replayError" class="replay-error">{{ replayError }}</p>
      <div v-if="replayAnalysis" class="mapping-review"><div><h3>Review Column Mapping</h3><p>System recommendations are preselected. Adjust any mapping before importing.</p></div><el-table :data="replayMappings" size="small" max-height="260"><el-table-column label="Required field" min-width="180"><template #default="{ row }">{{ replayFieldLabels[row.field_key] || row.field_label || row.field_key }}</template></el-table-column><el-table-column label="Spreadsheet column" min-width="240"><template #default="{ row }"><el-select v-model="replayColumnMapping[row.field_key]" placeholder="Not mapped" clearable style="width: 100%"><el-option v-for="column in replayColumns" :key="column" :label="column" :value="column" /></el-select></template></el-table-column><el-table-column label="Detection" width="130"><template #default="{ row }">{{ row.method }} · {{ Math.round(row.confidence * 100) }}%</template></el-table-column></el-table><div class="mapping-actions"><el-button @click="replayAnalysis = null">Cancel</el-button><el-button type="primary" :loading="replayImporting" @click="confirmReplayImport">Confirm Import</el-button></div></div>
      <div v-if="replayBatch" class="replay-preview"><div v-if="replayReadiness" class="readiness-counts"><span>Historical records <b>{{ replayReadiness.summary.historicalRecords }}</b></span><span>Ready to execute <b>{{ replayReadiness.summary.ready }}</b></span><span>Unavailable <b>{{ replayReadiness.summary.unavailable }}</b></span></div><el-button type="primary" :disabled="!replayReadiness?.summary?.ready" :loading="replayRunning" @click="runReplay">Run Inspection Replay</el-button></div>
      <el-collapse v-if="replayReadiness?.summary?.unavailable" class="unavailable-list"><el-collapse-item title="Unavailable historical records"><el-table :data="replayReadiness.items.filter((item: any) => item.status !== 'ready')" size="small"><el-table-column prop="hospitalizationNo" label="Hospitalization ID" width="180" /><el-table-column label="Status" width="190"><template #default="{ row }">{{ readinessStatus(row.status) }}</template></el-table-column><el-table-column prop="reason" label="Reason" min-width="360" /></el-table></el-collapse-item></el-collapse>
    </section>

    <section v-if="activeTask && activeRunMode === mode" class="run-status"><div><strong>{{ displayTaskName(activeTask) }}</strong><span>Task #{{ activeTask.id }} · {{ activeTask.status }}</span></div><el-progress :percentage="executionProgress" :status="activeTask.status === 'failed' ? 'exception' : activeTask.status === 'completed' ? 'success' : undefined" :indeterminate="activeTask.status === 'pending' || activeTask.status === 'running'" /></section>

    <section v-if="mode === 'replay' && alignment" class="alignment-summary"><h2>Historical Comparison Summary</h2><div class="summary-grid summary-grid--replay"><div><span>Historical records</span><strong>{{ alignment.summary.total }}</strong></div><div><span>Matched</span><strong>{{ alignment.summary.matched }}</strong></div><div><span>Disagreement</span><strong>{{ alignment.summary.disagreement }}</strong></div><div><span>Not evaluated</span><strong>{{ alignment.summary.notEvaluated }}</strong></div></div><el-table :data="alignment.items" size="small" max-height="320"><el-table-column prop="hospitalizationNo" label="Hospitalization ID" width="170" /><el-table-column prop="feijianIssue" label="Historical finding" min-width="260" show-overflow-tooltip /><el-table-column label="Comparison status" width="160"><template #default="{ row }"><el-tag size="small" effect="light" :type="alignmentTagType(row)">{{ alignmentStatus(row) }}</el-tag></template></el-table-column><el-table-column label="Details" min-width="270"><template #default="{ row }">{{ row.comparisonReason || row.matchReasons?.[0] || '—' }}</template></el-table-column><el-table-column label="Evidence" width="180"><template #default="{ row }"><el-button v-if="row.matchStatus === 'matched' && row.systemResultId" link type="primary" @click="activeCaseId = row.hospitalizationNo; activeResultId = row.systemResultId">View evidence</el-button><el-button v-else-if="row.comparisonStatus === 'disagreement' || row.matchStatus === 'disagreement' || row.matchStatus === 'partial' || row.matchStatus === 'unmatched'" link type="primary" @click="openMedicalRecord(row)">View medical record</el-button><el-button v-else-if="row.systemResultId" link type="primary" @click="activeCaseId = row.hospitalizationNo; activeResultId = row.systemResultId">View evidence</el-button><span v-else>—</span></template></el-table-column></el-table></section>

    <section v-if="activeTask && activeRunMode === mode && (activeTask.status === 'completed' || resultRows.length)" class="results-section"><div class="results-header"><div><h2>Audit Results</h2><p>{{ auditedCases }} audited case{{ auditedCases === 1 ? '' : 's' }} · {{ selectedRules.length || activeTask.selectedSchemas?.length || 0 }} executed rule{{ (selectedRules.length || activeTask.selectedSchemas?.length || 0) === 1 ? '' : 's' }} · {{ resultRows.length }} violation{{ resultRows.length === 1 ? '' : 's' }} found</p></div></div>
      <div v-if="resultRows.length" class="result-picker"><el-button v-for="row in resultRows" :key="row.id" :type="row.id === activeResultId ? 'primary' : 'default'" plain @click="chooseResult(row)">{{ row.hospitalization_id }} · {{ row.rule?.drug_name || 'Finding' }}</el-button></div>
      <div v-else-if="activeTask.status === 'completed'" class="no-violations"><el-icon><CircleCheck /></el-icon><div><strong>No violations detected</strong><p>The audit completed without detecting any violations.</p></div></div>
      <AuditDetail v-if="activeCaseId && resultRows.length" embedded :initial-task-id="activeTask.id" :initial-hospitalization-id="activeCaseId" :initial-result-id="activeResultId" />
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
.no-violations { display: flex; align-items: center; gap: 10px; margin-top: 14px; padding: 14px 16px; border: 1px solid #d9efdf; border-radius: 7px; background: #f6fcf7; }
.no-violations .el-icon { color: #58a66a; font-size: 22px; }
.no-violations strong { color: #2f5d3b; font-size: 14px; }
.no-violations p { margin: 3px 0 0; color: #647a6a; font-size: 13px; }
.recent-list { display: flex; flex-direction: column; align-items: flex-start; margin-top: 8px; }
.recent-list :deep(.el-button) { margin-left: 0; }
@media (max-width: 900px) { .config-grid { grid-template-columns: 1fr; }.summary-grid, .summary-grid--replay { grid-template-columns: repeat(2, 1fr); }.replay-heading { align-items: flex-start; }.replay-preview { grid-template-columns: 1fr; gap: 10px; }.replay-preview > .readiness-counts { flex-wrap: wrap; }.replay-preview > .el-button { justify-self: end; }.upload-empty, .upload-file-row { align-items: flex-start; flex-wrap: wrap; }.upload-empty > div, .file-meta { flex-basis: calc(100% - 45px); }.file-actions { width: 100%; justify-content: flex-end; } }
</style>
