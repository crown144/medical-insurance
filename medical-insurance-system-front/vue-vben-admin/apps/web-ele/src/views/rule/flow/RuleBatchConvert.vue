<script setup lang="ts">
import type {
  ExtractedRule,
  RuleImportStatus,
  RuleImportTask,
} from '../../../api/model/ruleImportModel';

import { computed, onMounted, onUnmounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import { Download, FileSearch, FileText, History, RotateCw, Upload } from '@vben/icons';
import { ElMessage, ElMessageBox } from 'element-plus';

import {
  cancelRuleImportApi,
  confirmRuleImportApi,
  deleteRuleImportTaskApi,
  downloadRuleImportExampleApi,
  downloadRuleImportResultApi,
  getExtractedRulesApi,
  getRuleImportTaskApi,
  getRuleImportTasksApi,
  uploadRuleImportApi,
} from '../../../api/ruleImport';
import { getRuleNameEnglish } from '#/config/rule-type';
import { generateRuleApi, getRuleList, updateRule } from '#/api/rule';

const ALLOWED_EXTS = ['pdf', 'xlsx', 'xls'];
const MAX_FILE_SIZE = 50 * 1024 * 1024;
const TERMINAL: RuleImportStatus[] = ['success', 'failed', 'canceled'];

const STATUS_LABELS: Record<RuleImportStatus, string> = {
  pending: 'Pending',
  parsing: 'Parsing',
  extracting: 'Extracting',
  success: 'Success',
  failed: 'Failed',
  canceled: 'Canceled',
};

const RULE_TYPE_LABELS: Record<string, string> = {
  DRUG_RESTRICTION: 'Restricted Medication Use',
  FREQUENCY_LIMIT: 'Excessive Frequency Billing',
  DUPLICATE_CHARGE: 'Duplicate Charge',
  PRICE_LIMIT: 'Over-standard Charge',
  CONSUMABLE_RESTRICTION: 'Consumable Restriction',
  OVER_EXAMINATION: 'Overutilization',
  OTHER: 'Other',
};

const TERM_TRANSLATIONS: Record<string, string> = {
  艾普拉唑: 'Ilaprazole',
  醋酸钙: 'Calcium acetate tablets',
  胃肠减压: 'Gastrointestinal decompression',
  耳部特殊治疗: 'Special ear treatment',
  静脉注射: 'Intravenous injection',
  静脉采血: 'Venous blood collection',
  动脉加压注射: 'Arterial pressure injection',
  动脉采血: 'Arterial blood collection',
  机械辅助排痰: 'Mechanical assisted sputum clearance',
  血气分析: 'Blood gas analysis',
  '血清碳酸氢盐(HCO3)测定': 'Serum bicarbonate (HCO3) test',
  尿液分析: 'Urinalysis',
  糖化血红蛋白测定: 'Glycated Hemoglobin Assay',
  尿沉渣白细胞分类: 'Urinary sediment leukocyte classification',
  尿蛋白定量: 'Urine protein quantification',
  '急诊监护费': 'Emergency monitoring fee',
  '急诊诊查费': 'Emergency consultation fee',
  '普通病房床位费': 'General ward bed fee',
};

const CONSTRAINT_TRANSLATIONS: Record<string, string> = {
  '限有十二指肠溃疡、反流性食管炎诊断患者的二线用药':
    'Limited to second-line treatment for patients diagnosed with duodenal ulcer or reflux esophagitis',
  '限有十二指肠溃疡、反流性食管炎诊断患者的二线用药。':
    'Limited to second-line treatment for patients diagnosed with duodenal ulcer or reflux esophagitis.',
  '使用艾普拉唑须有十二指肠溃疡、反流性食管炎诊断':
    'Use of ilaprazole requires a diagnosis of duodenal ulcer or reflux esophagitis',
  '使用醋酸钙须有高磷血症诊断':
    'Use of calcium acetate tablets requires a diagnosis of hyperphosphatemia',
  '插胃管加收10元':
    'An additional 10 yuan may be charged when a gastric tube is inserted',
  '原价79元，射频、激光、微波加收20元；等离子加收50元；冷冻减收55元':
    'The base price is 79 yuan; radiofrequency, laser, or microwave treatment may add 20 yuan; plasma treatment may add 50 yuan; cryotherapy should reduce the charge by 55 yuan',
  '“静脉注射”与“静脉采血”不能同时开':
    'Intravenous injection and venous blood collection cannot be ordered at the same time',
  '“动脉加压注射”与“动脉采血”不能同时开':
    'Arterial pressure injection and arterial blood collection cannot be ordered at the same time',
  '机械辅助排痰使用项目的数量总计超过上限数量，单日上限数量1，项目收费单位日':
    'The total quantity of mechanical assisted sputum clearance exceeds the allowed limit; the daily limit is 1 day',
  '使用项目的数量总计超过上限数量，单日上限数量1，项目收费单位日':
    'The total quantity of the service item exceeds the allowed limit; the daily limit is 1 day',
  '收取“血气分析”费用的同时收取“血清碳酸氢盐(HCO3)测定”费用':
    'Charging for blood gas analysis together with serum bicarbonate (HCO3) testing',
  '收取尿液分析费用时，同时收取尿沉渣白细胞分类费用或尿蛋白定量费用':
    'Charging for urinalysis together with urinary sediment leukocyte classification or urine protein quantification',
  '单日不得与急诊诊查费同时收费':
    'May not be charged together with emergency consultation fee on the same day',
  '急诊监护费单日不得与急诊诊查费同时收费':
    'Emergency monitoring fee may not be charged together with emergency consultation fee on the same day',
  '单日不得与普通病房床位费同时收费':
    'May not be charged on the same day as the general ward bed fee',
  '急诊监护费单日不得与普通病房床位费同时收费':
    'Emergency monitoring fee may not be charged on the same day as the general ward bed fee',
};

const POLICY_EXAMPLE = {
  key: 'policy-example',
  name: 'Policy_Example.pdf',
};

const activeTab = ref<'history' | 'upload'>('upload');
const route = useRoute();
const router = useRouter();
const isHospitalUpload = computed(() => route.path.startsWith('/policy-upload'));

const fileInputRef = ref<HTMLInputElement | null>(null);
const selectedFile = ref<File | null>(null);
const isDefaultExample = ref(false);
const defaultExampleLoading = ref(false);
const previewUrl = ref('');
const submitting = ref(false);

const currentTask = ref<null | RuleImportTask>(null);
const polling = ref(false);
let pollTimer: null | ReturnType<typeof setInterval> = null;

const rules = ref<ExtractedRule[]>([]);
const rulesLoading = ref(false);
const rulesTotal = ref(0);
const rulesPage = ref(1);
const rulesPageSize = ref(10);
const selectedRules = ref<ExtractedRule[]>([]);
const importing = ref(false);
const compilationSummary = ref<null | {
  total: number;
  compiled: number;
  failed: Array<{ name: string; message: string }>;
}>(null);
const hospitalCompiling = ref(false);
const compilationProcessed = computed(() => {
  const summary = compilationSummary.value;
  if (!summary) return 0;
  return hospitalCompiling.value
    ? Math.min(summary.total, summary.compiled + summary.failed.length)
    : summary.total;
});
const compilationProgress = computed(() => {
  const total = compilationSummary.value?.total || 0;
  return total ? Math.round((compilationProcessed.value * 100) / total) : 100;
});
const traceDialogVisible = ref(false);
const traceRule = ref<ExtractedRule | null>(null);

const historyList = ref<RuleImportTask[]>([]);
const historyLoading = ref(false);
const historyTotal = ref(0);
const historyPage = ref(1);
const historyPageSize = ref(10);

function formatFileSize(bytes: number) {
  if (!bytes) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1_048_576) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1_048_576).toFixed(1)} MB`;
}

function getStatusType(status: string) {
  const map: Record<string, string> = {
    pending: 'info',
    parsing: 'warning',
    extracting: 'warning',
    success: 'success',
    failed: 'danger',
    canceled: 'info',
  };
  return map[status] || 'info';
}

function getStatusLabel(status: RuleImportStatus | string) {
  return STATUS_LABELS[status as RuleImportStatus] || status || '-';
}

function ruleTypeLabel(t: string) {
  return RULE_TYPE_LABELS[t] || t || 'Uncategorized';
}

function ruleTypeTagType(t: string): 'danger' | 'info' | 'primary' | 'success' | 'warning' {
  const typeMap: Record<string, 'danger' | 'info' | 'primary' | 'success' | 'warning'> = {
    CONSUMABLE_RESTRICTION: 'warning',
    DRUG_RESTRICTION: 'primary',
    DUPLICATE_CHARGE: 'danger',
    FREQUENCY_LIMIT: 'warning',
    OVER_EXAMINATION: 'success',
    PRICE_LIMIT: 'danger',
  };
  return typeMap[t] || 'info';
}

function translateExtractedText(value?: string) {
  const text = (value || '').trim();
  if (!text) return '-';
  if (!/[\u4E00-\u9FFF]/.test(text)) return text;
  if (CONSTRAINT_TRANSLATIONS[text]) return CONSTRAINT_TRANSLATIONS[text];
  if (TERM_TRANSLATIONS[text]) return TERM_TRANSLATIONS[text];
  let translated = text;
  Object.entries(TERM_TRANSLATIONS)
    .sort(([left], [right]) => right.length - left.length)
    .forEach(([cn, en]) => {
      translated = translated.split(cn).join(en);
    });
  return translated === text ? text : translated;
}

function targetObjectText(row: ExtractedRule) {
  // Keep identical policy objects visibly identical even when an extraction
  // response includes a different per-row LLM translation.
  const candidate = TERM_TRANSLATIONS[row.constrained_object] ||
    row.constrained_object_en ||
    translateExtractedText(row.constrained_object);
  return getRuleNameEnglish(candidate) || candidate;
}

function constraintText(row: ExtractedRule) {
  const authoritative = CONSTRAINT_TRANSLATIONS[row.constraint_value];
  if (authoritative) return authoritative;
  return row.constraint_value_en || translateExtractedText(row.constraint_value);
}

function isRunning(task: null | RuleImportTask) {
  return !!task && !TERMINAL.includes(task.status);
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  polling.value = false;
}

async function pollOnce() {
  if (!currentTask.value) return;
  try {
    const task = await getRuleImportTaskApi(currentTask.value.id);
    currentTask.value = task;
    if (TERMINAL.includes(task.status)) {
      stopPolling();
      if (task.status === 'success') {
        ElMessage.success(`Conversion completed. ${task.rule_count} rules extracted.`);
        rulesPage.value = 1;
        await loadRules();
      } else if (task.status === 'failed') {
        ElMessage.error(task.error_detail || 'Conversion failed. Please review the error details.');
      }
      await loadHistory();
    }
  } catch {
    // Ignore one failed poll cycle and continue polling next time.
  }
}

function startPolling() {
  stopPolling();
  polling.value = true;
  pollTimer = setInterval(pollOnce, 2000);
}

function triggerFileSelect() {
  fileInputRef.value?.click();
}

const isSelectedPdf = computed(() => selectedFile.value?.type === 'application/pdf' ||
  selectedFile.value?.name.toLowerCase().endsWith('.pdf'));

/* Format pills are derived from the accepted-extension list so the dropzone
   states exactly what the validator will accept. */
const formatPills = computed(() => ALLOWED_EXTS.map((ext) => ext.toUpperCase()));

const isDragging = ref(false);
const selectedFileExt = computed(() => {
  const name = selectedFile.value?.name || '';
  return name.includes('.') ? name.split('.').pop()!.toUpperCase() : '';
});

function onDragOver(event: DragEvent) {
  event.preventDefault();
  isDragging.value = true;
}

function onDragLeave(event: DragEvent) {
  event.preventDefault();
  isDragging.value = false;
}

function onDrop(event: DragEvent) {
  event.preventDefault();
  isDragging.value = false;
  const file = event.dataTransfer?.files?.[0];
  if (file) validateAndSelect(file);
}

function clearPreview() {
  if (previewUrl.value) {
    URL.revokeObjectURL(previewUrl.value);
    previewUrl.value = '';
  }
}

function validateAndSelect(file: File, fromExample = false): boolean {
  const ext = file.name.includes('.')
    ? file.name.split('.').pop()!.toLowerCase()
    : '';
  if (!ALLOWED_EXTS.includes(ext)) {
    ElMessage.error(
      `Unsupported file type. Please upload a ${ALLOWED_EXTS.join(' / ')} file.`,
    );
    return false;
  }
  if (file.size > MAX_FILE_SIZE) {
    ElMessage.error('File is too large. Maximum size is 50 MB.');
    return false;
  }
  clearPreview();
  selectedFile.value = file;
  isDefaultExample.value = fromExample;
  if (ext === 'pdf') previewUrl.value = URL.createObjectURL(file);
  return true;
}

async function loadDefaultExample() {
  if (selectedFile.value || defaultExampleLoading.value) return;
  defaultExampleLoading.value = true;
  try {
    const blob = await downloadRuleImportExampleApi(POLICY_EXAMPLE.key);
    const file = new File([blob], POLICY_EXAMPLE.name, {
      type: blob.type || 'application/pdf',
    });
    if (!selectedFile.value) validateAndSelect(file, true);
  } catch {
    // The user can still choose a local policy file if the example is unavailable.
  } finally {
    defaultExampleLoading.value = false;
  }
}

function onFileChange(e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  if (!validateAndSelect(file)) input.value = '';
}

function validateForm(): boolean {
  if (!selectedFile.value) {
    ElMessage.warning('Please select a file to convert first.');
    return false;
  }
  return true;
}

async function handleSubmit() {
  if (!validateForm()) return;
  submitting.value = true;
  try {
    const res = await uploadRuleImportApi(selectedFile.value!);
    currentTask.value = res.task;
    rules.value = [];
    rulesTotal.value = 0;
    selectedRules.value = [];
    ElMessage.success(
      'Conversion task submitted and is now running in the background.',
    );
    startPolling();
    await loadHistory();
  } catch (error: any) {
    const msg =
      error?.response?.data?.error || error?.message || 'Submission failed';
    ElMessage.error(msg);
  } finally {
    submitting.value = false;
  }
}

function resetUpload() {
  stopPolling();
  clearPreview();
  selectedFile.value = null;
  isDefaultExample.value = false;
  currentTask.value = null;
  rules.value = [];
  rulesTotal.value = 0;
  selectedRules.value = [];
  if (fileInputRef.value) fileInputRef.value.value = '';
  void loadDefaultExample();
}

async function loadRules() {
  if (!currentTask.value) return;
  rulesLoading.value = true;
  try {
    const params: Record<string, any> = {
      page: rulesPage.value,
      page_size: rulesPageSize.value,
    };
    const res = await getExtractedRulesApi(currentTask.value.id, params);
    rules.value = res.results;
    rulesTotal.value = res.count;
  } catch (error: any) {
    const msg =
      error?.response?.data?.error ||
      error?.message ||
      'Failed to load extraction results';
    ElMessage.error(msg);
  } finally {
    rulesLoading.value = false;
  }
}

function onSelectionChange(rows: ExtractedRule[]) {
  selectedRules.value = rows;
}

function openTrace(row: ExtractedRule) {
  traceRule.value = row;
  traceDialogVisible.value = true;
}

function traceEntries(row: ExtractedRule): Array<[string, any]> {
  const evidence = row.evidence || {};
  const itemName = String(evidence['药品分类'] || '');
  const rowNumber = String(evidence['药品分类代码'] || '');
  const quantity = String(evidence['药品名称'] || '');

  // The frequency-policy PDF uses a different table schema. Its first page
  // is extracted with generic drug-list headers, which shifts these values.
  // Re-label only this well-identified layout; the stored source values stay
  // untouched and all other policy rows keep their original headers.
  if (
    row.rule_type === 'FREQUENCY_LIMIT' &&
    itemName === row.constrained_object &&
    /^\d+$/.test(rowNumber) &&
    /^\d+$/.test(quantity) &&
    evidence['剂型']
  ) {
    const correctedEntries: Array<[string, any]> = [
      ['序号', rowNumber],
      ['医疗服务项目名称', itemName],
      ['限定支付数量', quantity],
      ['检查逻辑', evidence['剂型']],
      ['备注', evidence['备注']],
    ];
    return correctedEntries.filter(([, value]) => value !== undefined && value !== '');
  }
  return Object.entries(evidence);
}

async function handleConfirmImport(selectAll: boolean) {
  if (!currentTask.value) return;
  if (!selectAll && selectedRules.value.length === 0) {
    ElMessage.warning(
      'Please select the rules to import, or choose "Import All".',
    );
    return;
  }
  importing.value = true;
  compilationSummary.value = null;
  try {
    const selectedBeforeImport = [...selectedRules.value];
    const payload = selectAll
      ? { select_all: true }
      : { rule_ids: selectedRules.value.map((r) => r.id) };
    const res = await confirmRuleImportApi(currentTask.value.id, payload);
    const compileSource = selectAll ? rules.value : selectedBeforeImport;
    const compileRuleIds = [...new Set([
      ...(res.rule_ids || []).map(String),
      ...(res.duplicate_rule_ids || []).map(String),
      ...compileSource
        .filter((item) => item.is_imported && item.imported_rule_id)
        .map((item) => String(item.imported_rule_id)),
    ])];
    const duplicateCount = res.duplicate_rule_ids?.length || 0;
    ElMessage.success(
      duplicateCount
        ? `Import completed: ${res.imported} imported; ${duplicateCount} duplicate rule${duplicateCount === 1 ? '' : 's'} skipped.`
        : `Import completed: ${res.imported} imported, ${res.skipped} skipped.`,
    );
    currentTask.value = res.task;
    await loadRules();
    await loadHistory();
    if (!isHospitalUpload.value) {
      if (!compileRuleIds.length) {
        ElMessage.info('No new rules were imported for compilation.');
        return;
      }
      await router.push({
        path: '/rule/import/compile',
        query: { mode: 'batch', ruleIds: compileRuleIds.join(',') },
      });
    } else {
      hospitalCompiling.value = true;
      try {
        await compileImportedRules(res.rule_ids || [], selectedBeforeImport);
      } finally {
        hospitalCompiling.value = false;
      }
    }
  } catch (error: any) {
    const msg = error?.response?.data?.error || error?.message || 'Import failed';
    ElMessage.error(msg);
  } finally {
    importing.value = false;
  }
}

async function compileImportedRules(importedRuleIds: string[], selected: ExtractedRule[]) {
  const selectedIds = new Set(selected.map((item) => item.id));
  const selectedImported = rules.value.filter((item) => selectedIds.has(item.id) && item.is_imported);
  const ruleIds = new Set([
    ...importedRuleIds.map(String),
    ...selectedImported.map((item) => String(item.imported_rule_id || '')).filter(Boolean),
  ]);
  if (!ruleIds.size) {
    compilationSummary.value = { total: 0, compiled: 0, failed: [] };
    return;
  }
  let raw: any;
  try {
    raw = await getRuleList({ paginate: 'false', ordering: 'id' });
  } catch (error: any) {
    compilationSummary.value = {
      total: ruleIds.size,
      compiled: 0,
      failed: [{ name: 'Audit library', message: error?.message || 'The new rules could not be loaded for compilation.' }],
    };
    return;
  }
  const library = raw?.results || (Array.isArray(raw) ? raw : []);
  const imported = library.filter((item: any) => ruleIds.has(String(item.ruleId || item.rule_id || '')));
  const failed: Array<{ name: string; message: string }> = [];
  let compiled = 0;
  compilationSummary.value = { total: imported.length, compiled, failed: [] };
  for (const rule of imported) {
    const name = getRuleNameEnglish(rule.drugName || rule.drug_name || '') || rule.drugName || rule.drug_name || 'Unnamed rule';
    try {
      const result = await generateRuleApi(rule.id);
      if (!result?.generated_code?.trim() || result.validation?.valid === false || result.binding_validation?.valid === false) {
        throw new Error(result?.validation?.errors?.join('; ') || result?.binding_validation?.errors?.join('; ') || 'Compilation needs rule-engineer review.');
      }
      await updateRule(rule.id, {
        drug_name: rule.drugName || rule.drug_name,
        ruleId: rule.ruleId || rule.rule_id,
        type: rule.type,
        description: rule.description,
        logicExpression: result.logical_expression,
        enabled: true,
        rule_code: result.generated_code,
      }, { compileScope: true });
      compiled += 1;
    } catch (error: any) {
      failed.push({ name, message: error?.message || 'Compilation needs rule-engineer review.' });
    }
    compilationSummary.value = { total: imported.length, compiled, failed: [...failed] };
  }
  compilationSummary.value = { total: imported.length, compiled, failed };
  ElMessage.success(`${compiled} rule${compiled === 1 ? '' : 's'} added to the audit library.`);
}

function returnToTaskExecution() {
  void router.push('/task/manage/execution');
}

async function handleDownload(taskId: number) {
  try {
    const blob = await downloadRuleImportResultApi(taskId);
    saveBlob(blob, `rule-extraction-task-${taskId}.json`);
  } catch (error: any) {
    const msg = error?.response?.data?.error || error?.message || 'Download failed';
    ElMessage.error(msg);
  }
}

function saveBlob(blob: Blob, filename: string) {
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.append(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
}

async function handleDownloadExample() {
  try {
    const blob = await downloadRuleImportExampleApi(POLICY_EXAMPLE.key);
    saveBlob(blob, POLICY_EXAMPLE.name);
  } catch (error: any) {
    const msg =
      error?.response?.data?.error ||
      error?.message ||
      'Example file download failed';
    ElMessage.error(msg);
  }
}

async function loadHistory() {
  historyLoading.value = true;
  try {
    const res = await getRuleImportTasksApi({
      page: historyPage.value,
      page_size: historyPageSize.value,
    });
    historyList.value = res.results;
    historyTotal.value = res.count;
  } catch (error: any) {
    const msg =
      error?.response?.data?.error || error?.message || 'Failed to load history';
    ElMessage.error(msg);
  } finally {
    historyLoading.value = false;
  }
}

async function viewHistoryTask(task: RuleImportTask) {
  stopPolling();
  currentTask.value = task;
  selectedRules.value = [];
  rulesPage.value = 1;
  activeTab.value = 'upload';
  if (isRunning(task)) {
    startPolling();
  } else if (task.status === 'success') {
    await loadRules();
  } else {
    rules.value = [];
    rulesTotal.value = 0;
  }
}

async function handleCancel(task: RuleImportTask) {
  try {
    await ElMessageBox.confirm(
      `Cancel task "${task.task_name}"?`,
      'Confirmation',
      { type: 'warning' },
    );
  } catch {
    return;
  }
  try {
    await cancelRuleImportApi(task.id);
    ElMessage.success('Task canceled.');
    if (currentTask.value?.id === task.id) {
      stopPolling();
      await pollOnce();
    }
    await loadHistory();
  } catch (error: any) {
    const msg =
      error?.response?.data?.error ||
      error?.message ||
      'Cancellation failed';
    ElMessage.error(msg);
  }
}

async function handleDelete(task: RuleImportTask) {
  try {
    await ElMessageBox.confirm(
      `Delete task "${task.task_name || task.file_name}" and its extracted records? This action cannot be undone.`,
      'Delete Conversion History',
      {
        confirmButtonText: 'Delete',
        confirmButtonClass: 'el-button--danger',
        type: 'warning',
      },
    );
  } catch {
    return;
  }

  try {
    await deleteRuleImportTaskApi(task.id);
    if (currentTask.value?.id === task.id) {
      resetUpload();
    }
    if (historyList.value.length === 1 && historyPage.value > 1) {
      historyPage.value -= 1;
    }
    await loadHistory();
    ElMessage.success('Conversion history deleted.');
  } catch (error: any) {
    const msg =
      error?.response?.data?.error || error?.message || 'Deletion failed';
    ElMessage.error(msg);
  }
}

const canImport = computed(
  () => currentTask.value?.status === 'success' && rulesTotal.value > 0,
);

onMounted(() => {
  loadHistory();
  loadDefaultExample();
});

onUnmounted(() => {
  stopPolling();
  clearPreview();
});
</script>

<template>
  <div class="page-wrap">
    <div class="content-card">
      <header class="page-title">
        <span class="page-title__icon" aria-hidden="true"><FileSearch :size="24" :stroke-width="1.75" /></span>
        <div class="title-copy">
          <h1 class="title-main">{{ isHospitalUpload ? 'Policy Upload' : 'Rule Discovery' }}</h1>
          <p class="title-sub">{{ isHospitalUpload ? 'Upload policy documents and add suitable rules to the audit library.' : 'Extract audit rules from policy documents.' }}</p>
        </div>
      </header>

      <el-tabs v-model="activeTab" class="main-tabs">
        <el-tab-pane :label="isHospitalUpload ? 'Upload Policy' : 'Upload & Convert'" name="upload">
          <div class="upload-panel">
            <div class="upload-panel__heading"><span class="section-icon"><FileText :size="18" aria-hidden="true" /></span><div><strong>Policy Document</strong><p>Upload a policy file to extract rules and inspect their source.</p></div><el-button class="header-action" type="primary" @click="handleDownloadExample"><Download :size="16" aria-hidden="true" />Download Policy Example</el-button></div>
            <div
              class="upload-box"
              :class="{ 'is-dragging': isDragging, 'has-file': !!selectedFile }"
              role="button"
              tabindex="0"
              aria-label="Choose a policy document"
              @click="triggerFileSelect"
              @keydown.enter.prevent="triggerFileSelect"
              @keydown.space.prevent="triggerFileSelect"
              @dragover="onDragOver"
              @dragleave="onDragLeave"
              @drop="onDrop"
            >
              <span class="upload-icon"><Upload :size="24" :stroke-width="1.75" aria-hidden="true" /></span>
              <div v-if="selectedFile" class="upload-file">
                <span class="file-badge">{{ selectedFileExt }}</span>
                <strong>{{ selectedFile.name }}</strong>
                <span class="file-ready"><span class="file-ready__dot" aria-hidden="true" />{{ isDefaultExample ? 'Default example · ' : '' }}{{ formatFileSize(selectedFile.size) }} · Ready to convert</span>
              </div>
              <div v-else class="upload-hint">
                <strong>{{ defaultExampleLoading ? 'Loading default example...' : 'Choose a policy file' }}</strong>
                <span>{{ defaultExampleLoading ? 'Preparing Policy_Example.pdf' : 'Drag &amp; drop, or browse' }}</span>
                <span class="format-pills">
                  <span v-for="fmt in formatPills" :key="fmt" class="format-pill">{{ fmt }}</span>
                </span>
              </div>
              <span class="upload-compliance">Max 50 MB · Encrypted at rest · Audit logged</span>
              <input
                ref="fileInputRef"
                type="file"
                accept=".pdf,.xlsx,.xls"
                style="display: none"
                @change="onFileChange"
              />
            </div>
            <div v-if="selectedFile" class="upload-preview">
              <div class="upload-preview__header">
                <span><FileText :size="16" aria-hidden="true" />Document Preview</span>
                <el-tag size="small" type="info">{{ isSelectedPdf ? 'PDF' : 'Spreadsheet' }}</el-tag>
              </div>
              <iframe
                v-if="isSelectedPdf && previewUrl"
                class="upload-preview__frame"
                :src="previewUrl"
                :title="`Preview of ${selectedFile.name}`"
              />
              <div v-else class="upload-preview__summary">
                <div class="upload-preview__filetype">{{ selectedFile.name.split('.').pop()?.toUpperCase() }}</div>
                <div>{{ selectedFile.name }}</div>
                <span>Spreadsheet preview is not available. The file is ready to convert.</span>
              </div>
            </div>
            <div class="form-actions">
              <el-button @click="resetUpload">Reset</el-button>
              <el-button
                type="primary"
                :loading="submitting"
                :disabled="polling || defaultExampleLoading"
                @click="handleSubmit"
              >
                <Upload v-if="!submitting" :size="16" aria-hidden="true" />{{ submitting ? 'Submitting...' : isHospitalUpload ? 'Discover Rules' : 'Start Conversion' }}
              </el-button>
            </div>
          </div>

          <div v-if="currentTask" class="task-status-panel">
            <div class="list-title"><RotateCw :size="18" aria-hidden="true" />Current Task</div>
            <div class="task-status-layout">
              <div class="task-status-summary">
                <div class="status-meta">
                  <span><small>Parsed Tables</small><strong>{{ currentTask.table_count }}</strong></span>
                  <span><small>Extracted Rules</small><strong>{{ currentTask.rule_count }}</strong></span>
                  <span><small>Imported</small><strong>{{ currentTask.imported_count }}</strong></span>
                </div>
              </div>
              <div class="task-status-progress">
                <div class="task-status-progress__label">
                  <span>Conversion Progress</span>
                  <span class="task-status-progress__state">
                    <el-tag :type="getStatusType(currentTask.status)" size="small">
                      {{ getStatusLabel(currentTask.status) }}
                    </el-tag>
                    <strong>{{ currentTask.progress }}%</strong>
                  </span>
                </div>
                <span v-if="polling" class="task-status-progress__hint">Auto-refreshing...</span>
                <el-progress
                  :percentage="currentTask.progress"
                  :show-text="false"
                  :status="
                    currentTask.status === 'failed'
                      ? 'exception'
                      : currentTask.status === 'success'
                        ? 'success'
                        : undefined
                  "
                />
              </div>
            </div>
            <el-alert
              v-if="currentTask.status === 'failed' && currentTask.error_detail"
              type="error"
              :title="currentTask.error_detail"
              :closable="false"
              show-icon
              class="mt-2"
            />
          </div>

          <div
            v-if="currentTask && currentTask.status === 'success'"
            class="result-panel"
          >
            <div class="result-header">
              <div class="result-header__title"><span class="section-icon"><FileSearch :size="18" aria-hidden="true" /></span><div class="list-title">Extracted Rules <span class="result-count">{{ rulesTotal }}</span></div></div>
              <div class="result-actions">
                <el-button
                  type="primary"
                  size="small"
                  :loading="importing"
                  :disabled="!canImport || selectedRules.length === 0"
                  @click="handleConfirmImport(false)"
                >
                  Import &amp; Compile Selected ({{ selectedRules.length }})
                </el-button>
              </div>
            </div>

            <div class="table-card extracted-rules-table">
              <el-table
                :data="rules"
                v-loading="rulesLoading"
                size="small"
                style="width: 100%"
                @selection-change="onSelectionChange"
              >
                <el-table-column type="selection" width="44" />
                <el-table-column prop="seq" label="No." width="68" align="center" />
                <el-table-column label="Rule Category" min-width="150">
                  <template #default="{ row }">
                    <el-tag size="small" effect="light" :type="ruleTypeTagType(row.rule_type)" :class="{ 'rule-tag--duplicate': row.rule_type === 'DUPLICATE_CHARGE' }">
                      {{ ruleTypeLabel(row.rule_type) }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column
                  label="Constraint Object"
                  min-width="190"
                >
                  <template #default="{ row }">
                    <span class="object-name">{{ targetObjectText(row) }}</span>
                  </template>
                </el-table-column>
                <el-table-column
                  label="Constraint Condition"
                  min-width="300"
                >
                  <template #default="{ row }">
                    <span class="condition-text">{{ constraintText(row) }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="Trace" width="105" align="center">
                  <template #default="{ row }">
                    <el-button link type="primary" @click="openTrace(row)"><FileSearch :size="15" aria-hidden="true" />View</el-button>
                  </template>
                </el-table-column>
                <el-table-column label="Imported" width="105" align="center">
                  <template #default="{ row }">
                    <el-tag
                      :type="row.is_imported ? 'success' : 'info'"
                      size="small"
                    >
                      {{ row.is_imported ? 'Yes' : 'No' }}
                    </el-tag>
                  </template>
                </el-table-column>
                <template #empty>
                  <el-empty description="No extracted rules yet" />
                </template>
              </el-table>
              <div class="pager">
                <el-pagination
                  v-model:current-page="rulesPage"
                  v-model:page-size="rulesPageSize"
                  :total="rulesTotal"
                  :page-sizes="[10, 20, 50, 100]"
                  layout="total, sizes, prev, pager, next"
                  background
                  small
                  @size-change="loadRules"
                  @current-change="loadRules"
                />
              </div>
            </div>
          </div>

          <section v-if="isHospitalUpload && compilationSummary" class="hospital-compilation-summary">
            <header class="hospital-summary__header">
              <div class="hospital-summary__title">
                <span class="section-icon"><FileSearch :size="18" aria-hidden="true" /></span>
                <div>
                  <strong>Audit Library Update</strong>
                  <p>Import and compilation results for the selected policy rules.</p>
                </div>
              </div>
              <el-tag :type="hospitalCompiling ? 'warning' : compilationSummary.failed.length ? 'warning' : 'success'" effect="light">
                {{ hospitalCompiling ? 'Compiling' : compilationSummary.failed.length ? 'Completed with review' : 'Completed' }}
              </el-tag>
            </header>

            <div class="hospital-summary__body">
              <div class="hospital-summary__metrics">
                <span><small>New Rules</small><strong>{{ compilationSummary.total }}</strong></span>
                <span><small>Compiled</small><strong>{{ compilationSummary.compiled }}</strong></span>
                <span><small>Needs Review</small><strong>{{ compilationSummary.failed.length }}</strong></span>
                <span><small>Processed</small><strong>{{ compilationProcessed }} / {{ compilationSummary.total }}</strong></span>
              </div>

              <div v-if="compilationSummary.total" class="hospital-summary__progress">
                <div><span>Compilation Progress</span><strong>{{ compilationProgress }}%</strong></div>
                <el-progress :percentage="compilationProgress" :show-text="false" />
              </div>

              <div
                class="hospital-summary__message"
                :class="{
                  'hospital-summary__message--empty': !compilationSummary.total,
                  'hospital-summary__message--warning': compilationSummary.failed.length,
                }"
              >
                <strong v-if="hospitalCompiling">Compiling imported rules</strong>
                <strong v-else-if="!compilationSummary.total">No new rules added</strong>
                <strong v-else-if="compilationSummary.failed.length">Compilation completed with items to review</strong>
                <strong v-else>Rules are ready for Task Execution</strong>
                <p v-if="hospitalCompiling">{{ compilationProcessed }} of {{ compilationSummary.total }} rules have been processed.</p>
                <p v-else-if="!compilationSummary.total">The selected rules are already available in the audit library.</p>
                <p v-else>{{ compilationSummary.compiled }} of {{ compilationSummary.total }} new rules were compiled successfully.</p>
              </div>

              <el-alert
                v-if="compilationSummary.failed.length"
                class="hospital-summary__alert"
                type="warning"
                :closable="false"
                show-icon
                title="Some rules need Rule Engineer review"
              >
                <ul>
                  <li v-for="item in compilationSummary.failed" :key="item.name"><strong>{{ item.name }}:</strong> {{ item.message }}</li>
                </ul>
              </el-alert>
            </div>

            <footer class="hospital-summary__footer">
              <el-button type="primary" :disabled="hospitalCompiling" @click="returnToTaskExecution">Return to Task Execution</el-button>
            </footer>
          </section>

          <el-empty
            v-if="!currentTask"
            description="Upload a file and start the conversion process"
            class="empty-task"
          />
        </el-tab-pane>

        <el-tab-pane :label="isHospitalUpload ? 'Recent Uploads' : 'Conversion History'" name="history">
          <div class="tab-header">
            <div class="tab-header__title"><span class="section-icon"><History :size="18" aria-hidden="true" /></span><div><div class="list-title">Conversion History</div><div class="tab-desc">Review previous tasks, revisit results and download outputs.</div></div></div>
            <el-button size="small" @click="loadHistory"><RotateCw :size="16" aria-hidden="true" />Refresh</el-button>
          </div>

          <div class="table-card">
            <el-table
              :data="historyList"
              v-loading="historyLoading"
              style="width: 100%"
            >
              <el-table-column prop="id" label="ID" width="64" align="center" />
              <el-table-column
                prop="task_name"
                label="Task Name"
                min-width="180"
                show-overflow-tooltip
              />
              <el-table-column
                prop="file_name"
                label="File"
                min-width="160"
                show-overflow-tooltip
              />
              <el-table-column label="Status" width="100" align="center">
                <template #default="{ row }">
                  <el-tag :type="getStatusType(row.status)" size="small">
                    {{ getStatusLabel(row.status) }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="Progress" width="80" align="center">
                <template #default="{ row }">{{ row.progress }}%</template>
              </el-table-column>
              <el-table-column
                prop="rule_count"
                label="Rules"
                width="80"
                align="center"
              />
              <el-table-column
                prop="imported_count"
                label="Imported"
                width="80"
                align="center"
              />
              <el-table-column prop="created_at" label="Created At" width="170">
                <template #default="{ row }">
                  {{ new Date(row.created_at).toLocaleString('en-US', { hour12: false }) }}
                </template>
              </el-table-column>
              <el-table-column
                label="Actions"
                width="230"
                fixed="right"
                align="center"
              >
                <template #default="{ row }">
                  <el-button type="primary" link @click="viewHistoryTask(row)">
                    View
                  </el-button>
                  <el-button
                    v-if="row.status === 'success'"
                    type="primary"
                    link
                    @click="handleDownload(row.id)"
                  >
                    Download
                  </el-button>
                  <el-button
                    v-if="!['success', 'failed', 'canceled'].includes(row.status)"
                    type="danger"
                    link
                    @click="handleCancel(row)"
                  >
                    Cancel
                  </el-button>
                  <el-button
                    v-else
                    type="danger"
                    link
                    @click="handleDelete(row)"
                  >
                    Delete
                  </el-button>
                </template>
              </el-table-column>
              <template #empty>
                <el-empty description="No conversion tasks yet" />
              </template>
            </el-table>
            <div class="pager">
              <el-pagination
                v-model:current-page="historyPage"
                v-model:page-size="historyPageSize"
                :total="historyTotal"
                :page-sizes="[10, 20, 50, 100]"
                layout="total, sizes, prev, pager, next"
                background
                small
                @size-change="loadHistory"
                @current-change="loadHistory"
              />
            </div>
          </div>
        </el-tab-pane>
      </el-tabs>
      <el-dialog v-model="traceDialogVisible" title="Policy Record" width="720px">
        <template v-if="traceRule">
          <div class="trace-location">
            {{ traceRule.source?.file_name || 'Original policy file' }}
            <span v-if="traceRule.source?.page"> · Page {{ traceRule.source.page }}</span>
          </div>
          <div class="trace-caption">Original policy record</div>
          <el-descriptions :column="1" border class="trace-record">
            <el-descriptions-item
              v-for="([key, value], index) in traceEntries(traceRule)"
              :key="`${key}-${index}`"
              :label="key"
            >
              {{ value || '-' }}
            </el-descriptions-item>
          </el-descriptions>
          <el-empty
            v-if="traceEntries(traceRule).length === 0"
            description="No original row data is available for this rule."
          />
        </template>
      </el-dialog>
    </div>
  </div>
</template>

<style scoped>
.rule-tag--duplicate {
  --el-tag-bg-color: #f3efff;
  --el-tag-border-color: #d9cbfa;
  --el-tag-text-color: #7551b8;
}

/* The live definition of the page shell lives further down, next to the
   rest of the workspace styles. This earlier copy only carried the
   gradient and a shadowed card; both are gone. */
.page-wrap {
  box-sizing: border-box;
  min-height: calc(100vh - 36px);
  padding: 18px;
}
.content-card {
  padding: 20px 20px 18px;
}
.page-title {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  padding: 6px 0 14px;
  margin-bottom: 14px;
  border-bottom: 1px solid #eef2f7;
}
.title-copy {
  flex: 1;
  min-width: 0;
}
.main-tabs {
  box-shadow: none;
}
.main-tabs :deep(.el-tabs__header) {
  margin: 0;
  background: #f8faff;
}
.main-tabs :deep(.el-tabs__item) {
  font-weight: 600;
}
.main-tabs :deep(.el-tabs__content) {
  padding: 20px 18px 2px;
}

.upload-panel {
  display: flex;
  gap: 24px;
  align-items: stretch;
  flex-wrap: wrap;
  padding: 22px;
  background: linear-gradient(115deg, #f8fbff, #fff);
  border: 1px solid #e6edf8;
  border-radius: 12px;
}
.upload-box {
  display: flex;
  flex: 0 0 310px;
  flex-direction: column;
  gap: 8px;
  align-items: center;
  justify-content: center;
  height: 260px;
  cursor: pointer;
  background: #fff;
  border: 1.5px dashed #9bbcf2;
  border-radius: 12px;
  transition: all 0.2s ease;
}
.upload-box:hover {
  border-color: #409eff;
  box-shadow: 0 8px 20px rgb(64 158 255 / 12%);
  transform: translateY(-1px);
}
.upload-preview {
  display: flex;
  flex: 1 1 420px;
  flex-direction: column;
  min-width: 0;
  height: 260px;
  overflow: hidden;
  background: #fff;
  border: 1px solid #dbe6f5;
  border-radius: 12px;
  box-shadow: 0 4px 14px rgb(45 75 120 / 7%);
}
.upload-preview__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 34px;
  padding: 0 10px 0 12px;
  font-size: 12px;
  font-weight: 700;
  color: #405976;
  background: #f7faff;
  border-bottom: 1px solid #e7eef8;
}
.upload-preview__frame {
  width: 100%;
  flex: 1;
  border: 0;
  background: #f2f5f9;
}
.upload-preview__summary {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 7px;
  justify-content: center;
  padding: 14px;
  overflow: hidden;
  font-size: 12px;
  color: #5e718b;
  word-break: break-word;
}
.upload-preview__summary span {
  line-height: 1.45;
  color: #8a9ab0;
}
.upload-preview__filetype {
  font-size: 20px;
  font-weight: 800;
  letter-spacing: 0.06em;
  color: #5782c7;
}
.upload-icon {
  font-size: 40px;
  color: #c0ccda;
}
.upload-file {
  padding: 0 12px;
  font-size: 13px;
  color: #409eff;
  text-align: center;
  word-break: break-all;
}
.upload-hint {
  padding: 0 12px;
  font-size: 13px;
  color: #8a94a6;
  text-align: center;
}
.form-actions {
  flex-basis: 100%;
  display: flex;
  gap: 12px;
  justify-content: flex-end;
  margin-top: -4px;
}

.task-status-panel {
  padding: 14px 16px;
  margin-top: 18px;
  background: #f7faff;
  border: 1px solid #dfeafa;
  border-radius: 10px;
}
.status-row {
  display: flex;
  gap: 10px;
  align-items: center;
}
.status-name {
  font-size: 14px;
  font-weight: 600;
  color: #1f2d3d;
}
.status-meta {
  display: flex;
  gap: 20px;
  margin-top: 8px;
  font-size: 13px;
  color: #667085;
}

.result-panel {
  margin-top: 18px;
}
.result-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 22px 2px 12px;
}
.result-actions {
  display: flex;
  gap: 8px;
  align-items: center;
}
.list-title {
  margin-bottom: 0;
  font-size: 16px;
  font-weight: 700;
  color: #203759;
}
.table-card {
  padding: 8px;
  background: #fff;
  border: 1px solid #eef2f7;
  border-radius: 10px;
  overflow: hidden;
}
.extracted-rules-table :deep(.el-table__header th.el-table__cell) {
  height: 48px;
  font-size: 12px;
  font-weight: 750;
  letter-spacing: 0.02em;
  color: #294664;
  background: #eaf1fb;
}
.extracted-rules-table :deep(.el-table__row td.el-table__cell) {
  padding-top: 12px;
  padding-bottom: 12px;
}
.extracted-rules-table :deep(.el-table__row:hover > td.el-table__cell) {
  background: #f5f9ff;
}
.object-name {
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  font-weight: 650;
  color: #263d59;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.condition-text {
  line-height: 1.55;
  color: #465b76;
}
.trace-location {
  margin-bottom: 14px;
  font-size: 13px;
  color: #697b96;
}
.trace-caption {
  margin-bottom: 8px;
  font-size: 14px;
  font-weight: 700;
  color: #294664;
}
.trace-record :deep(.el-descriptions__label) {
  width: 160px;
  font-weight: 650;
  color: #405976;
  background: #f6f9fe;
}
.trace-record :deep(.el-descriptions__content) {
  line-height: 1.6;
  color: #354b65;
  white-space: pre-wrap;
}
.pager {
  display: flex;
  justify-content: flex-end;
  padding: 10px 4px 2px;
}

.tab-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}
.tab-desc {
  font-size: 13px;
  color: #8a94a6;
}
.muted {
  font-size: 12px;
  color: #909399;
}
.mt-2 {
  margin-top: 8px;
}
.mt-3 {
  margin-top: 16px;
}

/* Match the Rule Compilation workspace while keeping Discovery's source color. */
.page-wrap { --rf-ink:#0f172a; --rf-muted:#64748b; --rf-line:#e2e8f0; box-sizing:border-box; padding:16px clamp(16px,2vw,32px) 32px; color:var(--rf-ink); background:#f5f7fb; }
.content-card { padding:0; background:transparent; border:0; border-radius:0; box-shadow:none; }
.page-title { gap:10px; align-items:center; min-height:56px; padding:0 0 8px; margin-bottom:12px; border-bottom:1px solid #e2e8f0; }
.page-title__icon { display:grid; flex:0 0 32px; width:32px; height:32px; place-items:center; color:#0e7490; background:#ecfeff; border:1px solid #c8eaf0; border-radius:8px; }
.title-copy { min-width:0; }
.title-main { margin:0; color:#0f172a; font-size:24px; font-weight:650; line-height:1.15; letter-spacing:-.015em; }
.title-sub { margin:2px 0 0; color:#475569; font-size:13px; line-height:18px; }
.header-action { min-height:40px; margin-left:auto; padding:0 14px; color:#fff; background:#2563eb; border-color:#2563eb; border-radius:8px; font-size:14px; font-weight:600; }
.header-action:hover { color:#fff; background:#1d4ed8; border-color:#1d4ed8; }
.header-action svg, .form-actions svg, .result-actions svg, .tab-header .el-button svg, .extracted-rules-table .el-button svg { flex:none; margin-right:7px; }
.main-tabs { background:transparent; border:0; box-shadow:none; }
.main-tabs :deep(.el-tabs__header) { margin:0 0 14px; background:transparent; border-bottom:1px solid #dfe5ef; }
.main-tabs :deep(.el-tabs__nav-wrap::after) { display:none; }
.main-tabs :deep(.el-tabs__item) { height:44px; padding:0 22px; color:#475569; font-size:14px; font-weight:500; }
.main-tabs :deep(.el-tabs__item.is-active) { color:#1d4ed8; font-weight:600; }
.main-tabs :deep(.el-tabs__active-bar) { height:2px; background:#2563eb; }
.main-tabs :deep(.el-tabs__content) { overflow:visible; padding:0; }
/* PANEL surface: white ground, hairline border, no shadow. */
.upload-panel { display:grid; grid-template-columns:minmax(0,1fr); gap:16px 20px; padding:20px; background:white; border:1px solid #e2e8f0; border-radius:10px; box-shadow:none; }
.upload-panel:has(.upload-preview) { grid-template-columns:minmax(0,1fr) minmax(0,1fr); }
.upload-panel__heading { display:flex; grid-column:1 / -1; gap:12px; align-items:center; padding-bottom:2px; }
.upload-panel__heading strong { color:#0f172a; font-size:16px; font-weight:600; }
.upload-panel__heading p { margin:3px 0 0; color:#64748b; font-size:13px; line-height:20px; }
.section-icon { display:grid; flex:0 0 32px; width:32px; height:32px; place-items:center; color:#0e7490; background:#ecfeff; border-radius:8px; }
.upload-box { width:100%; min-width:0; height:210px; padding:20px; gap:12px; background:#f8fafc; border:1px dashed #8aa0bb; border-radius:8px; transition:background 120ms ease,border-color 120ms ease,border-style 120ms ease,box-shadow 120ms ease; }
.upload-box:hover, .upload-box:focus-visible { background:#f0f9fc; border-color:#0e7490; border-style:solid; box-shadow:0 0 0 3px rgb(14 116 144 / 12%); transform:none; outline:none; }
.upload-box.is-dragging { background:rgb(14 116 144 / 8%); border-color:#0e7490; border-style:solid; box-shadow:0 0 0 4px rgb(14 116 144 / 14%); }
.upload-box.has-file { background:#fff; border-style:solid; border-color:#c8eaf0; }
.format-pills { display:inline-flex; align-self:center; gap:6px; margin-top:2px; }
.format-pill { padding:2px 8px; color:#0e7490; background:#ecfeff; border:1px solid #c8eaf0; border-radius:999px; font-size:11px; font-weight:700; letter-spacing:.04em; }
.file-badge { display:inline-flex; align-self:center; padding:2px 8px; color:#0e7490; background:#ecfeff; border:1px solid #c8eaf0; border-radius:999px; font-size:11px; font-weight:700; letter-spacing:.04em; }
.file-ready { display:inline-flex; align-items:center; gap:6px; align-self:center; }
.file-ready__dot { width:7px; height:7px; border-radius:50%; background:#15803d; }
.upload-compliance { align-self:center; color:#94a3b8; font-size:11px; letter-spacing:.01em; }
.upload-icon { display:grid; width:48px; height:48px; place-items:center; color:#0e7490; background:#ecfeff; border:1px solid #c8eaf0; border-radius:12px; }
.upload-hint, .upload-file { display:flex; flex-direction:column; gap:5px; max-width:100%; padding:0 12px; color:#475569; font-size:13px; line-height:20px; text-align:center; overflow-wrap:anywhere; word-break:normal; }
.upload-hint strong, .upload-file strong { color:#0f172a; font-size:16px; font-weight:600; line-height:24px; }
.upload-hint span, .upload-file span { color:#64748b; }
.upload-preview { min-width:0; height:210px; border-color:#e2e8f0; border-radius:8px; box-shadow:none; }
.upload-preview__header { min-height:42px; padding:0 14px; color:#334155; background:#f8fafc; border-bottom-color:#e2e8f0; font-size:13px; }
.upload-preview__header > span { display:inline-flex; gap:8px; align-items:center; }
.upload-preview__header svg { color:#0e7490; }
.upload-preview__summary { padding:16px; color:#475569; font-size:14px; overflow-wrap:anywhere; word-break:normal; }
.upload-preview__summary span { color:#64748b; }
.upload-preview__filetype { color:#0e7490; font-size:24px; }
.form-actions { grid-column:1 / -1; gap:8px; justify-content:flex-end; margin:0; padding-top:2px; }
.form-actions .el-button { min-height:40px; margin:0; padding:0 16px; border-radius:8px; font-size:14px; }
.form-actions .el-button--primary { color:#fff; background:#2563eb; border-color:#2563eb; font-weight:600; }
.form-actions .el-button--primary:hover { background:#1d4ed8; border-color:#1d4ed8; }
.task-status-panel { margin-top:24px; padding:18px 20px; background:#fff; border:1px solid #e2e8f0; border-radius:12px; }
.task-status-panel .list-title { margin-bottom:12px; }
.task-status-layout { display:grid; grid-template-columns:minmax(0,1.35fr) minmax(220px,.65fr); gap:24px; align-items:center; }
.task-status-summary { min-width:0; }
.list-title { display:inline-flex; gap:9px; align-items:center; color:#0f172a; font-size:16px; font-weight:600; line-height:24px; }
.list-title svg { color:#0e7490; }
.task-status-progress { min-width:0; padding-left:24px; border-left:1px solid #e2e8f0; }
.task-status-progress__label { display:flex; align-items:center; justify-content:space-between; gap:12px; margin-bottom:10px; color:#64748b; font-size:12px; }
.task-status-progress__state { display:inline-flex; align-items:center; gap:8px; }
.task-status-progress__label strong { color:#2563eb; font-size:18px; font-weight:650; font-variant-numeric:tabular-nums; }
.task-status-progress__hint { display:block; margin:-4px 0 8px; color:#64748b; font-size:11px; }
.task-status-panel :deep(.el-progress-bar__outer) { height:7px !important; background:#e9eef5; }
.status-meta { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:0; margin-top:0; }
.status-meta > span { display:flex; align-items:baseline; justify-content:space-between; gap:12px; min-width:0; padding:0 16px; border-right:1px solid #e2e8f0; }
.status-meta > span:first-child { padding-left:0; }
.status-meta > span:last-child { border:0; }
.status-meta small { min-width:0; color:#64748b; font-size:12px; white-space:nowrap; }
.status-meta strong { color:#0f172a; font-size:18px; line-height:24px; font-weight:650; font-variant-numeric:tabular-nums; }
.status-meta > span:nth-child(2) strong { color:#0e7490; }
.status-meta > span:nth-child(3) strong { color:#15803d; }
.result-panel { margin-top:24px; }
.result-header { gap:16px; flex-wrap:wrap; align-items:center; margin:0 0 12px; }
.result-header__title, .tab-header__title { display:flex; gap:12px; align-items:center; min-width:0; }
.result-count { display:inline-grid; min-width:24px; height:24px; padding:0 5px; place-items:center; color:#0e7490; background:#ecfeff; border-radius:6px; font-size:12px; font-variant-numeric:tabular-nums; }
.result-actions { flex-wrap:wrap; margin-left:auto; }
.result-actions .el-button { min-height:36px; margin:0; border-radius:8px; }
.result-actions .el-button--primary { background:#2563eb; border-color:#2563eb; }
.result-actions :deep(.el-select__wrapper) { min-height:36px; border-radius:8px; }
.table-card { padding:0; overflow:hidden; background:#fff; border:1px solid #e2e8f0; border-radius:12px; }
/* Horizontal rules only - the vertical grid is noise in a dense table. */
.table-card :deep(th.el-table__cell), .extracted-rules-table :deep(.el-table__header th.el-table__cell) { height:40px; color:#64748b; background:#f8fafc; font-size:11px; font-weight:600; letter-spacing:.01em; }
.extracted-rules-table :deep(.el-table__header th.el-table__cell) { color:#0f172a; font-weight:700; }
.table-card :deep(td.el-table__cell) { padding:11px 0; color:#334155; font-size:13px; line-height:20px; }
.table-card :deep(.el-table__row:hover > td.el-table__cell) { background:#f8fafc; }
.table-card :deep(.el-table__cell) { border-right:none; }
.table-card :deep(.el-table--border .el-table__inner-wrapper::after) { display:none; }
.table-card :deep(.el-table__row td .cell) { white-space:normal; overflow-wrap:anywhere; }
.object-name { max-width:100%; overflow:visible; color:#0f172a; font-size:14px; font-weight:600; text-overflow:clip; white-space:normal; overflow-wrap:anywhere; }
.condition-text { color:#334155; font-size:14px; line-height:22px; white-space:normal; overflow-wrap:anywhere; }
.extracted-rules-table :deep(.el-tag) { max-width:100%; height:auto; min-height:24px; white-space:normal; line-height:18px; }
.extracted-rules-table :deep(.el-tag__content) { white-space:normal; }
.extracted-rules-table :deep(.el-table-column--selection .cell) { display:grid; place-items:center; padding:0 8px; }
.extracted-rules-table :deep(.el-table-column--selection .el-checkbox) { transform:scale(1.12); }
.extracted-rules-table :deep(.el-table-column--selection .el-checkbox__inner) { width:17px; height:17px; border:1.5px solid #2563eb; border-radius:4px; background:#fff; }
.extracted-rules-table :deep(.el-table-column--selection .el-checkbox__input.is-checked .el-checkbox__inner), .extracted-rules-table :deep(.el-table-column--selection .el-checkbox__input.is-indeterminate .el-checkbox__inner) { background:#2563eb; border-color:#2563eb; }
.pager { padding:12px 16px; border-top:1px solid #e2e8f0; }
.pager :deep(.el-pagination) { flex-wrap:wrap; }
.tab-header { gap:16px; margin-bottom:16px; }
.tab-desc { margin-top:3px; color:#64748b; font-size:13px; line-height:20px; }
.tab-header .el-button { min-height:36px; border-radius:8px; }
.hospital-compilation-summary { margin-top:24px; overflow:hidden; background:#fff; border:1px solid #e2e8f0; border-radius:12px; }
.hospital-summary__header { display:flex; gap:16px; align-items:center; justify-content:space-between; padding:16px 20px; background:#f8fafc; border-bottom:1px solid #e2e8f0; }
.hospital-summary__title { display:flex; gap:12px; align-items:center; min-width:0; }
.hospital-summary__title strong { color:#0f172a; font-size:16px; font-weight:600; line-height:24px; }
.hospital-summary__title p { margin:2px 0 0; color:#64748b; font-size:12px; line-height:18px; }
.hospital-summary__header :deep(.el-tag) { flex:none; border-radius:6px; font-weight:600; }
.hospital-summary__body { display:flex; flex-direction:column; gap:16px; padding:20px; }
.hospital-summary__metrics { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); padding:16px 0; background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; }
.hospital-summary__metrics > span { display:flex; min-width:0; flex-direction:column; gap:3px; padding:0 18px; border-right:1px solid #e2e8f0; }
.hospital-summary__metrics > span:last-child { border-right:0; }
.hospital-summary__metrics small { color:#64748b; font-size:12px; line-height:18px; }
.hospital-summary__metrics strong { color:#0f172a; font-size:24px; font-weight:650; line-height:32px; font-variant-numeric:tabular-nums; }
.hospital-summary__metrics > span:nth-child(2) strong { color:#15803d; }
.hospital-summary__metrics > span:nth-child(3) strong { color:#b45309; }
.hospital-summary__metrics > span:nth-child(4) strong { color:#2563eb; }
.hospital-summary__progress > div { display:flex; align-items:center; justify-content:space-between; margin-bottom:8px; color:#475569; font-size:12px; }
.hospital-summary__progress > div strong { color:#2563eb; font-variant-numeric:tabular-nums; }
.hospital-summary__progress :deep(.el-progress-bar__outer) { height:7px !important; background:#e9eef5; }
.hospital-summary__message { padding:14px 16px; background:#f0fdf4; border:1px solid #bbf7d0; border-left:3px solid #15803d; border-radius:8px; }
.hospital-summary__message--empty { background:#f8fafc; border-color:#dbe3ee; border-left-color:#64748b; }
.hospital-summary__message--warning { background:#fffbeb; border-color:#fde68a; border-left-color:#d97706; }
.hospital-summary__message strong { color:#0f172a; font-size:14px; font-weight:600; }
.hospital-summary__message p { margin:3px 0 0; color:#475569; font-size:13px; line-height:20px; }
.hospital-summary__alert ul { margin:8px 0 0; padding-left:20px; }
.hospital-summary__alert li { margin-top:4px; color:#475569; line-height:20px; overflow-wrap:anywhere; }
.hospital-summary__footer { display:flex; justify-content:flex-end; padding:14px 20px; background:#fff; border-top:1px solid #e2e8f0; }
.hospital-summary__footer .el-button { min-height:38px; margin:0; border-radius:8px; }
.trace-location { padding:12px 14px; color:#0e7490; background:#ecfeff; border-left:3px solid #0e7490; border-radius:6px; font-size:13px; overflow-wrap:anywhere; }
.trace-caption { color:#0f172a; font-size:15px; }
.trace-record :deep(.el-descriptions__label) { color:#475569; background:#f8fafc; }
.trace-record :deep(.el-descriptions__content) { color:#334155; overflow-wrap:anywhere; }
.empty-task { min-height:170px; margin-top:20px; padding:22px; background:#fff; border:1px solid #e2e8f0; border-radius:12px; }
.empty-task :deep(.el-empty__image) { width:72px; height:72px; }
.empty-task :deep(.el-empty__description) { margin-top:8px; }
.empty-task :deep(.el-empty__description p) { color:#64748b; font-size:13px; }
@media (prefers-reduced-motion:reduce) { .upload-box { transition:none; } }


@media (max-width: 1024px) {
  .upload-panel:has(.upload-preview) { grid-template-columns:minmax(0,1fr); }
  .upload-panel__heading, .form-actions { grid-column:1; }
  .upload-box { height:190px; }
  .upload-preview { height:240px; }
  .result-actions { margin-left:0; }
  .status-meta { grid-template-columns:repeat(3,minmax(0,1fr)); }
  .hospital-summary__metrics { grid-template-columns:repeat(2,minmax(0,1fr)); row-gap:16px; }
  .hospital-summary__metrics > span:nth-child(2) { border-right:0; }
  .hospital-summary__metrics > span:nth-child(n+3) { padding-top:16px; border-top:1px solid #e2e8f0; }
}
@media (max-width: 768px) {
  .page-title { align-items:flex-start; flex-wrap:wrap; }
  .title-main { font-size:24px; }
  .page-title__icon { width:36px; height:36px; border-radius:10px; }
  .header-action { margin-left:0; }
  .upload-panel { flex-direction:column; }
  .upload-box { flex-basis:auto; width:100%; }
  .upload-preview { flex-basis:auto; width:100%; height:240px; }
  .result-header { align-items:flex-start; flex-direction:column; gap:12px; }
  .result-actions { flex-wrap:wrap; }
  .task-status-layout { grid-template-columns:minmax(0,1fr); gap:16px; }
  .task-status-progress { padding:16px 0 0; border-top:1px solid #e2e8f0; border-left:0; }
  .status-meta { grid-template-columns:minmax(0,1fr); }
  .status-meta > span { padding:8px 0; border-right:0; border-bottom:1px solid #e2e8f0; }
  .status-meta > span:last-child { border-bottom:0; }
  .status-meta strong { font-size:20px; }
  .result-actions .el-button { margin:0; }
  .hospital-summary__header { align-items:flex-start; flex-direction:column; }
  .hospital-summary__metrics { grid-template-columns:minmax(0,1fr); padding:0; row-gap:0; }
  .hospital-summary__metrics > span { padding:12px 16px; border-right:0; border-top:1px solid #e2e8f0; }
  .hospital-summary__metrics > span:first-child { border-top:0; }
  .hospital-summary__metrics > span:nth-child(n+3) { padding-top:12px; }
  .hospital-summary__footer { justify-content:stretch; }
  .hospital-summary__footer .el-button { width:100%; }
}
</style>
