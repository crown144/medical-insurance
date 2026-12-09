<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, shallowRef, watch } from 'vue';
import { useRoute } from 'vue-router';

import { ArrowLeft, ClipboardCheck, FileText as Document, TriangleAlert as Warning } from '@vben/icons';
import axios from 'axios';
import { ElButton, ElEmpty, ElIcon, ElMessage } from 'element-plus';

import {
  getRuleDescriptionEnglish,
  getRuleNameEnglish,
  getRuleTypeLabel,
  getViolationReasonEnglish,
} from '../../config/rule-type';
import { createRuleExecutionFeedback } from '#/api/result';

const props = withDefaults(defineProps<{
  embedded?: boolean;
  initialHospitalizationId?: string;
  initialResultId?: number | string;
  initialTaskId?: number | string;
  conditionRecordView?: boolean;
}>(), {
  embedded: false,
  conditionRecordView: false,
  initialHospitalizationId: '',
  initialResultId: '',
  initialTaskId: '',
});
const emit = defineEmits<{ close: [] }>();

const API_BASE_URL = '/api';
const PATIENT_CASE_API = '/api/cases/patient-case/';

interface Highlight {
  field_path: string;
  highlighted_text: string;
}
interface EvidenceEntry {
  source_path: string;
  text: string;
  comparisons?: [string, string | number][];
}
interface AtomicEvidence {
  normalized_constraint?: string;
  status?: string;
  reason?: string;
  searched_paths?: string[];
  checked_records?: EvidenceEntry[];
  evidence?: EvidenceEntry[];
  metrics?: Record<string, any>;
}
interface AuditEvidence {
  applicability?: AtomicEvidence;
  atomic_results?: Record<string, AtomicEvidence>;
  failed_atomic_ids?: string[];
  insufficient_atomic_ids?: string[];
  insufficient_evidence?: boolean;
  selected_branch?: null | string;
  evaluation_trace?: { atomic_id: string; branch: string; status: string }[];
}
interface ViolationItem {
  id: number;
  hospitalization_id: string;
  reason: string;
  review_status?: string;
  rule: {
    description: string;
    descriptionEnglish?: string;
    drug_name?: string;
    drugName?: string;
    type?: string;
  };
  highlights: Highlight[];
  current_rule_conditions?: Record<string, string>;
  current_rule_logic_tree?: Record<string, any> | string | null;
  audit_evidence?: AuditEvidence | null;
}

const route = useRoute();

// --- 状态 ---
const isLoading = ref(true);
const error = ref('');
const taskId = ref<string>('');
const hospitalizationId = ref<string>('');
const allViolationsInCase = ref<ViolationItem[]>([]);
const selectedViolation = ref<null | ViolationItem>(null);
const feedbackVisible = ref(false);
const feedbackSubmitting = ref(false);
const feedbackVerdict = ref<null | 'correct' | 'wrong'>(null);
const feedbackForm = ref({
  note: '',
});

// 🟢 性能优化：存纯文本行，而非大对象
const jsonLines = shallowRef<string[]>([]);
const medicalRecordRaw = shallowRef<any>(null);
const recordVisible = ref(false);
const evidenceTarget = ref<{ line: number; text: string } | null>(null);
const evidenceTargets = ref<{ line: number; text: string }[]>([]);
const selectedConditionId = ref('');
const conditionLocationMessage = ref('Select a condition to view its evidence in the medical record.');
const conditionLocationAttention = ref(false);
const recordLineByPath = new Map<string, number>();

const formatRecord = (value: unknown) => {
  const lines: string[] = [];
  recordLineByPath.clear();
  const visit = (item: any, path: string, depth: number, prefix = '', suffix = '') => {
    const indent = '  '.repeat(depth);
    recordLineByPath.set(path, lines.length);
    if (Array.isArray(item) && item.length) {
      lines.push(`${indent}${prefix}[`);
      item.forEach((child, index) => visit(child, `${path}[${index}]`, depth + 1, '', index < item.length - 1 ? ',' : ''));
      lines.push(`${indent}]${suffix}`);
    } else if (item && typeof item === 'object' && Object.keys(item).length) {
      lines.push(`${indent}${prefix}{`);
      const entries = Object.entries(item);
      entries.forEach(([key, child], index) => visit(child, `${path}.${key}`, depth + 1, `${JSON.stringify(key)}: `, index < entries.length - 1 ? ',' : ''));
      lines.push(`${indent}}${suffix}`);
    } else {
      lines.push(`${indent}${prefix}${JSON.stringify(item)}${suffix}`);
    }
  };
  visit(value, '$', 0);
  return lines;
};

const evidenceLocation = (entry: EvidenceEntry) => {
  const path = entry.source_path.startsWith('$') ? entry.source_path : `$.${entry.source_path}`;
  const line = recordLineByPath.get(path);
  if (line === undefined || !entry.text) return null;
  const escapedText = JSON.stringify(entry.text).slice(1, -1);
  return jsonLines.value[line]?.includes(escapedText) ? line : null;
};

const viewRecordLine = async (line: number, text: string, targets?: { line: number; text: string }[]) => {
  recordVisible.value = true;
  evidenceTarget.value = { line, text };
  evidenceTargets.value = targets || [{ line, text }];
  await nextTick();
  // Wait for the newly visible record and its line wrapping to be laid out.
  await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
  const target = scrollerRef.value?.querySelector<HTMLElement>(`[data-record-line="${line}"]`);
  target?.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'smooth' });
};

const viewEvidenceInRecord = (entry: EvidenceEntry) => {
  const line = evidenceLocation(entry);
  if (line !== null) void viewRecordLine(line, entry.text);
};

const diagnosisRoot = (path: string) => {
  const root = path.replace(/^\$\./, '').split(/[.[]/)[0];
  return root === '诊断' || root === '诊断信息' ? root : null;
};

const isUnmatchedDiagnosis = (condition: AtomicEvidence) =>
  condition.status === 'unsatisfied' && Boolean(condition.checked_records?.length) &&
  condition.checked_records!.every((entry) => Boolean(diagnosisRoot(entry.source_path)));

const diagnosisLocation = (condition: AtomicEvidence) => {
  const root = condition.checked_records?.map((entry) => diagnosisRoot(entry.source_path))
    .find((item) => item && recordLineByPath.has(`$.${item}`));
  return root ? { line: recordLineByPath.get(`$.${root}`)!, text: root } : null;
};

const viewDiagnosisRecords = (condition: AtomicEvidence) => {
  const location = diagnosisLocation(condition);
  if (location) void viewRecordLine(location.line, location.text);
};

// --- 虚拟滚动配置 ---
const scrollerRef = ref<HTMLDivElement | null>(null);
const scrollTop = ref(0);
const viewportHeight = ref(600); // 容器高度，改为响应式
const defaultItemHeight = 24; // 默认单行高度
const buffer = 15; // 缓冲区
const containerWidth = ref(1000); // 容器宽度，默认给个安全值

// --- ResizeObserver 逻辑 ---
let resizeObserver: ResizeObserver | null = null;

watch(scrollerRef, (element) => {
  resizeObserver?.disconnect();
  if (element) {
    resizeObserver = new ResizeObserver((entries) => {
      for (const entry of entries) {
        if (entry.contentRect) {
          // 减去 padding (24 * 2 = 48)
          containerWidth.value = Math.max(entry.contentRect.width - 48, 100);
          // 实时更新视口高度，解决底部留白问题
          viewportHeight.value = entry.contentRect.height;
        }
      }
    });
    resizeObserver.observe(element);
  }
}, { flush: 'post' });

onUnmounted(() => {
  if (resizeObserver) {
    resizeObserver.disconnect();
    resizeObserver = null;
  }
});

// --- 1. 加载数据 ---
const loadPageData = async () => {
  taskId.value = String(props.initialTaskId || route.query.taskId || '');
  hospitalizationId.value = String(props.initialHospitalizationId || route.query.hospitalizationId || '');

  if (!taskId.value || !hospitalizationId.value) {
    error.value = 'Missing required parameters.';
    isLoading.value = false;
    return;
  }

  isLoading.value = true;
  try {
    // 1.1 并发获取违规列表
    const fetchViolations = async () => {
      let all: ViolationItem[] = [];
      let next = `${API_BASE_URL}/results/`;
      let page = 1;
      while (next) {
        const params =
          page === 1
            ? {
                task_id: taskId.value,
                hospitalization_id: hospitalizationId.value,
              }
            : {};
        const res = await axios.get(next, page === 1 ? { params } : {});
        if (res.data?.results) {
          all = all.concat(res.data.results);
          next = res.data.next;
        } else break;
        page++;
      }
      return all;
    };

    // 1.2 获取病历全文
    const fetchRecord = () =>
      axios.get(PATIENT_CASE_API, {
        params: {
          hospitalization_id: hospitalizationId.value,
          task_id: taskId.value,
        },
      });

    const [resViolations, resRecord] = await Promise.allSettled([
      fetchViolations(),
      fetchRecord(),
    ]);

    allViolationsInCase.value =
      resViolations.status === 'fulfilled' ? resViolations.value : [];

    if (resRecord.status === 'fulfilled' && resRecord.value.data) {
      const raw = resRecord.value.data;
      medicalRecordRaw.value = Object.freeze(raw);
      // 格式化 JSON，2空格缩进
      jsonLines.value = formatRecord(raw);
    } else {
      jsonLines.value = [
        `// No medical record data is available or loading failed.`,
        `// Please check the backend service.`,
      ];
    }
  } catch (error_: any) {
    error.value = error_.message;
  } finally {
    isLoading.value = false;
  }
};

// --- 2. 核心：虚拟滚动与智能高亮 ---

const escapeHtml = (unsafe: string) => {
  return unsafe
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;');
};

// 简单的行高估算（为了支持长文本折行）
// 动态计算每行能容纳的字符数
const getLineHeight = (line: string) => {
  const base = defaultItemHeight;
  // 假设字体大小 14px，按最宽字符（中文）估算以确保安全
  // 如果全是英文，虽然会高估行数导致留白，但绝不会重叠
  const charsPerLine = Math.floor(containerWidth.value / 14);

  if (line.length > charsPerLine) {
    return base * Math.ceil(line.length / charsPerLine);
  }
  return base;
};

// 计算累加高度（用于撑开滚动条）
const linePositions = computed(() => {
  const positions: number[] = [0];
  let current = 0;
  for (let i = 0; i < jsonLines.value.length; i++) {
    const h = getLineHeight(jsonLines.value[i] || '');
    current += h;
    positions.push(current);
  }
  return positions;
});

const totalHeight = computed(
  () => linePositions.value[linePositions.value.length - 1],
);

const visibleData = computed(() => {
  const scroll = scrollTop.value;
  // 二分查找当前可视的起始行（因为行高不固定）
  let startIdx = 0;
  let high = linePositions.value.length - 1;
  let low = 0;
  while (low <= high) {
    const mid = Math.floor((low + high) / 2);
    if ((linePositions.value[mid] ?? 0) < scroll) {
      startIdx = mid;
      low = mid + 1;
    } else {
      high = mid - 1;
    }
  }

  const start = Math.min(0, startIdx);
  // 向下预加载
  // 🟢 修复空白关键点：
  // 之前根据 getLineHeight（高估值）累加来判断是否填满视口，导致实际渲染行数不足。
  // 现在改用 defaultItemHeight（最小行高）来计算需要的行数，确保宁多勿少，填满视口。
  const itemsNeeded =
    Math.ceil(viewportHeight.value / defaultItemHeight) + buffer * 2;
  const end = Math.min(start + Math.max(itemsNeeded, jsonLines.value.length), jsonLines.value.length);

  const lines = jsonLines.value.slice(start, end);

  return {
    startOffset: linePositions.value[start],
    items: lines.map((line, index) => {
      const realIndex = start + index;
      // 1. 先转义 HTML，防止 XSS，同时为了匹配 &quot;
      let html = escapeHtml(line);

      const highlightSet = new Set(evidenceTargets.value.filter((target) => target.line === realIndex && target.text).map((target) => JSON.stringify(target.text).slice(1, -1)));
      if (highlightSet.size > 0) {
        highlightSet.forEach((val) => {
          // 🟢 智能匹配修正：
          // 1. 转义 keyword，使其能匹配到 &quot; 等转义后的字符
          const safeVal = escapeHtml(val);

          // 2. 构造正则：如果是纯数字，要求两边不能是数字（防止匹配到 "123" 里的 "1"）
          let regex: RegExp;
          if (/^\d+(\.\d+)?$/.test(val)) {
            // 数字边界匹配：前面不能是数字，后面也不能是数字
            regex = new RegExp(String.raw`(?<!\d)(${safeVal})(?!\d)`, 'g');
          } else {
            // 普通文本，直接全局匹配
            // 这里的 split/join 替换比正则快且安全
            // 但为了不破坏已有的 <mark> 标签，我们得小心。
            // 简单起见，我们假设高亮词不重叠。
            regex = new RegExp(
              safeVal.replaceAll(/[.*+?^${}()|[\]\\]/g, String.raw`\$&`),
              'g',
            );
          }

          // 🟢 修复 bug：使用回调函数避免 $1 被错误解析
          html = html.replace(regex, (match) => `<mark class="hl">${match}</mark>`);
        });
      }

      return {
        index: realIndex,
        content: html,
      };
    }),
  };
});

const onScroll = (e: Event) => {
  scrollTop.value = (e.target as HTMLElement).scrollTop;
};

// --- 交互 ---
const selectViolation = (v: ViolationItem) => {
  selectedViolation.value = v;
  recordVisible.value = false;
  evidenceTarget.value = null;
  evidenceTargets.value = [];
};

watch(
  () => [props.initialTaskId, props.initialHospitalizationId, route.query.taskId, route.query.hospitalizationId],
  ([propTaskId, propHospitalizationId, routeTaskId, routeHospitalizationId]) => {
    const t = propTaskId || routeTaskId;
    const h = propHospitalizationId || routeHospitalizationId;
    if (t && h) {
      selectedViolation.value = null;
      allViolationsInCase.value = [];
      jsonLines.value = [];
      loadPageData();
    }
  },
  { immediate: true },
);

watch(allViolationsInCase, (newVal) => {
  if (newVal.length > 0 && !selectedViolation.value) {
    const requestedId = String(props.initialResultId || '');
    selectViolation(newVal.find((item) => String(item.id) === requestedId) || newVal[0]!);
  }
});

watch(() => props.initialResultId, (requestedId) => {
  const match = allViolationsInCase.value.find((item) => String(item.id) === String(requestedId));
  if (match) selectViolation(match);
});

const goBack = () => props.embedded ? emit('close') : window.history.back();

const showReviewerFeedback = computed(() => true);

const openFeedback = () => {
  feedbackVerdict.value = null;
  feedbackForm.value = { note: '' };
  feedbackVisible.value = true;
};

const submitFeedback = async () => {
  const selected = selectedViolation.value;
  if (!selected) return;
  if (!feedbackVerdict.value) {
    ElMessage.warning('Please confirm whether the assessment is correct or wrong.');
    return;
  }
  if (feedbackVerdict.value === 'wrong' && !feedbackForm.value.note.trim()) {
    ElMessage.warning('Please describe why the assessment is wrong.');
    return;
  }
  feedbackSubmitting.value = true;
  try {
    await createRuleExecutionFeedback({
      result: selected.id,
      reviewer_decision: feedbackVerdict.value === 'wrong'
        ? 'compliant'
        : decisionStatus(selected) === 'Needs review'
          ? 'needs_review'
          : decisionStatus(selected) === 'Compliant'
            ? 'compliant'
            : 'violation',
      feedback_type: feedbackVerdict.value === 'correct' ? 'assessment_confirmed' : 'assessment_incorrect',
      note: feedbackForm.value.note.trim(),
    });
    feedbackVisible.value = false;
    ElMessage.success('Feedback submitted to the Rule Engineering team.');
  } catch (error: any) {
    ElMessage.error(error?.response?.data?.detail || 'Unable to submit feedback.');
  } finally {
    feedbackSubmitting.value = false;
  }
};

const formatRuleType = (t?: string) => getRuleTypeLabel(t) || t || 'Rule';
const isRestrictedMedication = (v?: ViolationItem | null) =>
  Boolean(v && (v.rule?.type === '超限定用药' || formatRuleType(v.rule?.type) === 'Restricted Medication Use'));

const getViolationName = (v: ViolationItem) => {
  // 1. 尝试从 violation_item (这里假设后端API如果包含了它，需要添加到 ViolationItem 接口定义) 获取
  // 注意：我们需要先在 ViolationItem 接口中添加 violation_item 字段
  const rawItem = (v as any).violation_item;

  let parsedName = '';
  if (rawItem) {
    try {
       // 如果是 JSON 字符串
       if (rawItem.trim().startsWith('{')) {
          const validJson = rawItem.replaceAll("'", '"').replaceAll('None', 'null');
          const obj = JSON.parse(validJson);
          parsedName = obj.name || obj.drug_name || obj.item_name || obj.xmname || obj.xmmc || obj['收费项目名称'] || obj['收费项目代码'];
       } else {
          parsedName = rawItem;
       }
    } catch {}
  }

  const rawName = parsedName || v.rule?.drug_name || v.rule?.drugName || 'Unknown Item';
  const translated = getRuleNameEnglish(rawName);
  return translated || (/[\u3400-\u9fff]/.test(rawName) ? 'Item name unavailable in English' : rawName);
};

const getViolationReason = (v: ViolationItem) => {
  return getViolationReasonEnglish(v.reason) || v.reason || '-';
};

const getRuleDescription = (v: ViolationItem) => {
  const english = v.rule?.descriptionEnglish || getRuleDescriptionEnglish(v.rule?.description);
  if (english) return english;
  const original = v.rule?.description || '';
  return /[\u3400-\u9fff]/.test(original) ? 'English translation unavailable' : original || '-';
};

const checkedEvidence = computed(() => {
  const evidence = selectedViolation.value?.audit_evidence;
  const branch = evidence?.selected_branch;
  const branchIds = branch ? (evidence?.evaluation_trace || [])
    .filter((entry) => entry.branch === branch || branch.startsWith(`${entry.branch}.`))
    .map((entry) => entry.atomic_id) : [];
  const ids = [...new Set([...branchIds, ...(evidence?.failed_atomic_ids || []), ...(evidence?.insufficient_atomic_ids || [])])];
  return ids.flatMap((id) => {
    const item = evidence?.atomic_results?.[id];
    return item ? [{ id, ...item }] : [];
  });
});

const decisionStatus = (v: ViolationItem) => {
  if (v.review_status === 'needs_review' || v.audit_evidence?.insufficient_evidence) return 'Needs review';
  if (v.review_status === 'compliant') return 'Compliant';
  if (v.review_status === 'not_applicable') return 'Not applicable';
  return 'Violation'; // This endpoint returns persisted violation results.
};
const relevantIds = computed(() => new Set([
  ...(selectedViolation.value?.audit_evidence?.failed_atomic_ids || []),
  ...(selectedViolation.value?.audit_evidence?.insufficient_atomic_ids || []),
]));
const decisionConditions = computed(() => checkedEvidence.value.filter((item) => relevantIds.value.has(item.id)));
const supportingConditions = computed(() => checkedEvidence.value.filter((item) => !relevantIds.value.has(item.id)));
const unmatchedDiagnosisCondition = computed(() =>
  decisionConditions.value.find((condition) => isUnmatchedDiagnosis(condition)),
);
const englishText = (text?: string) => !text ? '' : /[\u3400-\u9fff]/.test(text) ? 'English description unavailable' : text;
const eligibilitySummary = (v: ViolationItem) => {
  const evidence = v.audit_evidence;
  const id = evidence?.failed_atomic_ids?.[0] || evidence?.insufficient_atomic_ids?.[0];
  const item = id ? evidence?.atomic_results?.[id] : undefined;
  const requirement = englishText(item?.normalized_constraint);
  if (item?.status === 'insufficient_evidence') {
    return requirement ? `Evidence is insufficient to establish: ${requirement}` : 'Insufficient evidence; manual review needed.';
  }
  if (
    id === 'A6'
    && item?.status === 'unsatisfied'
    && getRuleNameEnglish(v.rule?.drug_name || v.rule?.drugName || '') === 'Entecavir Oral Solution'
  ) {
    return 'Prior nucleoside analogue treatment was documented; the patient does not meet the treatment-naive requirement.';
  }
  if (requirement) {
    const diagnosis = requirement.replace(/^The patient has (?:a )?diagnosis of /i, '').replace(/\.$/, '');
    return /diagnosis of /i.test(requirement) ? `${diagnosis} diagnosis not established.` : `Requirement not established: ${requirement}`;
  }
  return 'A required eligibility condition was not established.';
};
const shortReason = (v: ViolationItem) => {
  if (isRestrictedMedication(v)) return eligibilitySummary(v);
  const metric = metricForViolation(v);
  if (metric?.kind === 'frequency_limit' && metric.actual_quantity != null && metric.window_days != null && metric.allowed_quantity != null) {
    return `${metric.actual_quantity} charges within ${metric.window_days} days (limit: ${metric.allowed_quantity})`;
  }
  if (metric?.kind === 'surcharge_limit' && metric.actual_surcharge != null && metric.allowed_maximum != null) {
    return `Surcharge: ¥${metric.actual_surcharge} (limit: ¥${metric.allowed_maximum})`;
  }
  if (metric?.kind === 'same_day_relation' && metric.overlapping_dates?.length) {
    return `Related charges on ${metric.overlapping_dates.join(', ')}`;
  }
  const evidence = v.audit_evidence;
  if (decisionStatus(v) === 'Needs review') return 'Insufficient evidence; manual review needed.';
  const id = evidence?.failed_atomic_ids?.[0];
  const item = id ? evidence?.atomic_results?.[id] : undefined;
  if (item && isUnmatchedDiagnosis(item)) return 'A required diagnosis was not found.';
  if (item?.normalized_constraint) return `${englishText(item.normalized_constraint)} — not satisfied.`;
  const reason = getViolationReason(v);
  return englishText(reason.replace(/\bA\d+:\s*/g, '')) || 'See finding details.';
};
const statusText = (condition: AtomicEvidence) => condition.status === 'satisfied' ? 'Satisfied' :
  condition.status === 'unsatisfied' ? 'Not Satisfied' : condition.status === 'insufficient_evidence' ? 'Insufficient Evidence' : 'Checked';
const conditionStatusTone = (condition: AtomicEvidence) => condition.status === 'unsatisfied' ? 'danger' : 'neutral';
const atomStatusLabel = (status: string) => status === 'Not satisfied' ? 'Not Satisfied' : status;
const chineseAtomDescription = (description?: string) => {
  if (!description) return '';
  if (/[\u3400-\u9fff]/.test(description)) return description;
  const text = description.toLowerCase();
  if (text.includes('duodenal ulcer')) return '患者有十二指肠溃疡诊断。';
  if (text.includes('reflux esophagitis') || text.includes('reflux oesophagitis')) return '患者有反流性食管炎诊断。';
  if (text.includes('hyperphosphatemia') || text.includes('hyperphosphataemia')) return '患者患有高磷血症。';
  if (text.includes('chronic hepatitis b')) return '患者患有慢性乙型肝炎。';
  if (text.includes('chronic hbv')) return '患者存在慢性乙型肝炎病毒（HBV）感染。';
  if (text.includes('compensated liver') || text.includes('compensated cirrhosis')) return '患者患有代偿性肝病。';
  if (text.includes('nucleoside') && text.includes('pediatric')) return '儿科患者为核苷（酸）初治。';
  if (text.includes('nucleoside')) return '患者为核苷（酸）初治。';
  if (text.includes('first-line ppi') || text.includes('prior ppi') || text.includes('previous ppi') || text.includes('proton pump inhibitor')) return '既往有一线质子泵抑制剂（PPI）用药史。';
  if (text.includes('adult')) return '患者为成人。';
  if (/aged?\s+2\s+to\s+under\s+18|2\s+years?\s+to\s+less\s+than\s+18/.test(text)) return '患者年龄为2岁至未满18岁。';
  return '';
};

const legacyEvidence = computed<EvidenceEntry[]>(() =>
  (selectedViolation.value?.highlights || []).map((item) => ({
    source_path: item.field_path,
    text: item.highlighted_text,
  })),
);

const sourceDisplayName = (path: string) => {
  const root = path.replace(/^\$\./, '').split(/[.[]/)[0];
  const labels: Record<string, string> = {
    诊断: 'Diagnosis Records',
    诊断信息: 'Diagnosis Records',
    用药信息: 'Medication Records',
    医保信息: 'Insurance Information',
    入院记录: 'Admission Record',
    首次病程记录: 'First Progress Note',
    检验信息: 'Laboratory Results',
    检验报告: 'Laboratory Results',
    检查结果: 'Laboratory Results',
    辅助检查: 'Laboratory Results',
    收费报告: 'Charge Records',
  };
  return labels[root || ''] || 'Medical Record';
};

interface EvidenceRecordGroup {
  key: string;
  root: string;
  index: number | null;
  entries: EvidenceEntry[];
}

const fieldDisplayName = (path: string) => {
  const segments = path.split('.');
  const field = segments[segments.length - 1] || '';
  const labels: Record<string, string> = {
    收费项目名称: 'Charge Item', 收费日期: 'Charge Date', 项目数量: 'Quantity',
    项目单价: 'Unit Price', 项目费用: 'Charge Amount', 诊断名称: 'Diagnosis',
    诊断类型: 'Diagnosis Type', 诊断时间: 'Diagnosis Date', 药品名: 'Medication',
    药品通用名: 'Generic Drug', 给药时间: 'Administration Time', 剂量: 'Dose',
    检验项目: 'Test', 检验结果: 'Result', 检验值: 'Result', 单位: 'Unit', 参考范围: 'Reference Range',
  };
  return labels[field] || (/^[\x00-\x7F]+$/.test(field) ? field : 'Original field');
};

const evidenceValueEnglish = (text: string) => {
  const translated = getRuleNameEnglish(text);
  if (!translated || /[\u3400-\u9fff]/.test(translated)) return '';
  return translated.trim().toLowerCase() === text.trim().toLowerCase()
    ? ''
    : translated;
};

const originalEvidenceLabel = (entries: EvidenceEntry[]) =>
  entries.some((entry) => /[\u3400-\u9fff]/.test(entry.text))
    ? 'Original Medical Record (Chinese)'
    : 'Evidence used for audit';

const evidenceEntriesForFinding = computed<EvidenceEntry[]>(() => {
  const selected = selectedViolation.value;
  if (!selected) return [];
  const clinicalConditions = isRestrictedMedication(selected)
    ? Object.values(selected.audit_evidence?.atomic_results || {})
    : decisionConditions.value;
  const entries = [
    ...(selected.audit_evidence?.applicability?.evidence || []),
    // Only actual evidence used by an atomic check belongs in the default
    // evidence panel. checked_records are deliberately excluded here: they
    // describe the search scope of an unsuccessful diagnosis lookup, not
    // evidence for or against an unrelated diagnosis.
    ...clinicalConditions.flatMap((condition) => condition.evidence || []),
  ];
  return entries.length ? entries : legacyEvidence.value;
});

const unmatchedDiagnosisChecks = computed(() => {
  const selected = selectedViolation.value;
  if (!selected || !isRestrictedMedication(selected)) return [] as { id: string; description: string; condition: AtomicEvidence }[];
  return Object.entries(selected.audit_evidence?.atomic_results || {})
    .filter(([, condition]) => isUnmatchedDiagnosis(condition))
    .map(([id, condition]) => ({
      id,
      description: condition.normalized_constraint || 'Required diagnosis',
      condition,
    }));
});

const groupedEvidence = computed(() => {
  const groups = new Map<string, EvidenceRecordGroup>();
  const ungrouped: EvidenceEntry[] = [];
  for (const entry of evidenceEntriesForFinding.value) {
    const normalized = entry.source_path.replace(/^\$\.?/, '');
    const match = normalized.match(/^([^.[\]]+)\[(\d+)\]/);
    if (!match) {
      ungrouped.push(entry);
      continue;
    }
    const root = match[1]!;
    const index = Number(match[2]);
    const key = `${root}[${index}]`;
    const group = groups.get(key) || { key, root, index, entries: [] };
    if (!group.entries.some((item) => item.source_path === entry.source_path && item.text === entry.text)) {
      group.entries.push(entry);
    }
    groups.set(key, group);
  }
  return {
    records: [...groups.values()].sort((a, b) => a.root.localeCompare(b.root) || (a.index ?? 0) - (b.index ?? 0)),
    ungrouped,
  };
});

const viewEvidenceGroup = (group: EvidenceRecordGroup) => {
  const target = group.entries.find((entry) => evidenceLocation(entry) !== null);
  if (target) viewEvidenceInRecord(target);
};

interface EligibilityBranch {
  id: string;
  title: string;
  atoms: { id: string; description: string; status: string; result?: AtomicEvidence }[];
  status: string;
}

const logicAlternatives = (node: any): string[][] => {
  if (typeof node === 'string') return [[node]];
  if (!node || typeof node !== 'object') return [];
  const [operator, rawChildren] = Object.entries(node)[0] || [];
  const children = Array.isArray(rawChildren) ? rawChildren : [rawChildren];
  if (operator === 'or') return children.flatMap(logicAlternatives);
  if (operator === 'not') return logicAlternatives(children[0]);
  return children.reduce<string[][]>((combinations, child) => {
    const alternatives = logicAlternatives(child);
    if (!alternatives.length) return combinations;
    return combinations.flatMap((left) => alternatives.map((right) => [...left, ...right]));
  }, [[]]);
};

const displayLogic = (node: any): string => {
  if (typeof node === 'string') return node;
  if (!node || typeof node !== 'object') return 'Decision logic unavailable.';
  const [operator, raw] = Object.entries(node)[0] || [];
  const children = Array.isArray(raw) ? raw : [raw];
  if (operator === 'not') return `NOT (${displayLogic(children[0])})`;
  if (operator === 'and' || operator === 'or') return `(${children.map(displayLogic).join(` ${operator.toUpperCase()} `)})`;
  return 'Decision logic unavailable.';
};

const ruleBranchTitle = (position: number) => `Rule Branch ${position + 1}`;

const displayBranchIds = (ids: string[], violation: ViolationItem) => {
  const ordered = [...ids];
  const ruleName = getRuleNameEnglish(violation.rule?.drug_name || violation.rule?.drugName || '');
  if (ruleName !== 'Entecavir Oral Solution' || decisionStatus(violation) !== 'Violation') return ordered;
  const a3Index = ordered.indexOf('A3');
  const a6Index = ordered.indexOf('A6');
  if (a3Index < 0 || a6Index < 0 || a6Index < a3Index) return ordered;
  ordered.splice(a6Index, 1);
  ordered.splice(a3Index, 0, 'A6');
  return ordered;
};

const eligibilityBranches = computed<EligibilityBranch[]>(() => {
  const selected = selectedViolation.value;
  if (!selected || !isRestrictedMedication(selected)) return [];
  const atomicResults = selected.audit_evidence?.atomic_results || {};
  const conditions = selected.current_rule_conditions || {};
  const alternatives = logicAlternatives(selected.current_rule_logic_tree);
  const branchAtoms = alternatives.length ? alternatives : [Object.keys(conditions)];
  return branchAtoms.filter((ids) => ids.length).map((ids, index) => {
    const atoms = displayBranchIds(ids, selected).map((id) => {
      const result = atomicResults[id];
      const status = result?.status === 'satisfied' ? 'Satisfied'
        : result?.status === 'unsatisfied' ? 'Not satisfied'
          : result?.status === 'insufficient_evidence' ? 'Needs review' : 'Not evaluated';
      return { id, description: conditions[id] || result?.normalized_constraint || 'Condition description unavailable', status, result };
    });
    const statuses = atoms.map((atom) => atom.status);
    const status = statuses.includes('Not satisfied') ? 'Not met'
      : statuses.includes('Needs review') ? 'Needs review'
        : statuses.every((item) => item === 'Satisfied') ? 'Eligible'
          : 'Not evaluated';
    return { id: `branch-${index + 1}`, title: ruleBranchTitle(index), atoms, status };
  });
});

const conditionViewBranches = computed<EligibilityBranch[]>(() => {
  if (eligibilityBranches.value.length) return eligibilityBranches.value;
  const selected = selectedViolation.value;
  if (!selected) return [];
  const results = selected.audit_evidence?.atomic_results || {};
  const descriptions = selected.current_rule_conditions || {};
  const alternatives = logicAlternatives(selected.current_rule_logic_tree);
  const ids = alternatives.length ? alternatives : [[...new Set([...Object.keys(descriptions), ...Object.keys(results)])]];
  return ids.filter((branch) => branch.length).map((branch, index) => ({
    id: `branch-${index + 1}`, title: ruleBranchTitle(index), status: '',
    atoms: branch.map((id) => {
      const result = results[id];
      const status = result?.status === 'satisfied' ? 'Satisfied' : result?.status === 'unsatisfied' ? 'Not satisfied' : result?.status === 'insufficient_evidence' ? 'Needs review' : 'Not evaluated';
      return { id, description: descriptions[id] || result?.normalized_constraint || 'Condition description unavailable', status, result };
    }),
  }));
});

const selectCondition = (atom: EligibilityBranch['atoms'][number]) => {
  selectedConditionId.value = atom.id;
  evidenceTarget.value = null;
  evidenceTargets.value = [];
  conditionLocationAttention.value = false;
  const condition = atom.result;
  if (!condition || atom.status === 'Not evaluated') {
    conditionLocationMessage.value = 'This condition was not evaluated.';
    return;
  }
  const targets = (condition.evidence || []).flatMap((item) => {
    const line = evidenceLocation(item);
    return line === null ? [] : [{ line, text: item.text }];
  });
  if (targets.length) {
    conditionLocationMessage.value = `Showing ${targets.length} evidence ${targets.length === 1 ? 'item' : 'items'} used to evaluate this condition.`;
    void viewRecordLine(targets[0]!.line, targets[0]!.text, targets);
    return;
  }
  const diagnosis = diagnosisLocation(condition);
  if (isUnmatchedDiagnosis(condition) && diagnosis) {
    conditionLocationMessage.value = 'No matching diagnosis was found in the diagnosis records checked.';
    conditionLocationAttention.value = true;
    void viewRecordLine(diagnosis.line, diagnosis.text);
    return;
  }
  conditionLocationMessage.value = atom.status === 'Needs review'
    ? 'Insufficient evidence to determine whether this condition is satisfied.'
    : 'Evidence location is unavailable for this condition.';
};

watch([selectedViolation, conditionViewBranches, isLoading], () => {
  if (!props.conditionRecordView || isLoading.value || !selectedViolation.value) return;
  const atoms = conditionViewBranches.value.flatMap((branch) => branch.atoms);
  const preferred = atoms.find((atom) => selectedViolation.value?.audit_evidence?.failed_atomic_ids?.includes(atom.id))
    || atoms.find((atom) => selectedViolation.value?.audit_evidence?.insufficient_atomic_ids?.includes(atom.id))
    || atoms.find((atom) => atom.result);
  if (preferred) selectCondition(preferred);
  else { selectedConditionId.value = ''; conditionLocationMessage.value = 'Condition-level evidence is unavailable for this result.'; }
}, { flush: 'post' });

const evidenceSectionTitle = computed(() =>
  isRestrictedMedication(selectedViolation.value) ? 'Supporting Clinical Evidence' : 'Supporting Evidence',
);

const metricForViolation = (violation: ViolationItem): Record<string, any> | null => {
  const atomicResults = violation.audit_evidence?.atomic_results || {};
  const candidateIds = [
    ...(violation.audit_evidence?.failed_atomic_ids || []),
    ...(violation.audit_evidence?.insufficient_atomic_ids || []),
  ];
  for (const id of candidateIds) {
    const metric = atomicResults[id]?.metrics;
    if (metric?.kind) return metric;
  }
  for (const item of Object.values(atomicResults)) if (item.metrics?.kind) return item.metrics;
  return null;
};

const decisionMetric = computed<Record<string, any> | null>(() =>
  selectedViolation.value ? metricForViolation(selectedViolation.value) : null,
);

const keyFindings = computed(() => {
  const metric = decisionMetric.value;
  if (!metric) return [] as { label: string; value: string; emphasis?: boolean }[];
  if (metric.kind === 'frequency_limit') return [
    { label: 'Actual quantity', value: String(metric.actual_quantity ?? '—'), emphasis: true },
    { label: 'Allowed quantity', value: String(metric.allowed_quantity ?? '—') },
    { label: 'Audit window', value: metric.window_days == null ? '—' : `${metric.window_days} days` },
  ];
  if (metric.kind === 'surcharge_limit') return [
    { label: 'Actual surcharge', value: metric.actual_surcharge == null ? '—' : `¥${metric.actual_surcharge}`, emphasis: true },
    { label: 'Allowed maximum', value: metric.allowed_maximum == null ? '—' : `¥${metric.allowed_maximum}` },
    ...(metric.excess_charge > 0 ? [{ label: 'Excess charge', value: `¥${metric.excess_charge}`, emphasis: true }] : []),
  ];
  if (metric.kind === 'same_day_relation') return [
    ...(metric.target_items?.length ? [{ label: 'Charge item A', value: metric.target_items.join(', ') }] : []),
    ...(metric.related_items?.length ? [{ label: 'Charge item B', value: metric.related_items.join(', ') }] : []),
    { label: 'Overlapping date', value: metric.overlapping_dates?.join(', ') || '—', emphasis: true },
  ];
  return [];
});

const decisionNarrative = (v: ViolationItem) => {
  if (isRestrictedMedication(v)) return eligibilitySummary(v);
  const metric = decisionMetric.value;
  if (metric?.kind === 'frequency_limit' && metric.actual_quantity != null && metric.allowed_quantity != null && metric.window_days != null) {
    return `The charge quantity was ${metric.actual_quantity} within ${metric.window_days} days, exceeding the allowed quantity of ${metric.allowed_quantity}.`;
  }
  if (metric?.kind === 'surcharge_limit' && metric.actual_surcharge != null && metric.allowed_maximum != null) {
    return `The recorded surcharge was ¥${metric.actual_surcharge}, above the allowed maximum of ¥${metric.allowed_maximum}.`;
  }
  if (metric?.kind === 'same_day_relation' && metric.overlapping_dates?.length) {
    return `The related charge items were both recorded on ${metric.overlapping_dates.join(', ')}.`;
  }
  return shortReason(v);
};
</script>

<template>
  <div class="page-wrap" :class="{ 'page-wrap--embedded': embedded }">
    <div v-if="!embedded" class="page-header-card">
      <div class="title-row">
        <div class="title-left">
          <span class="detail-header-icon" aria-hidden="true"><ClipboardCheck :size="24" :stroke-width="1.75" /></span>
          <div class="title-text">
            <h1 class="page-title">Audit Result Detail</h1>
            <div class="sub-info">
              <span class="sub-item">Task: {{ taskId }}</span>
              <span class="dot">•</span>
              <span class="sub-item">Hospitalization ID: {{ hospitalizationId }}</span>
            </div>
          </div>
        </div>
        <div class="header-actions">
          <ElButton @click="goBack" class="back-btn">
            <ElIcon class="el-icon--left"><ArrowLeft /></ElIcon>Back to List
          </ElButton>
        </div>
      </div>

      <!-- <div class="patient-bar">
        <div class="pitem">
          <div class="k">
            <ElIcon><User /></ElIcon> 患者信息
          </div>
          <div class="v user-name">
            {{ patientSummary.name }}
            <span class="sub-v"
              >({{ patientSummary.sex }}/{{ patientSummary.age }})</span
            >
          </div>
        </div>
        <div class="pitem">
          <div class="k">科室</div>
          <div class="v">{{ patientSummary.dept }}</div>
        </div>
        <div class="pitem">
          <div class="k">费用总额</div>
          <div class="v fee">¥ {{ patientSummary.total }}</div>
        </div>
      </div> -->
    </div>

    <div class="page-body" v-loading="isLoading">
      <div v-if="error" class="error-container">
        <ElIcon><Warning /></ElIcon> {{ error }}
      </div>

      <div v-else-if="conditionRecordView" class="grid-layout condition-record-layout">
        <div class="panel condition-panel">
          <div class="panel-header"><div class="panel-title">Violation Details</div></div>
          <div v-if="selectedViolation" class="condition-panel__body">
            <h2>{{ getViolationName(selectedViolation) }}</h2>
            <details class="condition-context-details">
              <summary>Rule context</summary>
              <div class="condition-context-details__body">
                <div class="condition-context-item">
                  <span>Rule category</span>
                  <p>{{ formatRuleType(selectedViolation.rule?.type) }}</p>
                </div>
                <div class="condition-context-item">
                  <span>Rule description</span>
                  <p>{{ getRuleDescription(selectedViolation) === 'English translation unavailable' ? selectedViolation.rule?.description : getRuleDescription(selectedViolation) }}</p>
                </div>
                <div class="condition-context-item condition-context-item--logic">
                  <span>Decision Logic</span>
                  <p>{{ displayLogic(selectedViolation.current_rule_logic_tree) }}</p>
                </div>
              </div>
            </details>
            <p class="condition-decision" :class="{ 'condition-decision--review': decisionStatus(selectedViolation) === 'Needs review' }"><strong>Violation Reason</strong><span>{{ decisionNarrative(selectedViolation) }}</span></p>
            <div v-for="branch in conditionViewBranches" :key="branch.id" class="eligibility-branch">
              <div class="eligibility-branch__heading"><strong>{{ branch.title }}</strong><span>{{ branch.status }}</span></div>
              <button v-for="atom in branch.atoms" :key="atom.id" type="button" class="eligibility-atom condition-choice" :class="{ 'condition-choice--active': selectedConditionId === atom.id }" :aria-pressed="selectedConditionId === atom.id" @click="selectCondition(atom)">
                <span class="atom-status" :class="`atom-status--${atom.status.toLowerCase().replaceAll(' ', '-')}`">{{ atom.status === 'Satisfied' ? '✓' : atom.status === 'Not satisfied' ? '!' : '–' }}</span>
                <span class="eligibility-atom__description">
                  <span>{{ englishText(atom.description) || 'Condition description unavailable' }}</span>
                  <small v-if="chineseAtomDescription(atom.description)">{{ chineseAtomDescription(atom.description) }}</small>
                </span>
                <span class="eligibility-atom__id" :class="{ 'eligibility-atom__id--not-satisfied': atom.status === 'Not satisfied' }">{{ atom.id }} · {{ atomStatusLabel(atom.status) }}</span>
              </button>
            </div>
            <p v-if="!conditionViewBranches.length" class="evidence-muted">Condition-level results are unavailable. {{ getViolationReason(selectedViolation) }}</p>
          </div>
        </div>
        <div class="panel preview-panel">
          <div class="panel-header"><div class="panel-title"><ElIcon class="mr-1"><Document /></ElIcon> Medical Record · Original (Chinese)</div></div>
          <p class="condition-location-message" :class="{ 'condition-location-message--attention': conditionLocationAttention }" role="status">{{ conditionLocationMessage }}</p>
          <div class="virtual-scroller" ref="scrollerRef" @scroll="onScroll">
            <div class="phantom" :style="{ height: `${totalHeight}px` }"></div>
            <div class="render-area" :style="{ transform: `translateY(${visibleData.startOffset}px)` }">
              <div v-for="line in visibleData.items" :key="line.index" :data-record-line="line.index" class="line-item" v-html="line.content"></div>
            </div>
          </div>
          <div v-if="showReviewerFeedback" class="record-feedback-action">
            <ElButton type="primary" @click="openFeedback">Provide feedback</ElButton>
          </div>
        </div>
      </div>
      <div v-else class="grid-layout">
        <div class="panel list-panel">
          <div class="panel-header">
            <div class="panel-title">
              <ElIcon class="mr-1"><Warning /></ElIcon> Violation Items
            </div>
            <div class="panel-badge">{{ allViolationsInCase.length }}</div>
          </div>
          <div class="list-content">
            <button
              v-for="v in allViolationsInCase" :key="v.id" type="button"
              class="violation-card" :class="{ active: selectedViolation?.id === v.id }"
              :aria-pressed="selectedViolation?.id === v.id" @click="selectViolation(v)"
            >
              <span class="rule-title">{{ getViolationName(v) }}</span>
              <span class="list-meta"><span class="rule-type">{{ formatRuleType(v.rule?.type) }}</span><span class="list-status" :class="`list-status--${decisionStatus(v).toLowerCase().replaceAll(' ', '-')}`">{{ decisionStatus(v) }}</span></span>
              <span class="list-reason">{{ shortReason(v) }}</span>
            </button>
            <ElEmpty
              v-if="allViolationsInCase.length === 0"
              description="No violation data available."
            />
          </div>
        </div>

        <div class="panel preview-panel">
          <div class="panel-header">
            <div class="panel-title"><ElIcon class="mr-1"><Document /></ElIcon> Finding Details</div>
            <ElButton v-if="recordVisible" link type="primary" @click="recordVisible = false">Back to Finding Details</ElButton>
          </div>

          <div v-if="!selectedViolation" class="evidence-empty">
            <ElEmpty description="Select a violation to view its evidence." />
          </div>
          <div v-else-if="!recordVisible" class="evidence-content">
            <div class="finding-header">
              <div class="finding-header__main">
                <h2>{{ getViolationName(selectedViolation) }}</h2>
                <span class="rule-type">{{ formatRuleType(selectedViolation.rule?.type) }}</span>
              </div>
              <span class="status-label" :class="decisionStatus(selectedViolation) === 'Needs review' ? 'status-review' : decisionStatus(selectedViolation) === 'Violation' ? 'status-violation' : 'status-neutral'">{{ decisionStatus(selectedViolation) }}</span>
            </div>

            <section class="decision-section detail-section">
              <h3 class="detail-section__title">Inspection Decision</h3>
              <div class="detail-section__body">
              <div class="decision-summary" :class="{ 'decision-summary--review': decisionStatus(selectedViolation) === 'Needs review' }">
              <div class="decision-summary__text">
                <strong>{{ decisionStatus(selectedViolation) === 'Violation' ? 'Violation detected' : decisionStatus(selectedViolation) }}</strong>
                <span class="violation-reason-label">Violation Reason</span>
                <p class="violation-reason">{{ decisionNarrative(selectedViolation) }}</p>
                </div>
                <ElButton v-if="unmatchedDiagnosisCondition && diagnosisLocation(unmatchedDiagnosisCondition)" link type="primary" @click="viewDiagnosisRecords(unmatchedDiagnosisCondition)">View diagnosis records</ElButton>
              </div>
              <div v-if="showReviewerFeedback" class="reviewer-feedback-callout">
                <div><strong>Is this assessment correct?</strong><span>Submit clinical feedback when the policy or medical evidence needs review.</span></div>
                <ElButton type="primary" plain @click="openFeedback">Provide feedback</ElButton>
              </div>
              </div>
            </section>

            <section v-if="isRestrictedMedication(selectedViolation) && eligibilityBranches.length" class="eligibility-section detail-section">
              <h3 class="detail-section__title">Violation Details</h3>
              <div class="detail-section__body">
              <p class="evidence-muted">Each rule branch is shown from the compiled rule logic. Conditions that were not executed are marked as Not evaluated.</p>
              <div v-for="branch in eligibilityBranches" :key="branch.id" class="eligibility-branch">
                <div class="eligibility-branch__heading">
                  <strong>{{ branch.title }}</strong>
                  <span class="branch-status" :class="`branch-status--${branch.status.toLowerCase().replaceAll(' ', '-')}`">{{ branch.status }}</span>
                </div>
                <div v-for="atom in branch.atoms" :key="atom.id" class="eligibility-atom">
                  <span class="atom-status" :class="`atom-status--${atom.status.toLowerCase().replaceAll(' ', '-')}`">{{ atom.status === 'Satisfied' ? '✓' : atom.status === 'Not satisfied' ? '!' : atom.status === 'Needs review' ? '?' : '–' }}</span>
                  <span class="eligibility-atom__description">
                    <span>{{ englishText(atom.description) || 'Condition description unavailable' }}</span>
                    <small v-if="chineseAtomDescription(atom.description)">{{ chineseAtomDescription(atom.description) }}</small>
                  </span>
                  <span class="eligibility-atom__id" :class="{ 'eligibility-atom__id--not-satisfied': atom.status === 'Not satisfied' }">{{ atom.id }} · {{ atomStatusLabel(atom.status) }}</span>
                </div>
              </div>
              </div>
            </section>

            <section v-if="keyFindings.length" class="findings-section">
              <h3>Key Findings</h3>
              <div class="finding-metrics">
                <div v-for="finding in keyFindings" :key="finding.label" class="metric-item">
                  <span>{{ finding.label }}</span>
                  <strong :class="{ 'metric-item--alert': finding.emphasis }">{{ finding.value }}</strong>
                </div>
              </div>
            </section>

            <section class="support-section detail-section">
              <h3 class="detail-section__title">{{ evidenceSectionTitle }} <span v-if="groupedEvidence.records.length">— {{ groupedEvidence.records.length }} record{{ groupedEvidence.records.length === 1 ? '' : 's' }}</span></h3>
              <div class="detail-section__body">
              <div v-for="check in unmatchedDiagnosisChecks" :key="check.id" class="diagnosis-not-found">
                <div>
                  <strong>Required diagnosis not found</strong>
                  <p>{{ englishText(check.description) || 'Required diagnosis' }} <span>· {{ check.id }}</span></p>
                  <small>Not found in the diagnosis records checked. Other diagnosis records are hidden by default.</small>
                </div>
                <ElButton v-if="diagnosisLocation(check.condition)" link type="primary" @click="viewDiagnosisRecords(check.condition)">View all diagnoses</ElButton>
              </div>
              <div v-for="group in groupedEvidence.records" :key="group.key" class="evidence-table-wrap">
                <div class="evidence-table-head">
                  <span>{{ sourceDisplayName(group.entries[0]?.source_path || '') }} · {{ originalEvidenceLabel(group.entries) }}</span>
                  <ElButton link type="primary" @click="viewEvidenceGroup(group)">View in Medical Record</ElButton>
                </div>
                <table class="evidence-table">
                  <tbody>
                    <tr v-for="entry in group.entries" :key="`${entry.source_path}-${entry.text}`">
                      <th>{{ fieldDisplayName(entry.source_path) }}</th>
                      <td><div v-if="evidenceValueEnglish(entry.text)" class="evidence-value"><strong>{{ evidenceValueEnglish(entry.text) }}</strong><span>Original: {{ entry.text }}</span></div><span v-else>{{ entry.text }}</span></td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <div v-for="(entry, index) in groupedEvidence.ungrouped" :key="`ungrouped-${index}`" class="evidence-excerpt">
                <span class="evidence-record__source">{{ sourceDisplayName(entry.source_path) }} · {{ originalEvidenceLabel([entry]) }}</span>
                <div class="original-text">{{ entry.text }}</div>
                <ElButton v-if="evidenceLocation(entry) !== null" link type="primary" @click="viewEvidenceInRecord(entry)">View in Medical Record</ElButton>
              </div>
              <p v-if="!groupedEvidence.records.length && !groupedEvidence.ungrouped.length" class="evidence-muted">No evidence excerpts were saved for this result.</p>
              </div>
            </section>

            <details v-if="selectedViolation.audit_evidence" class="logic-details">
              <summary>Decision Logic</summary>
              <div v-for="condition in decisionConditions" :key="condition.id" class="logic-row">
                <div class="logic-row__text">
                  <span class="logic-condition-status" :class="`logic-condition-status--${conditionStatusTone(condition)}`">{{ condition.id }} · {{ statusText(condition) }}</span>
                  <p>{{ englishText(condition.normalized_constraint) || 'Condition description unavailable' }}</p>
                  <p>{{ isUnmatchedDiagnosis(condition) ? 'No matching diagnosis was found in the diagnosis records checked.' : condition.status === 'insufficient_evidence' ? 'Insufficient evidence to determine whether this condition is satisfied.' : englishText(condition.reason) || 'No detailed reason was saved.' }}</p>
                  <div v-if="condition.searched_paths?.length" class="evidence-muted">Sources checked: {{ [...new Set(condition.searched_paths.map(sourceDisplayName))].join(', ') }}</div>
                </div>
                <ElButton v-if="isUnmatchedDiagnosis(condition) && diagnosisLocation(condition)" link type="primary" @click="viewDiagnosisRecords(condition)">View diagnosis records</ElButton>
              </div>
              <div v-for="condition in supportingConditions" :key="`support-${condition.id}`" class="logic-row logic-row--muted">
                <div class="logic-row__text">
                  <span class="logic-condition-status" :class="`logic-condition-status--${conditionStatusTone(condition)}`">{{ condition.id }} · {{ statusText(condition) }}</span>
                  <p>{{ englishText(condition.normalized_constraint) || 'Condition description unavailable' }}</p>
                </div>
              </div>
            </details>
            <details class="policy-details"><summary>View full policy rule</summary><p>{{ getRuleDescription(selectedViolation) === 'English translation unavailable' ? selectedViolation.rule?.description : getRuleDescription(selectedViolation) }}</p></details>
          </div>

          <div v-show="recordVisible" class="virtual-scroller" ref="scrollerRef" @scroll="onScroll">
            <div class="phantom" :style="{ height: `${totalHeight}px` }"></div>
            <div class="render-area" :style="{ transform: `translateY(${visibleData.startOffset}px)` }">
              <div v-for="line in visibleData.items" :key="line.index" :data-record-line="line.index" class="line-item" v-html="line.content"></div>
            </div>
          </div>
        </div>
      </div>
    </div>
    <el-dialog v-model="feedbackVisible" title="Provide audit feedback" width="520px" destroy-on-close>
      <p class="feedback-dialog-copy">Is this violation result correct?</p>
      <div class="feedback-verdict-actions">
        <el-button :type="feedbackVerdict === 'correct' ? 'primary' : 'default'" @click="feedbackVerdict = 'correct'">Correct</el-button>
        <el-button :type="feedbackVerdict === 'wrong' ? 'danger' : 'default'" @click="feedbackVerdict = 'wrong'">Wrong</el-button>
      </div>
      <el-form v-if="feedbackVerdict === 'wrong'" label-position="top">
        <el-form-item label="Why is the assessment wrong?" required><el-input v-model="feedbackForm.note" type="textarea" :rows="4" placeholder="Describe the incorrect evidence interpretation or policy condition." /></el-form-item>
      </el-form>
      <template #footer><el-button @click="feedbackVisible = false">Cancel</el-button><el-button type="primary" :loading="feedbackSubmitting" @click="submitFeedback">Submit feedback</el-button></template>
    </el-dialog>
  </div>
</template>

<style scoped>
.condition-panel__body { padding: 16px; overflow: auto; }.condition-panel__body h2 { margin: 0; font-size: 17px; overflow-wrap: anywhere; }.condition-decision { margin: 12px 0; color: #a73737; font-size: 13px; line-height: 1.5; }.condition-choice { width: 100%; border: 0; text-align: left; background: #fff; cursor: pointer; }.condition-choice:hover, .condition-choice--active { background: #edf6ff; }.condition-choice:focus-visible { outline: 2px solid #409eff; outline-offset: -2px; }.condition-location-message { margin: 0; padding: 10px 16px; color: #62768e; background: #f7f9fc; font-size: 13px; }.condition-record-layout .virtual-scroller { min-height: 480px; }
.condition-policy { margin: 10px 0 0; color: #52677f; font-size: 13px; line-height: 1.5; overflow-wrap: anywhere; }.condition-logic { margin-top: 16px; padding: 10px 12px; border-radius: 6px; background: #f5f7fa; color: #40556d; font-size: 13px; }.condition-logic p { margin: 6px 0 0; overflow-wrap: anywhere; }.condition-location-message--attention { color: #8b5811; background: #fff8e9; border-left: 3px solid #d99a2b; font-weight: 600; }
.grid-layout { grid-template-columns: minmax(0, 3fr) minmax(0, 7fr) !important; }
.panel, .evidence-content { min-width: 0; }
.violation-card { display: flex; flex-direction: column; width: 100%; text-align: left; border-left: 1px solid transparent; }
.violation-card.active { border-left-color: #93c5fd; }
.reviewer-feedback-callout { display:flex; align-items:center; justify-content:space-between; gap:16px; margin-top:16px; padding:12px 14px; border:1px solid #bfdbfe; border-radius:8px; background:#eff6ff; }
.reviewer-feedback-callout strong, .reviewer-feedback-callout span { display:block; }.reviewer-feedback-callout span { margin-top:3px; color:#58708d; font-size:13px; line-height:1.45; }
.condition-record-layout .preview-panel { position:relative; }
.record-feedback-action { position:absolute; right:20px; bottom:20px; z-index:2; }
.feedback-dialog-copy { margin:0 0 18px; color:#64748b; line-height:1.55; }
.feedback-verdict-actions { display:flex; gap:10px; margin:0 0 18px; }.feedback-verdict-actions .el-button { min-width:120px; }
.violation-card:focus-visible { outline: 3px solid #409eff; outline-offset: 2px; }
.list-category { margin-top: 5px; color: #667b95; font-size: 12px; }
.list-meta { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 5px; }
.list-meta .list-category { margin-top: 0; }
.list-meta .rule-type { margin-top: 0; }
.list-status { flex: none; padding: 2px 6px; border-radius: 3px; font-size: 11px; font-weight: 600; background: #eef4f7; color: #52677f; }
.list-status--violation { background: #fef0f0; color: #b83232; }.list-status--needs-review { background: #fdf4df; color: #976400; }.list-status--compliant { background: #ecf9f0; color: #237a49; }
.list-reason { margin-top: 8px; color: #465468; font-size: 13px; line-height: 1.4; overflow-wrap: anywhere; }
.finding-header { display: flex; align-items: flex-start; gap: 12px; flex-wrap: wrap; }
.finding-header h2 { margin: 0; flex: 1; min-width: 0; font-size: 19px; line-height: 1.35; color: #263445; overflow-wrap: anywhere; }
.finding-category { margin-top: 4px; color: #71839a; font-size: 13px; }
.status-label { padding: 3px 9px; border-radius: 4px; font-weight: 600; font-size: 12px; }
.status-violation { background: #fef0f0; color: #b83232; }
.status-review { background: #fdf4df; color: #976400; }
.status-neutral { background: #eef4f7; color: #465c6b; }
.decision-section, .support-section { margin-top: 18px; }
.decision-section h3, .support-section h3, .findings-section h3 { margin: 0 0 9px; font-size: 14px; color: #344457; }
.decision-summary { border-left: 3px solid #d94d4d; padding: 10px 13px; background: #fffafa; color: #354458; line-height: 1.5; }
.decision-summary strong { color: #a62d2d; }.decision-summary p { margin: 3px 0 0; }
.decision-summary--review { border-left-color: #d6a13c; background: #fffbf0; }.decision-summary--review strong { color: #89600c; }
.eligibility-section { margin-top: 18px; }.eligibility-section h3 { margin: 0 0 5px; font-size: 14px; color: #344457; }
.eligibility-branch { margin-top: 9px; border: 1px solid #e3eaf2; border-radius: 7px; overflow: hidden; background: #fff; }
.eligibility-branch__heading { display: flex; justify-content: space-between; align-items: center; gap: 10px; padding: 8px 11px; background: #f6f9fd; color: #40556d; font-size: 13px; }
.branch-status { padding: 2px 7px; border-radius: 3px; background: #eef4f7; color: #52677f; font-size: 11px; font-weight: 600; }.branch-status--eligible { background: #ecf9f0; color: #237a49; }.branch-status--not-met { background: #fef0f0; color: #b83232; }.branch-status--needs-review { background: #fdf4df; color: #976400; }
.eligibility-atom { display: flex; gap: 8px; align-items: flex-start; padding: 8px 11px; border-top: 1px solid #edf1f5; color: #354458; font-size: 13px; line-height: 1.45; }.atom-status { width: 16px; flex: none; color: #71839a; font-weight: 700; text-align: center; }.atom-status--satisfied { color: #258452; }.atom-status--not-satisfied { color: #c13d3d; }.atom-status--needs-review { color: #a77212; }.eligibility-atom__description { flex: 1; min-width: 0; overflow-wrap: anywhere; }.eligibility-atom__id { flex: none; color: #71839a; font-size: 11px; white-space: nowrap; }
.findings-section { margin-top: 18px; }.finding-metrics { display: flex; flex-wrap: wrap; border: 1px solid #e8edf3; border-radius: 7px; overflow: hidden; }
.metric-item { padding: 9px 14px; min-width: 135px; border-right: 1px solid #e8edf3; display: flex; flex-direction: column; gap: 3px; font-size: 12px; color: #71839a; }
.metric-item strong { color: #344457; font-size: 15px; }.metric-item strong.metric-item--alert { color: #c13d3d; }
.decision-item { padding: 11px 14px; margin: 8px 0; border-left: 3px solid #e36868; background: #fff8f7; overflow-wrap: anywhere; }
.decision-item--review { border-left-color: #d6a13c; background: #fffbf0; }
.decision-item--review .decision-heading { color: #89600c; }
.decision-heading { font-weight: 700; color: #8d3030; }
.decision-heading span { color: #71839a; font-size: 12px; font-weight: 500; }
.condition-description, .decision-reason { margin: 5px 0; color: #354458; line-height: 1.45; overflow-wrap: anywhere; }
.support-row { display: flex; gap: 8px 16px; flex-wrap: wrap; align-items: baseline; border-top: 1px solid #edf0f4; padding: 8px 0; color: #38495c; font-size: 13px; overflow-wrap: anywhere; }
.support-check { color: #258452; }.support-check span { color: #354458; }.support-check--muted { color: #738195; }
.support-value { overflow-wrap: anywhere; }
.original-inline { color: #657487; }
.evidence-table-wrap { margin-top: 9px; border: 1px solid #e3eaf2; border-radius: 7px; overflow: hidden; background: #fff; }
.diagnosis-not-found { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-top: 9px; padding: 10px 12px; border: 1px solid #f0dfbc; border-left: 3px solid #d6a13c; border-radius: 6px; background: #fffcf5; color: #49596b; }.diagnosis-not-found strong { color: #8b620f; font-size: 13px; }.diagnosis-not-found p { margin: 3px 0; line-height: 1.4; }.diagnosis-not-found p span { color: #71839a; font-size: 12px; }.diagnosis-not-found small { color: #71839a; line-height: 1.4; }
.evidence-table-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 7px 11px; background: #f6f9fd; color: #58708e; font-size: 12px; font-weight: 600; }
.evidence-table { width: 100%; border-collapse: collapse; font-size: 13px; }.evidence-table th, .evidence-table td { padding: 7px 11px; text-align: left; border-top: 1px solid #edf1f5; vertical-align: top; overflow-wrap: anywhere; }.evidence-table th { width: 145px; color: #667b95; font-weight: 500; background: #fbfcfe; }.evidence-table td { color: #354458; }
.evidence-value { display: flex; flex-direction: column; gap: 2px; }.evidence-value strong { color: #354458; font-weight: 500; }.evidence-value span { color: #7a8ba1; font-size: 12px; }
.logic-details { margin-top: 18px; padding: 11px 13px; border-radius: 7px; background: #f7f9fc; color: #354458; }.logic-details summary { cursor: pointer; color: #4c6178; font-weight: 600; }.logic-row { padding: 10px 0; border-top: 1px solid #e4eaf1; }.logic-row:first-of-type { margin-top: 9px; }.logic-row strong { color: #3e536a; }.logic-row strong span { color: #71839a; font-weight: 500; }.logic-row p { margin: 4px 0; line-height: 1.45; }.logic-row--muted { color: #71839a; }
/* The action is pinned to the far right and vertically centred, matching
   the "Required diagnosis not found" block. The body is inset a further
   14px so its text sits on the same left edge as every other level-3
   text, and its buttons on the same right edge. The heading keeps the
   block's own padding, so its marker stays where it always was. */
.logic-details { padding: 11px 13px; }
.logic-row {
  margin-left: 14px;
  margin-right: 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.logic-row__text { min-width: 0; flex: 1; }
.logic-row > .el-button { flex: none; align-self: center; }
.evidence-excerpt { margin-top: 8px; color: #354458; }.original-text { white-space: pre-wrap; overflow-wrap: anywhere; }
.policy-details { border-top: 1px solid #e9edf2; margin-top: 18px; padding-top: 14px; color: #354458; overflow-wrap: anywhere; }
.policy-details summary { color: #1675d1; cursor: pointer; }
.policy-details p { line-height: 1.5; }
@media (max-width: 800px) { .grid-layout { grid-template-columns: minmax(0, 1fr) !important; height: auto !important; } .list-content { max-height: 320px; } }
@media (max-width: 800px) { .diagnosis-not-found { align-items: flex-start; flex-direction: column; gap: 5px; } }

.evidence-content {
  flex: 1;
  overflow: auto;
  padding: 20px 24px;
}
.evidence-section + .evidence-section {
  margin-top: 24px;
}
.evidence-section__title {
  font-size: 15px;
  font-weight: 700;
  color: #263d59;
}
.evidence-section__subtitle,
.evidence-muted {
  margin: 6px 0 10px;
  font-size: 12px;
  line-height: 1.6;
  color: #71839a;
}
.evidence-record {
  margin-top: 10px;
  padding: 12px 14px;
  border: 1px solid #e5edf7;
  border-radius: 8px;
  background: #f8fbff;
}
.evidence-record__source {
  margin-bottom: 5px;
  font-size: 12px;
  font-weight: 600;
  color: #6683a7;
}
.evidence-record__text {
  color: #354b65;
  line-height: 1.6;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.condition-evidence {
  margin-top: 12px;
}
.condition-evidence__heading {
  color: #354b65;
  font-weight: 600;
  line-height: 1.5;
}
.condition-evidence__reason {
  margin-top: 5px;
  color: #ad6b19;
  line-height: 1.5;
}
.evidence-notice {
  padding: 11px 14px;
  margin-bottom: 20px;
  border: 1px solid #f2dfb7;
  border-radius: 8px;
  background: #fffaf0;
  color: #8b6b34;
  font-size: 12px;
  line-height: 1.6;
}
/* 布局与配色 */
.page-wrap {
  background: #f5f7fb;
  padding: 20px;
  min-height: calc(100vh - 80px);
  display: flex;
  flex-direction: column;
  gap: 16px;
  font-family:
    -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Microsoft YaHei',
    sans-serif;
}
.page-wrap--embedded { min-height: 0; padding: 0; background: transparent; gap: 0; }
.page-wrap--embedded .page-body { min-height: 620px; }
/* PANEL surface: white ground, hairline border, no shadow. */
.page-header-card {
  background: #fff;
  border-radius: 10px;
  border: 1px solid #e2e8f0;
  padding: 20px 24px;
  box-shadow: none;
}
.title-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 20px;
}
.title-left {
  display: flex;
  align-items: center;
  gap: 12px;
}
.sub-info {
  margin-left: 12px;
  font-size: 13px;
  color: #909399;
  display: flex;
  align-items: center;
  gap: 8px;
  background: #f4f4f5;
  padding: 4px 10px;
  border-radius: 4px;
}
.sub-item {
  font-family: monospace;
}
.dot {
  color: #dcdfe6;
}

.patient-bar {
  background: #fcfcfc;
  border: 1px solid #ebeef5;
  border-radius: 6px;
  padding: 16px 20px;
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 20px;
}
.pitem {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.k {
  font-size: 12px;
  color: #909399;
  display: flex;
  align-items: center;
  gap: 4px;
}
.v {
  font-size: 15px;
  font-weight: 600;
  color: #303133;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.sub-v {
  font-size: 13px;
  color: #909399;
  font-weight: normal;
  margin-left: 4px;
}
.v.fee {
  color: #f56c6c;
  font-family: monospace;
  font-size: 16px;
}

.page-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.grid-layout {
  display: grid;
  grid-template-columns: 380px 1fr;
  gap: 16px;
  height: 100%;
  min-height: 600px;
}

/* PANEL surface: white ground, hairline border, no shadow. */
.panel {
  background: #fff;
  border-radius: 10px;
  border: 1px solid #e2e8f0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  box-shadow: none;
}
.panel-header {
  height: 50px;
  padding: 0 20px;
  background: #fff;
  border-bottom: 1px solid #ebeef5;
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.panel-title {
  font-weight: 600;
  font-size: 15px;
  color: #303133;
  display: flex;
  align-items: center;
}
.mr-1 {
  margin-right: 6px;
  font-size: 16px;
  color: #909399;
}
.panel-badge {
  background: #f56c6c;
  color: #fff;
  min-width: 20px;
  height: 20px;
  border-radius: 10px;
  font-size: 12px;
  font-weight: bold;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 0 6px;
  margin-left: 8px;
}

.list-content {
  flex: 1;
  overflow-y: auto;
  padding: 16px;
  background: #f5f7fa;
}
.violation-card {
  border: 1px solid #e4e7ed;
  border-radius: 6px;
  padding: 16px;
  margin-bottom: 12px;
  cursor: pointer;
  transition: all 0.2s;
  background: #fff;
}
/* Hover lifts the surface tone, not the surface itself. */
.violation-card:hover {
  border-color: #c6e2ff;
  transform: none;
  box-shadow: none;
}
.violation-card.active {
  border-color: #409eff;
  background: #ecf5ff;
  box-shadow: 0 0 0 1px #409eff;
}
.card-header-row {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 10px;
  gap: 8px;
}
.rule-title {
  flex: 1;
  min-width: 0;
  font-size: 15px;
  font-weight: 600;
  color: #303133;
  line-height: 1.4;
  word-break: normal;
  overflow-wrap: anywhere;
}
.card-header-row .tags {
  flex-shrink: 0;
}
.checked-conditions {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid #e8eef6;
  font-size: 12px;
  line-height: 1.5;
  color: #52677f;
}
.checked-conditions__label {
  margin-bottom: 3px;
  font-weight: 600;
  color: #70839b;
}
.desc-text {
  font-size: 13px;
  color: #606266;
  margin-bottom: 12px;
  line-height: 1.5;
}
.reason-box {
  font-size: 13px;
  color: #606266;
  line-height: 1.6;
  background: #fdf6ec;
  padding: 10px;
  border-radius: 4px;
  border: 1px solid #faecd8;
}
.active .reason-box {
  background: #fff;
  border-color: #d9ecff;
}
.reason-title {
  font-weight: 700;
  color: #e6a23c;
  margin-bottom: 4px;
}
.card-footer {
  margin-top: 10px;
  display: flex;
  justify-content: flex-end;
}
.evidence-link {
  font-size: 12px;
  color: #409eff;
  font-weight: 500;
  display: flex;
  align-items: center;
  gap: 2px;
}

/* 虚拟滚动优化版 */
.virtual-scroller {
  flex: 1;
  min-height: 0;
  max-height: min(70vh, 720px);
  overflow-y: auto;
  position: relative;
  background: #fff;
  font-family: 'JetBrains Mono', Consolas, monospace;
  font-size: 14px;
  /* 允许长文本换行，解决横向滚动问题 */
  white-space: pre-wrap;
  word-break: break-all;
  color: #606266;
}
.phantom {
  display: none;
  position: absolute;
  left: 0;
  top: 0;
  right: 0;
  z-index: -1;
}
.render-area {
  position: relative;
  left: 0;
  right: 0;
  top: 0;
  padding: 0 24px; /* 左右留白 */
}
.line-item {
  /* 行高需与计算逻辑一致 */
  line-height: 24px;
}

/* 高亮样式 */
.render-area :deep(mark.hl) {
  background-color: #ffeb3b; /* 亮黄色 */
  color: #000;
  border-radius: 2px;
  padding: 0 1px;
  box-shadow: 0 0 2px rgba(0, 0, 0, 0.2);
  font-weight: bold;
}

.back-btn {
  font-weight: 500;
}
.error-container {
  padding: 40px;
  text-align: center;
  color: #909399;
}

/* Audit evidence uses the RuleFlow workspace hierarchy in both entry modes. */
.page-wrap { padding: 24px clamp(16px, 2vw, 32px) 40px; color: #0f172a; background: #f5f7fb; }
.page-wrap--embedded { min-height: 0; padding: 0; background: transparent; }
.page-header-card { padding: 8px 0 20px; background: transparent; border: 0; border-bottom: 1px solid #dfe5ef; border-radius: 0; box-shadow: none; }
.title-row { min-height: 80px; margin: 0; }
.title-left { gap: 18px; }
.detail-header-icon { display: grid; flex: 0 0 48px; width: 48px; height: 48px; place-items: center; color: #1d4ed8; background: #eff6ff; border: 1px solid #d6e5fc; border-radius: 14px; }
.page-title { margin: 0; color: #0f172a; font-size: 28px; font-weight: 650; line-height: 1.18; letter-spacing: -0.015em; }
.sub-info { gap: 8px; margin: 5px 0 0; padding: 0; color: #475569; background: transparent; font-size: 13px; line-height: 20px; }
.dot { color: #94a3b8; }
.back-btn { min-height: 40px; padding: 0 14px; color: #475569; border-color: #cbd5e1; border-radius: 8px; }
.grid-layout { grid-template-columns: minmax(300px, 38fr) minmax(0, 62fr) !important; gap: 24px; min-height: 600px; }
.panel { border-color: #e2e8f0; border-radius: 12px; box-shadow: none; }
.panel-header { height: auto; min-height: 56px; padding: 12px 18px; background: #fff; border-bottom-color: #e2e8f0; }
.panel-title { color: #0f172a; font-size: 15px; font-weight: 600; line-height: 22px; }
.panel-title .el-icon { color: #1d4ed8; }
.panel-badge { min-width: 24px; height: 24px; color: #b91c1c; background: #fef2f2; border: 1px solid #fecaca; border-radius: 6px; font-size: 12px; }
.list-content { padding: 10px; background: #fff; }
.violation-card { margin: 0 0 6px; padding: 14px; background: #fff; border: 1px solid transparent; border-left: 3px solid transparent; border-radius: 8px; box-shadow: none; transition: background .14s ease, border-color .14s ease; }
.violation-card:hover { background: #f8fafc; border-color: #e2e8f0; transform: none; box-shadow: none; }
.violation-card.active { background: #eff6ff; border-color: #93c5fd; border-left-color: #93c5fd; box-shadow: none; }
.rule-title { color: #0f172a; font-size: 14px; line-height: 21px; }
.list-category, .list-reason { color: #64748b; }
.list-status, .status-label, .branch-status { border-radius: 6px; }
.list-status--violation, .status-violation, .branch-status--not-met { color: #b91c1c; background: #fef2f2; }
.list-status--needs-review, .status-review, .branch-status--needs-review { color: #92400e; background: #fffbeb; }
.list-status--compliant, .branch-status--eligible { color: #15803d; background: #f0fdf4; }
.condition-panel__body { padding: 18px; }
.condition-panel__body h2 { color: #0f172a; font-size: 15px; line-height: 22px; font-weight: 600; }
.condition-policy { margin-top: 10px; padding: 12px 14px; color: #334155; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; font-size: 14px; line-height: 22px; }
.condition-decision { display: flex; flex-direction: column; gap: 3px; padding: 11px 14px; color: #7f1d1d; background: #fef2f2; border-left: 0; border-radius: 6px; font-size: 14px; line-height: 22px; }
.condition-decision strong { color: #b91c1c; font-size: 12px; font-weight: 750; }
.condition-decision--review { color: #92400e; background: #fffbeb; border-left-color: #d97706; }
.condition-decision--review strong { color: #92400e; }
.eligibility-branch { margin-top: 14px; border-color: #e2e8f0; border-radius: 9px; }
.eligibility-branch__heading { min-height: 42px; padding: 10px 12px; color: #334155; background: #f8fafc; font-size: 13px; }
.eligibility-atom { gap: 10px; padding: 11px 12px; color: #334155; font-size: 13px; line-height: 20px; }
.condition-choice { border-left: 3px solid transparent; }
.condition-choice:hover { background: #f8fafc; }
.condition-choice--active, .condition-choice--active:hover { background: #e5efff; border-left-color: #2563eb; }
.condition-choice:focus-visible, .violation-card:focus-visible { outline: 2px solid #2563eb; outline-offset: -2px; }
.atom-status { width: 21px; height: 21px; line-height: 21px; border-radius: 6px; background: #f1f5f9; }
.atom-status--satisfied { color: #15803d; background: #f0fdf4; }
.atom-status--not-satisfied { color: #b91c1c; background: #fef2f2; }
.atom-status--needs-review { color: #92400e; background: #fffbeb; }
.eligibility-atom__id { color: #64748b; }
.condition-logic { margin-top: 18px; padding: 14px 0; color: #40556d; background: transparent; border: 0; border-top: 1px solid #e2e8f0; border-radius: 0; }
.condition-logic p { margin-top: 6px; color: #40556d; line-height: 22px; }
.condition-location-message { padding: 11px 18px; color: #475569; background: #f8fafc; border-bottom: 1px solid #e2e8f0; font-size: 13px; line-height: 20px; }
.condition-location-message--attention { color: #92400e; background: #fffbeb; border-left-color: #d97706; }
.virtual-scroller { color: #334155; background: #fff; font-size: 14px; }
.render-area { padding: 12px 18px; }
.line-item { border-radius: 3px; }
.render-area :deep(mark.hl) { padding: 1px 2px; color: #78350f; background: #fef08a; border-radius: 3px; box-shadow: 0 0 0 1px #facc15; font-weight: 600; }
.evidence-content { padding: 20px; }
/* ---------------------------------------------------------------
   Finding Details hierarchy
   ---------------------------------------------------------------
   Level 1  Rule name      -> largest type on the card
   Level 2  Section title  -> one step smaller, governs its content
   Level 3  Body content   -> never larger than the level above

   Each level-2 section is a tinted block so the sub-title clearly
   owns the content below it. The three blocks share one gap so the
   vertical rhythm reads as even.
   --------------------------------------------------------------- */
/* The rule-type chip and the decision badge must share one optical
   baseline, so both are centred against the rule name's line box. */
.finding-header {
  align-items: center;
}
.finding-header__main {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.finding-header h2 {
  color: #0f172a;
  font-size: 19px;
  font-weight: 600;
  line-height: 26px;
  letter-spacing: -0.01em;
  overflow-wrap: anywhere;
}
.finding-header .rule-type {
  flex: none;
  align-self: center;
}
.finding-header .status-label {
  flex: none;
  align-self: center;
}
.detail-section {
  margin-top: 20px;
}
.detail-section__title {
  display: flex;
  align-items: baseline;
  gap: 4px;
  margin: 0 0 10px;
  color: #334155;
  font-size: 15px;
  font-weight: 600;
  line-height: 21px;
}
/* The generic section h3 rules are more specific, so restate the margin
   here to keep every level-2 title at the same distance from its body. */
.decision-section.detail-section > .detail-section__title,
.eligibility-section.detail-section > .detail-section__title,
.support-section.detail-section > .detail-section__title {
  margin: 0 0 10px;
  font-size: 15px;
  line-height: 21px;
}
.detail-section__title span {
  color: #64748b;
  font-weight: 500;
}
.detail-section__body {
  padding: 12px 14px;
  /* No border: the tinted ground alone separates the block. The ground is
     kept light so the inner cards (white, hairline-framed) read as objects
     sitting on top of it rather than dissolving into it. */
  background: #f8fafc;
  border: 0;
  border-radius: 4px;
}
/* Inside a block the first element must not double the top padding. */
.detail-section__body > :first-child {
  margin-top: 0;
}
.detail-section__body > .evidence-muted {
  margin-top: 0;
  margin-bottom: 10px;
}
.detail-section__body .eligibility-branch:first-of-type,
.detail-section__body .evidence-table-wrap:first-of-type,
.detail-section__body .diagnosis-not-found:first-of-type {
  margin-top: 0;
}
/* The three level-2 blocks share one vertical gap. */
.detail-section + .detail-section {
  margin-top: 16px;
}
/* Level-3 content stays below the level-2 title in size. */
.detail-section__body,
.detail-section__body p,
.detail-section__body .decision-summary,
.detail-section__body .decision-summary strong {
  font-size: 13.5px;
  line-height: 22px;
}
.detail-section__body .decision-summary {
  margin-top: 0;
  padding: 11px 13px;
  /* The action sits at the far right, vertically centred - the same
     treatment as the "Required diagnosis not found" block below. */
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.detail-section__body .decision-summary__text {
  min-width: 0;
}
.detail-section__body .decision-summary .el-button {
  flex: none;
}
.detail-section__body .decision-summary p {
  margin-top: 4px;
}
.detail-section__body .eligibility-branch {
  margin-top: 10px;
  /* The branch sits ON the ground, so it gets a white surface plus a
     deeper heading band - otherwise it dissolves into the ground. */
  background: #fff;
}
.detail-section__body .eligibility-branch__heading {
  font-size: 13.5px;
  background: #f1f5f9;
}
.detail-section__body .evidence-table-wrap {
  background: #fff;
}
.detail-section__body .evidence-table-head {
  background: #f1f5f9;
}
.detail-section__body .eligibility-atom {
  font-size: 13.5px;
  line-height: 21px;
}
.detail-section__body .evidence-table-wrap,
.detail-section__body .diagnosis-not-found {
  margin-top: 10px;
}
.detail-section__body .evidence-table th,
.detail-section__body .evidence-table td {
  font-size: 13.5px;
  line-height: 21px;
}
.detail-section__body .evidence-value strong {
  font-size: 13.5px;
}
.detail-section__body .evidence-value span {
  font-size: 12.5px;
}
.detail-section__body .reviewer-feedback-callout {
  margin-top: 10px;
}
/* ---------------------------------------------------------------
   Decision Logic / View full policy rule
   These two are level-2 headings themselves (not level-3 content),
   so their type matches the other section titles and the text they
   govern stays one step below.
   --------------------------------------------------------------- */
.logic-details > summary,
.policy-details > summary {
  font-size: 15px;
  font-weight: 600;
  line-height: 21px;
  color: #334155;
}
.logic-details > summary {
  color: #1d4ed8;
}
.policy-details > summary {
  color: #1d4ed8;
}
/* The body under each of these headings never exceeds the heading. */
.logic-row strong,
.logic-row p,
.logic-row .evidence-muted,
.policy-details p {
  font-size: 13.5px;
  line-height: 22px;
}
/* The condition name ("Required diagnosis not found · A1") is the heading
   of its own row, so it takes the level-2 size. */
.logic-row > .logic-row__text > strong {
  font-size: 15px;
  line-height: 22px;
  color: #334155;
}
.logic-row strong {
  font-weight: 600;
}
.logic-row strong span {
  font-weight: 500;
}
/* Even vertical rhythm between the heading and its content. */
.logic-details > summary {
  margin-bottom: 10px;
}
.logic-row {
  padding: 12px 0;
}
.logic-row:first-of-type {
  margin-top: 0;
}
.logic-row p {
  /* The two body lines sit tight together - they are one thought split
     across two sentences, not two separate paragraphs. */
  margin: 2px 0;
}
/* The block's last line must not push its own margin into the padding,
   or the space below the text grows past the space above it. */
.logic-row__text > :last-child {
  margin-bottom: 0;
}
.policy-details {
  margin-top: 18px;
  padding-top: 16px;
}
.policy-details > summary {
  margin-bottom: 10px;
}
.policy-details p {
  /* The rule text aligns with every other level-3 text on the card. */
  margin: 0 27px;
}
/* When collapsed the block must still hold its own title centred in the
   grey ground - the open-state gap must not leak into the closed state. */
.logic-details:not([open]) > summary,
.policy-details:not([open]) > summary {
  margin-bottom: 0;
}
.logic-details:not([open]) {
  padding-top: 11px;
  padding-bottom: 11px;
}
.policy-details:not([open]) {
  padding-bottom: 16px;
}
.finding-category { color: #64748b; }
.decision-summary { padding: 12px 14px; color: #334155; background: #fef2f2; border: 1px solid #fecaca; border-left: 3px solid #dc2626; border-radius: 6px; line-height: 22px; }
.decision-summary--review { background: #fffbeb; border-left-color: #d97706; }
.violation-reason-label { display: block; margin-top: 5px; color: #b91c1c; font-size: 13px; font-weight: 750; line-height: 18px; }
.violation-reason { color: #7f1d1d; font-weight: 600; }
.decision-summary--review .violation-reason-label { color: #92400e; }
.decision-summary--review .violation-reason { color: #78350f; }
.finding-metrics { border-color: #e2e8f0; border-radius: 8px; }
.metric-item { padding: 12px 16px; color: #64748b; border-right-color: #e2e8f0; }
.metric-item strong { color: #0f172a; font-size: 26px; font-weight: 600; line-height: 1.05; font-variant-numeric: tabular-nums; }
.evidence-table-wrap, .evidence-record { border-color: #e2e8f0; border-radius: 9px; background: #fff; }
.evidence-table-head { padding: 10px 12px; color: #475569; background: #f8fafc; }
.evidence-table th, .evidence-table td { padding: 10px 12px; border-top-color: #e2e8f0; line-height: 20px; }
.evidence-table th { color: #64748b; background: #f8fafc; }
.evidence-value strong, .evidence-record__text { color: #334155; }
.evidence-record__source { color: #1d4ed8; font-size: 12px; }
.evidence-record__text { font-size: 14px; line-height: 22px; }
.evidence-excerpt, .original-text { color: #334155; line-height: 22px; }
/* Both collapsibles share one heading treatment: same size and weight.
   The blue is the original link colour - these read as expandable links,
   not as plain section headings. */
.policy-details, .logic-details { border-color: #e2e8f0; background: transparent; }
.policy-details > summary, .logic-details > summary { color: #1d4ed8; font-weight: 600; }
.logic-row__text > .logic-condition-status {
  display: inline-flex;
  align-items: center;
  width: fit-content;
  max-width: 100%;
  padding: 4px 10px;
  border-radius: 999px;
  color: #475569;
  background: #f1f5f9;
  font-size: 13px;
  line-height: 18px;
  font-weight: 650;
  overflow-wrap: anywhere;
}
.logic-row__text > .logic-condition-status--danger {
  color: #dc2626;
  background: #fee2e2;
}
.logic-row__text > .logic-condition-status--neutral {
  color: #475569;
  background: #f1f5f9;
}
.eligibility-atom__id--not-satisfied {
  color: #dc2626 !important;
  font-weight: 650;
}
.eligibility-atom__description > span,
.eligibility-atom__description > small {
  display: block;
}
.eligibility-atom__description > small {
  margin-top: 2px;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}
.condition-record-layout {
  grid-template-columns: minmax(340px, 42fr) minmax(0, 58fr) !important;
}
.condition-context-details {
  margin-top: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
  overflow: hidden;
}
.condition-context-details > summary {
  padding: 10px 12px;
  cursor: pointer;
  color: #0f172a;
  font-size: 13px;
  font-weight: 650;
  line-height: 20px;
}
.condition-context-details[open] > summary {
  border-bottom: 1px solid #e2e8f0;
}
.condition-context-details__body {
  display: grid;
  gap: 10px;
  padding: 11px 12px 12px;
}
.condition-context-item > span {
  display: block;
  color: #64748b;
  font-size: 12px;
  font-weight: 650;
  line-height: 18px;
}
.condition-context-item > p {
  margin: 3px 0 0;
  color: #334155;
  font-size: 13px;
  line-height: 20px;
  overflow-wrap: anywhere;
}
.condition-context-item--logic > p {
  color: #40556d;
}
@media (max-width: 1024px) { .grid-layout { grid-template-columns: minmax(0, 1fr) !important; height: auto !important; } .condition-record-layout { grid-template-columns: minmax(0, 1fr) !important; } }
@media (max-width: 640px) { .page-title { font-size: 24px; } .title-row { align-items: flex-start; flex-wrap: wrap; gap: 12px; } .sub-info { flex-wrap: wrap; } .panel-header { padding: 12px 14px; } .condition-panel__body, .evidence-content { padding: 14px; } }
@media (prefers-reduced-motion: reduce) { .violation-card { transition: none; } }
@media (max-width: 768px) {
  .page-title { font-size: 24px; }
  .title-row { align-items: flex-start; flex-wrap: wrap; gap: 12px; }
  .sub-info { flex-wrap: wrap; }
  .panel-header { padding: 12px 14px; }
  .condition-panel__body, .evidence-content { padding: 14px; }
  .metric-item { flex: 1 1 50%; border-right: 0; }
  .finding-header { flex-wrap: wrap; }
}
</style>
