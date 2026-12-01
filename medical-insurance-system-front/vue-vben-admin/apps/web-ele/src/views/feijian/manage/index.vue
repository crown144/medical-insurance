<script setup lang="ts">
import type {
  AlignResultsResponse,
  AlignmentResult,
  ColumnMatch,
  FeiJianImportBatch,
  FeiJianRawRecord,
  FeiJianStats,
  PreviewRecord,
} from '../../../api/model/feijianModel';

import { computed, onMounted, reactive, ref } from 'vue';
import { useRouter } from 'vue-router';

import {
  DataAnalysis,
  DocumentChecked,
  Download,
  Refresh,
  Search,
  Upload,
} from '@element-plus/icons-vue';
import {
  ElIcon,
  ElMessage,
} from 'element-plus';
import {
  getRuleDescriptionEnglish,
  getRuleNameEnglish,
  getRuleTypeLabel,
  getViolationReasonEnglish,
} from '../../../config/rule-type';

import {
  alignFeiJianResultsApi,
  buildFeiJianAuditTaskApi,
  confirmFeiJianImportApi,
  downloadFeiJianExampleApi,
  getImportBatchesApi,
  getFeiJianStatsApi,
  getRawRecordsApi,
  previewFeiJianImportApi,
  uploadFeiJianFileApi,
} from '../../../api/feijian';

// ==================== 状态定义 ====================

const activeTab = ref('import');
const router = useRouter();
const stats = ref<FeiJianStats>({
  totalImports: 0,
  totalRawRecords: 0,
  auditTaskCount: 0,
  alignmentRate: 0,
  diffCount: 0,
  unresolvedDiffCount: 0,
});

// ---- 导入 ----
const importBatches = ref<FeiJianImportBatch[]>([]);
const importBatchesLoading = ref(false);
const uploading = ref(false);
const analyzing = ref(false);

// 上传分析结果
const currentBatch = ref<FeiJianImportBatch | null>(null);
const analysisMappings = ref<ColumnMatch[]>([]);
const analysisColumns = ref<string[]>([]);
const analysisSamples = ref<Record<string, any>[]>([]);
const unmappedFields = ref<string[]>([]);
const unmappedColumns = ref<string[]>([]);
const showAnalysis = ref(false);

// 用户确认的列映射 {fieldKey: columnName}
const confirmedMapping = ref<Record<string, string>>({});

// 预览
const previewLoading = ref(false);
const previewRecords = ref<PreviewRecord[]>([]);
const showPreview = ref(false);

// 导入确认
const importing = ref(false);

// ---- 原始记录 ----
const rawRecords = ref<FeiJianRawRecord[]>([]);
const rawLoading = ref(false);
const rawTotal = ref(0);
const rawPage = ref(1);
const rawPageSize = ref(10);
const rawFilter = reactive({ batchId: '', keyword: '' });

// ---- 自动审查构建 ----
const auditBuildLoading = ref(false);
const auditBatchId = ref<number | null>(null);
const auditTaskName = ref('');
const auditExecuteNow = ref(true);
const auditSelectedSchemas = ref<string[]>([
  '超限定用药',
  '重复收费',
  '超标准收费',
]);
const auditBuildResult = ref<any | null>(null);
const auditSchemaOptions = [
  { label: 'Restricted Medication', value: '超限定用药' },
  { label: 'Duplicate Charge', value: '重复收费' },
  { label: 'Over-standard Charge', value: '超标准收费' },
];
const successfulBatches = computed(() =>
  importBatches.value.filter((batch) => batch.status === 'success'),
);
const selectedAuditBatch = computed(() =>
  successfulBatches.value.find((batch) => batch.id === auditBatchId.value),
);

// ---- 结果对齐 ----
const alignmentBatchId = ref<number | null>(null);
const alignmentTaskId = ref('');
const alignmentLoading = ref(false);
const alignmentResult = ref<AlignResultsResponse | null>(null);
const alignmentItems = ref<AlignmentResult[]>([]);
const alignmentPage = ref(1);
const alignmentPageSize = ref(10);
const alignmentTotal = ref(0);
const alignmentUseLlm = ref(false);
const alignmentDetailVisible = ref(false);
const selectedAlignmentDetail = ref<AlignmentResult | null>(null);
const selectedAlignmentBatch = computed(() =>
  successfulBatches.value.find((batch) => batch.id === alignmentBatchId.value),
);

// ==================== 工具函数 ====================

function formatFileSize(bytes: number) {
  if (!bytes) return '0 B';
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1048576) return (bytes / 1024).toFixed(1) + ' KB';
  return (bytes / 1048576).toFixed(1) + ' MB';
}

function getBatchStatusType(status: string) {
  const map: Record<string, string> = {
    uploading: 'info', analyzing: 'warning', mapping: 'warning',
    importing: 'warning', success: 'success', failed: 'danger',
  };
  return map[status] || 'info';
}

function systemIssueText(row?: AlignmentResult | null) {
  const issue = row?.systemIssue || '';
  if (!issue) return '-';
  return (
    getViolationReasonEnglish(issue) ||
    getRuleDescriptionEnglish(issue) ||
    issue
  );
}

function systemViolationItemText(row?: AlignmentResult | null) {
  const item = row?.systemViolationItem?.trim() || '';
  if (!item) return '';
  return getRuleNameEnglish(item) || item;
}

function getBatchStatusLabel(status: string, fallback?: string) {
  const map: Record<string, string> = {
    uploading: 'Uploading',
    analyzing: 'Analyzing',
    mapping: 'Mapping Required',
    importing: 'Importing',
    success: 'Imported',
    failed: 'Failed',
  };
  return map[status] || fallback || status || '-';
}

function getConfidenceColor(confidence: number) {
  if (confidence >= 0.8) return '#67c23a';
  if (confidence >= 0.5) return '#e6a23c';
  return '#f56c6c';
}

function getMethodLabel(method: string) {
  const map: Record<string, string> = {
    'regex': 'Regex Matching',
    'regex+data': 'Regex + Data Validation',
    'llm': 'LLM-assisted',
  };
  return map[method] || method;
}

function getMatchStatusType(status: string) {
  const map: Record<string, string> = {
    matched: 'success',
    partial: 'warning',
    unmatched: 'danger',
    'system-only': 'info',
  };
  return map[status] || 'info';
}

function getMatchStatusLabel(status: string, fallback?: string) {
  const map: Record<string, string> = {
    matched: 'Matched',
    partial: 'Partial Match',
    unmatched: 'Inspection Only',
    'system-only': 'System Only',
  };
  return map[status] || fallback || status || '-';
}

const matchReasonEnglishMap: Record<string, string> = {
  '住院号一致': 'Hospitalization ID matches',
  '问题类型归一后一致': 'Normalized issue categories match',
  '双方问题类型可识别但不完全一致':
    'Both issue categories were recognized but do not fully match',
  '问题描述文本相似': 'Issue descriptions are similar',
  '关键药品/项目中英文一致':
    'Key medication/item matches',
  '金额接近': 'The involved amounts are similar',
  '同住院号下未找到对应飞检问题':
    'No corresponding inspection issue was found for this hospitalization ID',
};

function getMatchReasonEnglish(reason: string) {
  const text = reason.trim();
  if (!text) return '';
  if (matchReasonEnglishMap[text]) return matchReasonEnglishMap[text];
  if (text.startsWith('大模型复核：') || text.startsWith('大模型复核:')) {
    return 'LLM review confirms semantic alignment';
  }
  return text;
}

function getVisibleMatchReasons(reasons?: string[]) {
  const translated = (reasons || [])
    .filter((reason) => !/(amount|金额|费用|元|proximity)/i.test(reason))
    .map(getMatchReasonEnglish)
    .filter(Boolean);
  return Array.from(new Set(translated));
}

// 目标字段标签映射
const fieldLabels: Record<string, string> = {
  hospitalization_no: 'Hospitalization ID',
  patient_name: 'Patient Name',
  hospital_name: 'Medical Institution',
  admission_date: 'Admission Date',
  discharge_date: 'Discharge Date',
  issue_category: 'Issue Category',
  issue_description: 'Issue Description',
  involved_amount: 'Involved Amount',
  audit_org: 'Inspection Agency',
  audit_date: 'Inspection Date',
};

// ==================== 数据加载 ====================

async function loadStats() {
  try {
    const data = await getFeiJianStatsApi();
    if (data) stats.value = data;
  } catch {
    // 后端未就绪时用默认值
  }
}

async function loadImportBatches() {
  importBatchesLoading.value = true;
  try {
    const res = await getImportBatchesApi();
    importBatches.value = res.items;
    // 同时更新统计
    if (res.items.length > 0) {
      stats.value.totalImports = res.items.filter(
        (b) => b.status === 'success',
      ).length;
    }
  } catch {
    // 后端未就绪
  } finally {
    importBatchesLoading.value = false;
  }
}

async function loadRawRecords() {
  rawLoading.value = true;
  try {
    const params: any = { page: rawPage.value, page_size: rawPageSize.value };
    if (rawFilter.batchId) params.import_batch = rawFilter.batchId;
    if (rawFilter.keyword) params.hospitalization_no = rawFilter.keyword;
    const res = await getRawRecordsApi(params);
    rawRecords.value = res.items;
    rawTotal.value = res.total;
    stats.value.totalRawRecords = res.total;
  } catch {
    // 后端未就绪
  } finally {
    rawLoading.value = false;
  }
}

// ==================== 导入流程 ====================

async function handleDownloadExample() {
  try {
    const blob = await downloadFeiJianExampleApi();
    const url = window.URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = 'inspection_result.xlsx';
    document.body.append(link);
    link.click();
    link.remove();
    window.URL.revokeObjectURL(url);
  } catch {
    ElMessage.error('Failed to download the example file.');
  }
}

/** 步骤1: 选择文件并上传分析 */
async function handleFileUpload(file: File) {
  showAnalysis.value = false;
  showPreview.value = false;
  uploading.value = true;
  analyzing.value = true;

  try {
    const result = await uploadFeiJianFileApi(file);
    currentBatch.value = result.batch;
    analysisMappings.value = result.analysis.mappings;
    analysisColumns.value = result.analysis.columns;
    analysisSamples.value = result.analysis.sample_rows;
    unmappedFields.value = result.analysis.unmapped_fields;
    unmappedColumns.value = result.analysis.unmapped_columns;

    // 构建确认映射
    confirmedMapping.value = {};
    for (const m of result.analysis.mappings) {
      confirmedMapping.value[m.field_key] = m.column_name;
    }

    showAnalysis.value = true;
    ElMessage.success('File analysis completed. Please confirm the column mapping.');
  } catch (error: any) {
    const msg = error?.response?.data?.error || error?.message || 'Upload failed.';
    ElMessage.error(msg);
  } finally {
    uploading.value = false;
    analyzing.value = false;
  }
}

/** 步骤2: 用户修改映射 */
function updateMapping(fieldKey: string, columnName: string) {
  confirmedMapping.value[fieldKey] = columnName;
}

/** 步骤3: 预览 */
async function handlePreview() {
  if (!currentBatch.value) return;
  previewLoading.value = true;
  try {
    const result = await previewFeiJianImportApi({
      batch_id: currentBatch.value.id,
      column_mapping: confirmedMapping.value,
      limit: 10,
    });
    previewRecords.value = result.preview;
    showPreview.value = true;
  } catch (error: any) {
    const msg = error?.response?.data?.error || error?.message || 'Preview failed.';
    ElMessage.error(msg);
  } finally {
    previewLoading.value = false;
  }
}

/** 步骤4: 确认导入 */
async function handleConfirmImport() {
  if (!currentBatch.value) return;
  importing.value = true;
  try {
    const result = await confirmFeiJianImportApi({
      batch_id: currentBatch.value.id,
      column_mapping: confirmedMapping.value,
    });
    ElMessage.success(
      `Import completed: ${result.summary.success} of ${result.summary.total} records succeeded.`,
    );
    showAnalysis.value = false;
    showPreview.value = false;
    currentBatch.value = null;
    await loadImportBatches();
    await loadRawRecords();
    await loadStats();
  } catch (error: any) {
    const msg = error?.response?.data?.error || error?.message || 'Import failed.';
    ElMessage.error(msg);
  } finally {
    importing.value = false;
  }
}

/** 重置导入流程 */
async function handleBuildAuditTask() {
  if (!auditBatchId.value) {
    ElMessage.warning('Please select an import batch.');
    return;
  }
  if (auditSelectedSchemas.value.length === 0) {
    ElMessage.warning('Please select at least one audit scheme.');
    return;
  }
  auditBuildLoading.value = true;
  try {
    const result = await buildFeiJianAuditTaskApi(auditBatchId.value, {
      execute: auditExecuteNow.value,
      name: auditTaskName.value.trim() || undefined,
      selectedSchemas: auditSelectedSchemas.value,
    });
    auditBuildResult.value = result;
    ElMessage.success(
      `Audit task "${result.task.name}" created with ${result.hospitalization_count} hospitalization IDs.`,
    );
    await loadImportBatches();
    await loadRawRecords();
    await loadStats();
  } catch (error: any) {
    const msg = error?.response?.data?.error || error?.message || 'Failed to create the audit task.';
    ElMessage.error(msg);
  } finally {
    auditBuildLoading.value = false;
  }
}

async function handleAlignResults(resetPage = false) {
  if (!alignmentBatchId.value) {
    ElMessage.warning('Please select an import batch.');
    return;
  }
  if (resetPage) {
    alignmentPage.value = 1;
  }

  const taskIdText = alignmentTaskId.value.trim();
  const taskId = taskIdText ? Number(taskIdText) : undefined;
  if (taskIdText && Number.isNaN(taskId)) {
    ElMessage.warning('Task ID must be numeric.');
    return;
  }

  alignmentLoading.value = true;
  try {
    const result = await alignFeiJianResultsApi(alignmentBatchId.value, {
      page: alignmentPage.value,
      page_size: alignmentPageSize.value,
      task_id: taskId,
      use_llm: alignmentUseLlm.value,
    });
    alignmentResult.value = result;
    alignmentItems.value = result.items;
    alignmentTotal.value = result.pagination.total;
    stats.value.alignmentRate = result.summary.alignmentRate;
    stats.value.diffCount = result.summary.diffCount;
    stats.value.unresolvedDiffCount = result.summary.unresolvedDiffCount;
    const llmText = result.llm_enabled ? ', with LLM review enabled' : '';
    ElMessage.success(`Alignment completed: ${result.summary.alignmentRate}% alignment rate${llmText}.`);
  } catch (error: any) {
    const msg = error?.response?.data?.error || error?.message || 'Result alignment failed.';
    ElMessage.error(msg);
  } finally {
    alignmentLoading.value = false;
  }
}

function showAlignmentDetail(row: AlignmentResult) {
  selectedAlignmentDetail.value = row;
  alignmentDetailVisible.value = true;
}

function openSystemResultDetail(row?: AlignmentResult | null) {
  const target = row || selectedAlignmentDetail.value;
  if (!target?.systemResultId) {
    ElMessage.warning('No system violation detail is available for this row.');
    return;
  }
  router.push({
    name: 'ResultAuditViewDetail',
    query: {
      hospitalizationId: target.hospitalizationNo,
      resultId: target.systemResultId,
      taskId: target.auditTaskId,
    },
  });
}

function resetImport() {
  showAnalysis.value = false;
  showPreview.value = false;
  currentBatch.value = null;
  analysisMappings.value = [];
  previewRecords.value = [];
  confirmedMapping.value = {};
}

/** 文件上传触发 */
const fileInputRef = ref<HTMLInputElement | null>(null);
function triggerFileInput() {
  fileInputRef.value?.click();
}
function onFileInputChange(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (file) {
    handleFileUpload(file);
  }
  input.value = '';
}

// ==================== 生命周期 ====================

onMounted(() => {
  loadStats();
  loadImportBatches();
  loadRawRecords();
});
</script>

<template>
  <div class="page-wrap">
    <div class="content-card">
      <!-- 页面标题 -->
      <div class="page-title">
        <div class="title-block">
          <span class="title-block__icon" aria-hidden="true">
            <ElIcon :size="24"><DocumentChecked /></ElIcon>
          </span>
          <div class="title-block__copy">
            <div class="title-block__main">Inspection Comparison</div>
            <div class="title-block__sub">
              Inspection import → automated audit task construction → result alignment
            </div>
          </div>
        </div>
      </div>

      <!-- 统计卡片 -->
      <div class="stats-row">
        <div class="stat-card">
          <div class="stat-value stat-value--navy">{{ stats.totalImports }}</div>
          <div class="stat-label">Import Batches</div>
        </div>
        <div class="stat-card">
          <div class="stat-value stat-value--clinical">{{ stats.totalRawRecords }}</div>
          <div class="stat-label">Raw Records</div>
        </div>
        <div class="stat-card">
          <div class="stat-value stat-value--clinical">{{ stats.auditTaskCount }}</div>
          <div class="stat-label">Audit Tasks</div>
        </div>
        <div class="stat-card">
          <div class="stat-value stat-value--navy">{{ stats.alignmentRate }}%</div>
          <div class="stat-label">Alignment Rate</div>
        </div>
        <div class="stat-card">
          <div class="stat-value stat-value--review">{{ stats.diffCount }}</div>
          <div class="stat-label">Total Differences</div>
        </div>
        <div class="stat-card">
          <div class="stat-value stat-value--violation">{{ stats.unresolvedDiffCount }}</div>
          <div class="stat-label">Unresolved Differences</div>
        </div>
      </div>

      <!-- Tab 切换 -->
      <el-tabs v-model="activeTab" type="border-card" class="main-tabs" @tab-change="(tab: string) => { if (tab === 'records') loadRawRecords(); if (tab === 'import') loadImportBatches(); }">

        <!-- ==================== Tab 1: 飞检结果导入 ==================== -->
        <el-tab-pane label="Inspection Import" name="import">
          <div class="tab-header">
            <div class="tab-copy">
              <div class="tab-title">Inspection Result File Import</div>
              <div class="tab-desc">
                Extract hospitalization IDs and issue information from inspection result files, automatically parse the column structure, and import the records.
              </div>
            </div>
            <div class="tab-actions">
              <el-button :icon="Download" @click="handleDownloadExample">
                Example File Download
              </el-button>
              <el-button type="primary" :icon="Upload" :loading="uploading" @click="triggerFileInput">
                {{ uploading ? 'Analyzing...' : 'Upload Inspection File' }}
              </el-button>
              <input ref="fileInputRef" type="file" accept=".xlsx,.xls,.csv" style="display: none" @change="onFileInputChange" />
            </div>
          </div>

          <!-- 分析结果：列映射确认 -->
          <div v-if="showAnalysis && currentBatch" class="analysis-panel">
            <el-alert
              :title="`File '${currentBatch.file_name}' analyzed. Please confirm the column mapping before importing.`"
              type="success"
              :closable="false"
              show-icon
              class="mb-3"
            />

            <div class="analysis-grid">
              <!-- 左：列映射 -->
              <div class="analysis-left">
                <div class="list-title">Column Mapping Confirmation</div>
                <div class="table-card">
                  <div class="mapping-table-wrap">
                  <table class="mapping-table">
                    <thead>
                      <tr>
                        <th>Target Field</th>
                        <th>Matched Column</th>
                        <th>Confidence</th>
                        <th>Method</th>
                        <th>Manual Adjustment</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="m in analysisMappings" :key="m.field_key">
                        <td class="field-label-cell">
                          <span class="required-mark">*</span>
                          {{ fieldLabels[m.field_key] || m.field_label }}
                        </td>
                        <td>
                          <el-tag size="small" type="success">{{ m.column_name }}</el-tag>
                        </td>
                        <td>
                          <span :style="{ color: getConfidenceColor(m.confidence), fontWeight: 'bold' }">
                            {{ (m.confidence * 100).toFixed(0) }}%
                          </span>
                        </td>
                        <td>
                          <el-tag size="small" type="info">{{ getMethodLabel(m.method) }}</el-tag>
                        </td>
                        <td>
                          <el-select
                            :model-value="confirmedMapping[m.field_key]"
                            size="small"
                            style="width: 150px"
                            @change="(val: string) => updateMapping(m.field_key, val)"
                          >
                            <el-option
                              v-for="col in analysisColumns"
                              :key="col"
                              :label="col"
                              :value="col"
                            />
                          </el-select>
                        </td>
                      </tr>
                      <!-- 未匹配的字段 -->
                      <tr v-for="field in unmappedFields" :key="field" class="unmapped-row">
                        <td class="field-label-cell">
                          <span class="required-mark">*</span>
                          {{ fieldLabels[field] || field }}
                        </td>
                        <td colspan="3">
                          <el-tag size="small" type="danger">Unmatched</el-tag>
                        </td>
                        <td>
                          <el-select
                            :model-value="confirmedMapping[field] || ''"
                            size="small"
                            placeholder="Select manually"
                            clearable
                            style="width: 150px"
                            @change="(val: string) => updateMapping(field, val)"
                          >
                            <el-option
                              v-for="col in unmappedColumns"
                              :key="col"
                              :label="col"
                              :value="col"
                            />
                          </el-select>
                        </td>
                      </tr>
                    </tbody>
                  </table>
                  </div>
                </div>
              </div>

              <!-- 右：样本数据 -->
              <div class="analysis-right">
                <div class="list-title">Sample Preview (First 5 Rows)</div>
                <div class="sample-table-wrap">
                  <table class="sample-table">
                    <thead>
                      <tr>
                        <th v-for="col in analysisColumns.slice(0, 6)" :key="col">{{ col }}</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="(row, i) in analysisSamples" :key="i">
                        <td v-for="col in analysisColumns.slice(0, 6)" :key="col">
                          {{ row[col] ?? '' }}
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>

                <div v-if="unmappedColumns.length" class="mt-3">
                  <span class="muted">Unrecognized columns:</span>
                  <el-tag v-for="col in unmappedColumns" :key="col" size="small" class="mr-1" type="info">{{ col }}</el-tag>
                </div>
              </div>
            </div>

            <!-- 预览 -->
            <div v-if="showPreview" class="mt-3">
              <div class="list-title">Import Preview</div>
              <div class="table-card">
                <el-table :data="previewRecords" border size="small" style="width: 100%">
                  <el-table-column prop="row_index" label="Row" width="70" align="center" />
                  <el-table-column prop="hospitalization_no" label="Hospitalization ID" width="150" />
                  <el-table-column prop="patient_name" label="Patient" width="80" />
                  <el-table-column prop="hospital_name" label="Medical Institution" min-width="140" />
                  <el-table-column label="Issue Category" width="130">
                    <template #default="{ row }">
                      {{ getRuleTypeLabel(row.issue_category) }}
                    </template>
                  </el-table-column>
                  <el-table-column prop="issue_description" label="Issue Description" min-width="160" show-overflow-tooltip />
                  <el-table-column label="Amount" width="110" align="center">
                    <template #default="{ row }">{{ row.involved_amount?.toLocaleString('en-US') }}</template>
                  </el-table-column>
                </el-table>
              </div>
            </div>

            <!-- 操作按钮 -->
            <div class="mt-3 flex justify-end gap-3">
              <el-button @click="resetImport">Cancel</el-button>
              <el-button :loading="previewLoading" @click="handlePreview">Preview Import</el-button>
              <el-button type="primary" :loading="importing" @click="handleConfirmImport">
                Confirm Import
              </el-button>
            </div>
          </div>

          <!-- 导入批次列表 -->
          <div class="list-title" style="margin-top: 16px">Import Batch Records</div>
          <div class="table-card">
            <el-table :data="importBatches" v-loading="importBatchesLoading" border style="width: 100%" class="task-table">
              <el-table-column prop="file_name" label="File Name" min-width="280" />
              <el-table-column label="File Size" width="110" align="center">
                <template #default="{ row }">{{ formatFileSize(row.file_size) }}</template>
              </el-table-column>
              <el-table-column label="Records" width="90" align="center">
                <template #default="{ row }">{{ row.record_count || row.success_count || '-' }}</template>
              </el-table-column>
              <el-table-column label="Status" width="100" align="center">
                <template #default="{ row }">
                  <el-tag :type="getBatchStatusType(row.status)" size="small">
                    {{ getBatchStatusLabel(row.status, row.status_label) }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="created_at" label="Imported At" width="180" align="center" />
              <el-table-column label="Actions" width="140" align="center">
                <template #default="{ row }">
                  <el-button link type="primary" :icon="Search" @click="rawFilter.batchId = String(row.id); activeTab = 'records';">View Records</el-button>
                </template>
              </el-table-column>
              <template #empty><el-empty description="No import records available." /></template>
            </el-table>
          </div>
        </el-tab-pane>

        <!-- ==================== Tab 2: 原始记录查看 ==================== -->
        <el-tab-pane label="Raw Records" name="records">
          <div class="tab-header">
            <span class="tab-desc">View imported inspection raw records.</span>
          </div>

          <div class="query-card">
            <div class="query-row">
              <div class="query-left">
                <div class="query-item">
                  <div class="query-label">Hospitalization ID</div>
                  <el-input v-model="rawFilter.keyword" placeholder="Enter hospitalization ID" clearable style="width: 180px" @keyup.enter="loadRawRecords" />
                </div>
                <div class="query-item">
                  <div class="query-label">Batch</div>
                  <el-select v-model="rawFilter.batchId" placeholder="All" clearable style="width: 200px" @change="loadRawRecords">
                    <el-option v-for="b in importBatches" :key="b.id" :label="b.file_name" :value="String(b.id)" />
                  </el-select>
                </div>
                <div class="query-actions">
                  <el-button type="primary" :icon="Search" @click="loadRawRecords">Search</el-button>
                  <el-button :icon="Refresh" @click="rawFilter.keyword = ''; rawFilter.batchId = ''; loadRawRecords();">Reset</el-button>
                </div>
              </div>
            </div>
          </div>

          <div class="list-title">Raw Record List</div>
          <div class="table-card">
            <el-table :data="rawRecords" v-loading="rawLoading" border style="width: 100%" class="task-table">
              <el-table-column prop="hospitalization_no" label="Hospitalization ID" width="150" align="center" />
              <el-table-column prop="patient_name" label="Patient" width="80" align="center" />
              <el-table-column prop="hospital_name" label="Medical Institution" min-width="160" />
              <el-table-column label="Issue Category" width="130" align="center">
                <template #default="{ row }">
                  {{ getRuleTypeLabel(row.issue_category) }}
                </template>
              </el-table-column>
              <el-table-column prop="issue_description" label="Issue Description" min-width="200" show-overflow-tooltip />
              <el-table-column prop="audit_org" label="Inspection Agency" width="150" align="center" />
              <el-table-column prop="audit_date" label="Inspection Date" width="110" align="center" />
              <el-table-column prop="import_file_name" label="Source File" min-width="180" show-overflow-tooltip />
              <template #empty><el-empty description="No data available." /></template>
            </el-table>
            <div class="pager">
              <el-pagination
                v-model:current-page="rawPage"
                :page-size="rawPageSize"
                :total="rawTotal"
                :page-sizes="[10, 20, 50]"
                layout="total, sizes, prev, pager, next"
                background
                small
                @size-change="(v: number) => { rawPageSize = v; loadRawRecords(); }"
                @current-change="() => loadRawRecords()"
              />
            </div>
          </div>
        </el-tab-pane>

        <!-- ==================== Tab 3: 自动审查构建 ==================== -->
        <el-tab-pane label="Audit Task Construction" name="audit">
          <div class="tab-header">
            <span class="tab-desc">Create audit tasks from hospitalization IDs in imported inspection batches and optionally submit them to the execution queue immediately.</span>
          </div>
          <div class="audit-build-panel">
            <div class="query-card">
              <div class="query-row">
                <div class="query-left">
                  <div class="query-item">
                    <div class="query-label">Import Batch</div>
                    <el-select
                      v-model="auditBatchId"
                      placeholder="Select a successfully imported batch"
                      filterable
                      style="width: 320px"
                    >
                      <el-option
                        v-for="batch in successfulBatches"
                        :key="batch.id"
                        :label="`${batch.file_name} (${batch.success_count || batch.record_count} records)`"
                        :value="batch.id"
                      />
                    </el-select>
                  </div>
                  <div class="query-item">
                    <div class="query-label">Task Name</div>
                    <el-input
                      v-model="auditTaskName"
                      clearable
                      placeholder="Leave blank to auto-generate"
                      style="width: 260px"
                    />
                  </div>
                  <div class="query-item">
                    <div class="query-label">Audit Schemes</div>
                    <el-select
                      v-model="auditSelectedSchemas"
                      multiple
                      collapse-tags
                      collapse-tags-tooltip
                      style="width: 300px"
                    >
                      <el-option
                        v-for="item in auditSchemaOptions"
                        :key="item.value"
                        :label="item.label"
                        :value="item.value"
                      />
                    </el-select>
                    <div class="muted">
                      All enabled rules in the selected schemes are included automatically.
                    </div>
                  </div>
                  <div class="query-item">
                    <div class="query-label">Execution Mode</div>
                    <el-switch
                      v-model="auditExecuteNow"
                      active-text="Run Now"
                      inactive-text="Create Only"
                    />
                  </div>
                  <div class="query-actions">
                    <el-button
                      type="primary"
                      :icon="DataAnalysis"
                      :loading="auditBuildLoading"
                      @click="handleBuildAuditTask"
                    >
                      Build Audit Task
                    </el-button>
                  </div>
                </div>
              </div>
            </div>

            <div v-if="selectedAuditBatch" class="audit-build-summary">
              <div class="summary-item">
                <span class="muted">Current Batch</span>
                <strong>{{ selectedAuditBatch.file_name }}</strong>
              </div>
              <div class="summary-item">
                <span class="muted">Imported Records</span>
                <strong>{{ selectedAuditBatch.success_count || selectedAuditBatch.record_count }}</strong>
              </div>
              <div class="summary-item">
                <span class="muted">Status</span>
                <el-tag :type="getBatchStatusType(selectedAuditBatch.status)" size="small">
                  {{
                    getBatchStatusLabel(
                      selectedAuditBatch.status,
                      selectedAuditBatch.status_label,
                    )
                  }}
                </el-tag>
              </div>
            </div>

            <el-alert
              v-if="auditBuildResult"
              type="success"
              show-icon
              :closable="false"
              class="mt-3"
            >
              <template #title>
                Task {{ auditBuildResult.task.name }} created with
                {{ auditBuildResult.hospitalization_count }} hospitalization IDs. Task ID:
                {{ auditBuildResult.task.id }}
              </template>
            </el-alert>
          </div>
        </el-tab-pane>

        <!-- ==================== Tab 4: 结果对齐 ==================== -->
        <el-tab-pane label="Result Alignment" name="alignment">
          <div class="tab-header">
            <span class="tab-desc">Align inspection findings with system audit results using hospitalization ID matching, normalized issue types, text similarity, and optional LLM review.</span>
          </div>
          <div class="alignment-panel">
            <div class="query-card">
              <div class="query-row">
                <div class="query-left">
                  <div class="query-item">
                    <div class="query-label">Import Batch</div>
                    <el-select
                      v-model="alignmentBatchId"
                      filterable
                      placeholder="Select a batch to align"
                      style="width: 320px"
                    >
                      <el-option
                        v-for="batch in successfulBatches"
                        :key="batch.id"
                        :label="`${batch.file_name} (${batch.success_count || batch.record_count} records)`"
                        :value="batch.id"
                      />
                    </el-select>
                  </div>
                  <div class="query-item">
                    <div class="query-label">Audit Task ID</div>
                    <el-input
                      v-model="alignmentTaskId"
                      clearable
                      placeholder="Leave blank to use the batch-linked task automatically"
                      style="width: 240px"
                    />
                  </div>
                  <div class="query-item">
                    <div class="query-label">LLM Matching</div>
	                    <el-switch
	                      v-model="alignmentUseLlm"
	                      active-text="On"
	                      inactive-text="Off"
	                    />
	                    <div class="field-hint">Keep off for large batches to avoid slow requests.</div>
	                  </div>
                  <div class="query-actions">
                    <el-button
                      type="primary"
                      :icon="DataAnalysis"
                      :loading="alignmentLoading"
                      @click="handleAlignResults(true)"
                    >
                      Start Alignment
                    </el-button>
                  </div>
                </div>
              </div>
            </div>

            <div v-if="selectedAlignmentBatch" class="audit-build-summary">
              <div class="summary-item">
                <span class="muted">Current Batch</span>
                <strong>{{ selectedAlignmentBatch.file_name }}</strong>
              </div>
              <div class="summary-item">
                <span class="muted">Imported Records</span>
                <strong>{{ selectedAlignmentBatch.success_count || selectedAlignmentBatch.record_count }}</strong>
              </div>
              <div class="summary-item">
                <span class="muted">Task ID</span>
                <strong>{{ alignmentResult?.task_id || alignmentTaskId || 'Auto-inferred' }}</strong>
              </div>
            </div>

            <div v-if="alignmentResult" class="alignment-summary">
              <div class="alignment-stat">
                <span>Total</span>
                <strong>{{ alignmentResult.summary.total }}</strong>
              </div>
              <div class="alignment-stat success">
                <span>Exact Match</span>
                <strong>{{ alignmentResult.summary.matched }}</strong>
              </div>
              <div class="alignment-stat warning">
                <span>Partial Match</span>
                <strong>{{ alignmentResult.summary.partial }}</strong>
              </div>
              <div class="alignment-stat danger">
                <span>Inspection Only</span>
                <strong>{{ alignmentResult.summary.unmatched }}</strong>
              </div>
              <div class="alignment-stat info">
                <span>System Only</span>
                <strong>{{ alignmentResult.summary.systemOnly }}</strong>
              </div>
              <div class="alignment-stat primary">
                <span>Alignment Rate</span>
                <strong>{{ alignmentResult.summary.alignmentRate }}%</strong>
              </div>
            </div>

            <div class="table-card mt-3">
              <el-table
                :data="alignmentItems"
                v-loading="alignmentLoading"
                class="task-table"
                style="width: 100%"
              >
                <el-table-column prop="hospitalizationNo" label="Hospitalization ID" width="150" align="center" />
                <el-table-column prop="patientName" label="Patient" width="90" align="center" />
                <el-table-column label="Inspection Issue" min-width="240">
                  <template #default="{ row }">
                    <div class="issue-main issue-text">{{ row.feijianIssue || '-' }}</div>
                    <div class="muted">{{ getRuleTypeLabel(row.feijianCategory) }}</div>
                  </template>
                </el-table-column>
                <el-table-column label="System Issue" min-width="360">
                  <template #default="{ row }">
                    <div v-if="systemViolationItemText(row)" class="system-violation-item">
                      <span>Violation Item:</span> {{ systemViolationItemText(row) }}
                    </div>
                    <div class="issue-main issue-text system-issue-text">{{ systemIssueText(row) }}</div>
                    <div class="muted">{{ getRuleTypeLabel(row.systemCategory) }}</div>
                  </template>
                </el-table-column>
                <el-table-column label="Match Status" width="120" align="center">
                  <template #default="{ row }">
                    <el-tag :type="getMatchStatusType(row.matchStatus)" size="small">
                      {{ getMatchStatusLabel(row.matchStatus, row.matchStatusLabel) }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column width="110" align="center">
                  <template #header>
                    <el-tooltip
                      content="The match score is a 0-100 score computed by the backend using hospitalization ID consistency, normalized issue type, text similarity, and optional LLM review."
                      placement="top"
                    >
                      <span>Match Score</span>
                    </el-tooltip>
                  </template>
                  <template #default="{ row }">
                    {{ Math.round((row.matchScore || 0) * 100) }}%
                  </template>
                </el-table-column>
                <el-table-column label="Evidence" min-width="180" show-overflow-tooltip>
                  <template #default="{ row }">
                    <div
                      v-if="getVisibleMatchReasons(row.matchReasons).length"
                      class="evidence-list"
                    >
                      <div
                        v-for="reason in getVisibleMatchReasons(row.matchReasons)"
                        :key="reason"
                        class="evidence-line"
                      >
                        {{ reason }}
                      </div>
                    </div>
                    <span v-else>-</span>
                  </template>
                </el-table-column>
                <el-table-column label="Actions" width="140" fixed="right" align="center">
                  <template #default="{ row }">
                    <el-button
                      type="primary"
                      link
                      :icon="Search"
                      @click="showAlignmentDetail(row)"
                    >
                      View
                    </el-button>
                  </template>
                </el-table-column>
                <template #empty>
                  <el-empty description="Select a batch and run alignment." />
                </template>
              </el-table>
              <div class="pager">
                <el-pagination
                  v-model:current-page="alignmentPage"
                  v-model:page-size="alignmentPageSize"
                  :total="alignmentTotal"
                  :page-sizes="[10, 20, 50, 100]"
                  layout="total, sizes, prev, pager, next"
                  background
                  small
                  @size-change="() => handleAlignResults(true)"
                  @current-change="() => handleAlignResults()"
                />
              </div>
            </div>
          </div>
        </el-tab-pane>

        <el-dialog
          v-model="alignmentDetailVisible"
          title="Alignment Details"
          width="760px"
          destroy-on-close
        >
          <div v-if="selectedAlignmentDetail" class="alignment-detail">
            <div class="detail-header">
              <div>
                <div class="detail-title">{{ selectedAlignmentDetail.hospitalizationNo }}</div>
                <div class="muted">
                  {{ selectedAlignmentDetail.patientName || 'Unknown Patient' }}
                  <span v-if="selectedAlignmentDetail.hospitalName">
                    · {{ selectedAlignmentDetail.hospitalName }}
                  </span>
                </div>
              </div>
              <el-tag :type="getMatchStatusType(selectedAlignmentDetail.matchStatus)">
                {{
                  getMatchStatusLabel(
                    selectedAlignmentDetail.matchStatus,
                    selectedAlignmentDetail.matchStatusLabel,
                  )
                }}
              </el-tag>
            </div>

            <div class="detail-grid">
              <div class="detail-block">
                <div class="detail-label">Inspection Issue</div>
                <div class="detail-text">{{ selectedAlignmentDetail.feijianIssue || '-' }}</div>
                <div class="detail-meta">
                  Category: {{ getRuleTypeLabel(selectedAlignmentDetail.feijianCategory) }}
                </div>
              </div>
              <div class="detail-block">
                <div class="detail-label">System Issue</div>
                <div
                  v-if="systemViolationItemText(selectedAlignmentDetail)"
                  class="system-violation-item"
                >
                  <span>Violation Item:</span>
                  {{ systemViolationItemText(selectedAlignmentDetail) }}
                </div>
                <div class="detail-text">{{ systemIssueText(selectedAlignmentDetail) }}</div>
                <div class="detail-meta">
                  Category: {{ getRuleTypeLabel(selectedAlignmentDetail.systemCategory) }}
                </div>
              </div>
            </div>

            <div class="detail-block">
              <div class="detail-label">Match Score</div>
              <div class="detail-score">
                {{ Math.round((selectedAlignmentDetail.matchScore || 0) * 100) }}%
              </div>
              <div class="detail-meta">
                Computed from hospitalization ID consistency, normalized issue type, text similarity, and optional LLM review.
              </div>
            </div>

            <div class="detail-block">
              <div class="detail-label">Matching Evidence</div>
              <el-tag
                v-for="reason in getVisibleMatchReasons(selectedAlignmentDetail.matchReasons)"
                :key="reason"
                class="mr-1 mb-1"
                effect="plain"
                size="small"
              >
                {{ reason }}
              </el-tag>
              <span
                v-if="getVisibleMatchReasons(selectedAlignmentDetail.matchReasons).length === 0"
                class="muted"
              >
                No evidence available.
              </span>
            </div>
          </div>

          <template #footer>
            <el-button @click="alignmentDetailVisible = false">Close</el-button>
            <el-button
              type="primary"
              :disabled="!selectedAlignmentDetail?.systemResultId"
              @click="openSystemResultDetail()"
            >
              Open Violation Detail
            </el-button>
          </template>
        </el-dialog>

        <!-- ==================== Tab 5: 差异分析 ==================== -->
        <!-- <el-tab-pane label="差异分析" name="diff">
          <div class="tab-header">
            <span class="tab-desc">自动识别飞检与系统审查之间的差异问题（需后端实现差异分析接口）</span>
          </div>
          <el-empty description="差异分析功能待后端实现" />
        </el-tab-pane> -->

        <!-- ==================== Tab 6: 结果管理 ==================== -->
        <!-- <el-tab-pane label="结果管理" name="manage">
          <div class="tab-header">
            <span class="tab-desc">对飞检问题进行统一归档与追踪（需后端实现管理接口）</span>
          </div>
          <el-empty description="结果管理功能待后端实现" />
        </el-tab-pane> -->
      </el-tabs>
    </div>
  </div>
</template>

<style scoped>
.page-wrap {
  background: #f5f7fb;
  padding: 18px;
  min-height: calc(100vh - 36px);
  box-sizing: border-box;
  max-width: 1400px;
  margin-inline: auto;
}
/* PANEL surface: white ground, hairline border, no shadow. */
.content-card {
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 18px 18px 16px;
  box-shadow: none;
}

/* 标题 */
.page-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  min-height: 92px;
  padding: 4px 0 18px;
  border-bottom: 1px solid #e2e8f0;
  margin-bottom: 20px;
}
.title-block {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
}
.title-block__icon {
  display: grid;
  flex: none;
  width: 48px;
  height: 48px;
  place-items: center;
  color: #0e7490;
  background: #ecfeff;
  border: 1px solid #c8eaf0;
  border-radius: 14px;
}
.title-block__copy { min-width: 0; }
.title-block__main {
  margin: 2px 0 3px;
  color: #0f172a;
  font-size: 30px;
  font-weight: 650;
  line-height: 1.27;
}
.title-block__sub {
  color: #64748b;
  font-size: 14px;
  line-height: 22px;
}

/* 统计卡片 */
.stats-row {
  display: flex;
  gap: 12px;
  margin-bottom: 14px;
  flex-wrap: wrap;
}
.stat-card {
  flex: 1;
  min-width: 100px;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 14px 16px;
  text-align: center;
  box-shadow: none;
}
.stat-value {
  font-size: 26px;
  font-weight: 600;
  line-height: 1.05;
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
}
.stat-value--navy { color: #1e40af; }
.stat-value--clinical { color: #0e7490; }
.stat-value--review { color: #b45309; }
.stat-value--violation { color: #b91c1c; }
.stat-label {
  margin-top: 4px;
  font-size: 12px;
  color: #64748b;
}

/* Tabs */
.main-tabs {
  box-shadow: none;
}
.main-tabs :deep(.el-tabs__content) {
  padding: 18px 16px 0;
}

/* Tab header */
.tab-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  margin-bottom: 12px;
  padding-bottom: 10px;
  border-bottom: 1px solid #f0f0f0;
}
.tab-copy {
  min-width: 0;
  max-width: 760px;
}
.tab-title {
  font-size: 16px;
  font-weight: 600;
  line-height: 1.35;
  color: #1f2d3d;
}
.tab-desc {
  margin-top: 5px;
  font-size: 13px;
  line-height: 1.7;
  color: #8a94a6;
  white-space: normal;
  word-break: break-word;
}
.tab-actions {
  flex-shrink: 0;
  display: flex;
  gap: 8px;
}

/* 查询区 */
.query-card {
  background: #fff;
  border: 1px solid #eef2f7;
  border-radius: 8px;
  padding: 14px 14px 12px;
  margin-bottom: 12px;
}
.query-row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
}
.query-left {
  display: flex;
  align-items: flex-end;
  flex-wrap: wrap;
  gap: 12px 16px;
}
.query-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.query-label {
  font-size: 12px;
  color: #667085;
}
.field-hint {
  max-width: 220px;
  font-size: 12px;
  color: #98a2b3;
  line-height: 1.4;
}
.query-actions {
  display: flex;
  gap: 10px;
  padding-bottom: 2px;
}

/* 列表标题 */
.list-title {
  font-size: 14px;
  font-weight: 600;
  color: #344054;
  margin: 0 0 10px;
}

/* 表格 */
.table-card {
  border: 1px solid #eef2f7;
  border-radius: 8px;
  overflow: hidden;
  background: #fff;
}
.task-table :deep(.el-table__header th) {
  background: #f7f9fc !important;
  color: #475467;
  font-weight: 600;
  height: 46px;
}
.task-table :deep(.el-table__row td) {
  height: 50px;
}

/* 分页 */
.pager {
  display: flex;
  justify-content: flex-end;
  padding: 10px 16px;
}

/* 分析面板 */
.analysis-panel {
  background: #f7f9fc;
  border: 1px solid #eef2f7;
  border-radius: 8px;
  padding: 16px;
  margin-bottom: 12px;
}
.analysis-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}
.analysis-left, .analysis-right {
  min-width: 0;
}

/* 映射表 */
.mapping-table-wrap {
  overflow-x: auto;
}
.mapping-table {
  width: 100%;
  min-width: 640px;
  border-collapse: collapse;
  font-size: 13px;
}
.mapping-table th {
  background: #f7f9fc;
  padding: 8px 10px;
  text-align: left;
  font-weight: 600;
  color: #475467;
  border-bottom: 2px solid #eef2f7;
}
.mapping-table td {
  padding: 8px 10px;
  border-bottom: 1px solid #f0f0f0;
  vertical-align: middle;
}
.mapping-table .unmapped-row {
  background: #fef0f0;
}
.field-label-cell {
  font-weight: 500;
  color: #303133;
}
.required-mark {
  color: #f56c6c;
  margin-right: 2px;
}

/* 样本表 */
.sample-table-wrap {
  overflow-x: auto;
  border: 1px solid #eef2f7;
  border-radius: 6px;
}
.sample-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}
.sample-table th {
  background: #f7f9fc;
  padding: 6px 8px;
  text-align: left;
  font-weight: 600;
  white-space: nowrap;
  border-bottom: 1px solid #eef2f7;
}
.sample-table td {
  padding: 6px 8px;
  border-bottom: 1px solid #f5f5f5;
  max-width: 160px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.audit-build-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.audit-build-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  padding: 12px 14px;
  background: #f7f9fc;
  border: 1px solid #eef2f7;
  border-radius: 8px;
}

.summary-item {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 180px;
}

.alignment-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.alignment-summary {
  display: grid;
  grid-template-columns: repeat(6, minmax(120px, 1fr));
  gap: 10px;
}

.alignment-stat {
  padding: 12px;
  background: #f7f9fc;
  border: 1px solid #eef2f7;
  border-radius: 8px;
  text-align: center;
}

.alignment-stat span {
  display: block;
  font-size: 12px;
  color: #667085;
}

.alignment-stat strong {
  display: block;
  margin-top: 4px;
  font-size: 20px;
  color: #344054;
}

.alignment-stat.success strong { color: #67c23a; }
.alignment-stat.warning strong { color: #e6a23c; }
.alignment-stat.danger strong { color: #f56c6c; }
.alignment-stat.info strong { color: #909399; }
.alignment-stat.primary strong { color: #1677ff; }

.issue-main {
  color: #303133;
  font-weight: 500;
}

.issue-text {
  line-height: 1.55;
  white-space: normal;
  word-break: break-word;
}

.system-issue-text {
  max-height: 72px;
  overflow: auto;
}

.system-violation-item {
  margin-bottom: 6px;
  color: #1f3a5f;
  font-size: 13px;
  font-weight: 600;
}

.system-violation-item span {
  color: #718096;
  font-weight: 500;
}

.evidence-list {
  white-space: normal;
}

.evidence-line {
  line-height: 1.45;
}

.evidence-line + .evidence-line {
  margin-top: 4px;
}

.alignment-detail {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.detail-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 12px;
  border-bottom: 1px solid #eef2f7;
}

.detail-title {
  font-size: 18px;
  font-weight: 600;
  color: #1f2a37;
}

.detail-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.detail-block {
  padding: 12px;
  background: #f8fafc;
  border: 1px solid #eef2f7;
  border-radius: 8px;
}

.detail-label {
  margin-bottom: 8px;
  font-size: 13px;
  font-weight: 600;
  color: #475467;
}

.detail-text {
  line-height: 1.7;
  color: #303133;
  white-space: pre-wrap;
  word-break: break-word;
}

.detail-meta {
  margin-top: 8px;
  font-size: 12px;
  color: #667085;
}

.detail-score {
  font-size: 24px;
  font-weight: 700;
  color: #1677ff;
}

/* 辅助 */
.op-sep {
  color: #dcdfe6;
  margin: 0 2px;
}
.muted {
  color: #8a94a6;
  font-size: 12px;
}
.mr-1 { margin-right: 4px; }
.mb-1 { margin-bottom: 4px; }
.mt-3 { margin-top: 12px; }
.mb-3 { margin-bottom: 12px; }
.flex { display: flex; }
.justify-end { justify-content: flex-end; }
.gap-3 { gap: 12px; }

@media (max-width: 900px) {
  .tab-header {
    flex-direction: column;
    align-items: stretch;
  }

  .tab-actions {
    justify-content: flex-start;
  }

  .analysis-grid {
    grid-template-columns: 1fr;
  }

  .alignment-summary {
    grid-template-columns: repeat(2, minmax(120px, 1fr));
  }

  .detail-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 1024px) {
  .stats-row { flex-wrap: wrap; }
  .stat-card { min-width: calc(50% - 6px); }
}
@media (max-width: 768px) {
  .stat-card { min-width: calc(50% - 6px); padding: 12px; }
  .stat-value { font-size: 20px; }
  .query-row { flex-wrap: wrap; }
  .query-left { flex-wrap: wrap; }
  .query-item { flex: 1 1 100%; }
  .query-item .el-input,
  .query-item .el-select { width: 100% !important; }
}
</style>
