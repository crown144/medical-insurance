<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import type { RuleGenerateResult } from '#/api/rule';

import {
  Archive, BookOpenText, CodeXml, Database, GitBranch,
  PencilLine, Play, RotateCw, Save,
  Trash2, TriangleAlert, Workflow,
} from '@vben/icons';
import { ElMessage, ElMessageBox } from 'element-plus';

import {
  generateRuleApi,
  getSavedCompilation,
  deleteRule,
  requestRuleRevision,
  recompileRuleDraft,
  getRuleList,
  updateRule,
  validateRuleCodeApi,
} from '#/api/rule';
import {
  getRuleDescriptionEnglish,
  getRuleNameEnglish,
  getRuleTypeLabel,
} from '#/config/rule-type';

import type { MedicalKnowledgeEntry } from './medical-knowledge';
import {
  resolveConstraintRelation,
  resolveExecutionExplanations,
} from './intermediate-explanations';
import { resolveMedicalKnowledge } from './medical-knowledge';

type RuleListItem = {
  id: number | string;
  ruleId: string;
  drugName: string;
  drugNameEnglish?: string;
  type: string;
  description: string;
  descriptionEnglish?: string;
  enabled: boolean;
  ruleCode: string;
  logicExpression?: string;
};

type EvidenceSource = {
  data_source?: string;
  field?: string;
  path: string;
};

const SOURCE_LABELS: Record<string, string> = {
  入院记录: 'Admission Record',
  首次病程记录: 'First Progress Note',
  诊断: 'Diagnosis Records',
  医保信息: 'Insurance Information',
  用药信息: 'Medication Records',
  收费报告: 'Charge Records',
};

const route = useRoute();
const router = useRouter();

const returnToTaskExecution = () => {
  void router.push('/task/case-audit');
};

const FIELD_LABELS: Record<string, string> = {
  现病史: 'History of Present Illness',
  既往史: 'Medical History',
  文档内容: 'Document Content',
  初步诊断: 'Initial Diagnosis',
  更正诊断: 'Revised Diagnosis',
  病例特点: 'Case Characteristics',
  诊断依据: 'Diagnostic Basis',
  诊断名称: 'Diagnosis Name',
  ICD编码: 'ICD Code',
  ICD10编码: 'ICD-10 Code',
  ICD10名称: 'ICD-10 Diagnosis Name',
  年龄: 'Age',
  药品名: 'Medication Name',
  药品通用名: 'Generic Drug Name',
  药品国家编码: 'National Medication Code',
  药品收费时间: 'Medication Charge Time',
  收费项目名称: 'Charge Item Name',
  收费日期: 'Charge Date',
  项目单价: 'Unit Price',
  项目数量: 'Quantity',
  项目费用: 'Charge Amount',
};

const loading = ref(false);
const compiling = ref(false);
const saving = ref(false);
const deleting = ref(false);
const compiledReady = ref(false);
const codeEditorVisible = ref(false);
const codeDraft = ref('');
const codeRequiresValidation = ref(false);
const list = ref<RuleListItem[]>([]);
const total = ref(0);
const currentPage = ref(1);
const pageSize = ref(10);
const selectedRuleId = ref<number | string | null>(null);
const generatedCode = ref('');
const compilationResult = ref<RuleGenerateResult | null>(null);
const compilationSource = ref<'saved' | 'new' | null>(null);
const sourceDialogVisible = ref(false);
const selectedBinding = ref<Record<string, any> | null>(null);
const knowledgeDialogVisible = ref(false);
const selectedKnowledge = ref<MedicalKnowledgeEntry[]>([]);
const intermediateVisible = ref(false);

// The default view prioritizes the rule's readable Python logic.  As soon as
// an engineer edits source, show the exact edited executable source instead.
const displayedCode = computed(() => {
  const readable = compilationResult.value?.readable_python?.trim();
  return !codeRequiresValidation.value && readable ? readable : generatedCode.value;
});

const modified = ref(false);
const revisionVisible = ref(false);
const revising = ref(false);
const revisionFeedback = ref('');
const revisionError = ref('');
const revisionProposal = ref<any>(null);
const workingDraft = ref<any>(null);
const previousCompilation = ref<RuleGenerateResult | null>(null);
let selectionEpoch = 0;
let revisionRequestId = 0;
const sessions = new Map<string, any>();
const compileMode = ref<'single' | 'batch'>('single');
const allRules = ref<RuleListItem[]>([]);
const batchSelection = ref<Array<number | string>>([]);
const batchRows = ref<Array<{ rule: RuleListItem; status: string; validation: string; error: string; result?: RuleGenerateResult }>>([]);
const batchBusy = ref(false);
const batchDetail = ref(false);
const detailValidation = ref('Not validated');
/**
 * Rule categories are shown as chips in the rule list. The tone separates
 * the "usage" categories from the "billing" ones so a glance at the list
 * tells the two families apart without reading every label.
 */
const RULE_TYPE_TONE: Record<string, string> = {
  超限定用药: 'restricted',
  超频次收费: 'frequency',
  超标准收费: 'charge',
  重复收费: 'duplicate',
  耗材超限定: 'consumable',
  过度医疗: 'overuse',
  其他: 'neutral',
};
function ruleTypeTone(type?: null | string) {
  if (!type) return 'neutral';
  return RULE_TYPE_TONE[type] || 'neutral';
}
const PAGE_SIZE_OPTIONS = [10, 20, 50, 100];
const handlePageSizeChange = () => {
  currentPage.value = 1;
  void fetchData();
};
const batchSelectedRules = computed(() => allRules.value.filter((item) => batchSelection.value.includes(item.id)));
const batchProcessed = computed(() => batchRows.value.filter((row) => ['Compiled', 'Failed', 'Needs revision'].includes(row.status)).length);
const batchCompiled = computed(() => batchRows.value.filter((row) => row.status === 'Compiled').length);
const batchFailed = computed(() => batchRows.value.filter((row) => row.status === 'Failed').length);
const toggleBatchRule = (id: number | string) => {
  batchSelection.value = batchSelection.value.includes(id) ? batchSelection.value.filter((item) => item !== id) : [...batchSelection.value, id];
};
const selectVisibleRules = () => {
  const ids = list.value.map((item) => item.id);
  const allSelected = ids.every((id) => batchSelection.value.includes(id));
  batchSelection.value = allSelected ? batchSelection.value.filter((id) => !ids.includes(id)) : [...new Set([...batchSelection.value, ...ids])];
};
const compileBatchRows = async (rows: typeof batchRows.value) => {
  batchBusy.value = true;
  for (const row of rows) { row.status = 'Pending'; row.error = ''; row.validation = 'Not validated'; row.result = undefined; }
  let next = 0;
  const worker = async () => {
    while (next < rows.length) {
      const row = rows[next++]!;
      row.status = 'Compiling';
      try {
        const result = await generateRuleApi(row.rule.id);
        if (!result?.generated_code?.trim() || result.validation?.valid === false || result.binding_validation?.valid === false) {
          throw new Error(result?.validation?.errors?.join('; ') || result?.binding_validation?.errors?.join('; ') || 'Compilation requires revision.');
        }
        row.result = result; row.status = 'Compiled';
      } catch (error) { row.status = 'Failed'; row.error = getErrorMessage(error, 'Compilation failed.'); }
    }
  };
  try { await Promise.all([worker(), worker()]); } finally { batchBusy.value = false; }
};
const startBatch = () => {
  batchRows.value = batchSelectedRules.value.map((rule) => ({ rule, status: 'Pending', validation: 'Not validated', error: '' }));
  void compileBatchRows(batchRows.value);
};
const retryFailed = () => void compileBatchRows(batchRows.value.filter((row) => row.status === 'Failed'));
const retryRow = (row: typeof batchRows.value[number]) => void compileBatchRows([row]);
const validateBatch = async () => {
  batchBusy.value = true;
  try { for (const row of batchRows.value.filter((item) => item.status === 'Compiled' && item.result)) {
    try { const result = await validateRuleCodeApi(row.result!.generated_code); row.validation = result?.valid ? 'Valid' : 'Invalid'; row.error = result?.errors?.join('; ') || ''; }
    catch (error) { row.validation = 'Failed'; row.error = getErrorMessage(error, 'Validation failed.'); }
  } } finally { batchBusy.value = false; }
};
const saveBatch = async () => {
  const rows = batchRows.value.filter((row) => row.status === 'Compiled' && row.result);
  try { await ElMessageBox.confirm(`Save ${rows.length} compiled rules to the rule library?`, 'Save Compiled', { type: 'warning' }); } catch { return; }
  batchBusy.value = true;
  try { for (const row of rows) {
    try { await updateRule(row.rule.id, { drug_name: row.rule.drugName, ruleId: row.rule.ruleId, type: row.rule.type, description: row.rule.description, logicExpression: row.result!.logical_expression, enabled: true, rule_code: row.result!.generated_code }, { compileScope: true }); row.rule.ruleCode = row.result!.generated_code; row.error = ''; }
    catch (error) { row.error = getErrorMessage(error, 'Save failed.'); }
  } } finally { batchBusy.value = false; }
};
const viewBatchDetail = (row: typeof batchRows.value[number]) => {
  if (!row.result) return;
  rememberSession();
  if (!list.value.some((item) => item.id === row.rule.id)) list.value = [row.rule, ...list.value];
  selectedRuleId.value = row.rule.id; resetCompileState();
  detailValidation.value = row.validation;
  const session = sessions.get(String(row.rule.id));
  if (row.status === 'Needs revision' && session) {
      compilationResult.value = session.result; generatedCode.value = session.code;
    workingDraft.value = session.draft; previousCompilation.value = session.previous;
    modified.value = session.modified; compiledReady.value = session.ready; codeRequiresValidation.value = Boolean(session.codeRequiresValidation);
  } else {
      compilationResult.value = clone(row.result);
      generatedCode.value = row.result.generated_python || row.result.generated_code;
    workingDraft.value = draftFromResult(row.result); previousCompilation.value = clone(row.result); compiledReady.value = true;
  }
  compileMode.value = 'single'; batchDetail.value = true;
};
const backToBatch = () => {
  const row = batchRows.value.find((item) => item.rule.id === selectedRuleId.value);
  if (row && compilationResult.value) {
    row.result = clone(compilationResult.value);
    row.status = modified.value ? 'Needs revision' : 'Compiled';
    row.validation = modified.value ? 'Not validated' : detailValidation.value;
  }
  rememberSession(); batchDetail.value = false; compileMode.value = 'batch';
};
const changeCompileMode = () => {
  if (batchDetail.value && compileMode.value === 'batch') backToBatch();
  else batchDetail.value = false;
  currentPage.value = 1;
  void fetchData();
};
const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value));
const draftFromResult = (result: RuleGenerateResult) => {
  const plan = result.compiled_plan;
  return plan ? { irr: result.irr, atomic_constraints: result.atomic_constraints,
    logic_tree: plan.logic, applicability_binding: plan.applicability,
    constraint_bindings: plan.constraints } : null;
};
const logicText = (node: any): string => typeof node === 'string' ? node :
  Object.entries(node || {}).map(([op, children]) => op === 'not'
    ? `NOT (${logicText((children as any[])[0])})`
    : `(${(children as any[]).map(logicText).join(` ${op.toUpperCase()} `)})`).join('');
const rememberSession = () => {
  if (selectedRuleId.value !== null) sessions.set(String(selectedRuleId.value), clone({
    result: compilationResult.value, code: generatedCode.value, draft: workingDraft.value,
    previous: previousCompilation.value, modified: modified.value, ready: compiledReady.value,
    codeRequiresValidation: codeRequiresValidation.value,
  }));
};
const loadSaved = async (rule: RuleListItem, epoch: number) => {
  if (!hasCode(rule.ruleCode)) return;
  try {
    const result = await getSavedCompilation(rule.id);
    if (epoch !== selectionEpoch || !result) return;
      compilationResult.value = result;
      generatedCode.value = result.generated_python || result.generated_code;
    compilationSource.value = 'saved';
    workingDraft.value = draftFromResult(result); previousCompilation.value = clone(result);
    compiledReady.value = true;
    codeRequiresValidation.value = false;
  } catch {
    if (epoch === selectionEpoch) ElMessage.warning('The saved compilation could not be loaded. You can compile the rule again.');
  }
};
const openRevision = () => {
  revisionRequestId++;
  revisionFeedback.value = ''; revisionError.value = ''; revisionProposal.value = null; revisionVisible.value = true;
};
const submitRevision = async () => {
  const rule = selectedRule.value;
  if (!rule || !workingDraft.value || !revisionFeedback.value.trim()) return;
  const epoch = selectionEpoch;
  const requestId = ++revisionRequestId;
  revising.value = true; revisionError.value = ''; revisionProposal.value = null;
  try {
    const proposal = await requestRuleRevision(rule.id, clone(workingDraft.value), revisionFeedback.value.trim());
    if (epoch === selectionEpoch && requestId === revisionRequestId && revisionVisible.value) {
      if (!proposal?.changes?.length || !proposal.draft) {
        revisionError.value = 'No validated changes were proposed. Please clarify your request.';
        return;
      }
      revisionProposal.value = proposal;
      applyRevision();
      ElMessage.success('Revision applied. Recompile to update the executable program.');
    }
  } catch (error: any) {
    if (epoch === selectionEpoch && requestId === revisionRequestId) {
      revisionError.value = error?.response?.data?.error || error?.response?.data?.message ||
        error?.message || 'Revision request failed. Your draft was preserved.';
    }
  } finally { if (requestId === revisionRequestId) revising.value = false; }
};
const applyRevision = () => {
  if (!revisionProposal.value?.changes?.length || !compilationResult.value) return;
  const draft = clone(revisionProposal.value.draft);
  workingDraft.value = draft;
  compilationResult.value = { ...compilationResult.value, ...draft,
    logical_expression: logicText(draft.logic_tree),
    execution_bindings: [{ ...draft.applicability_binding, atomic_constraint_id: 'Applicability', role: 'applicability' },
      ...draft.constraint_bindings.map((item: any) => ({ ...item, role: 'condition' }))] };
  modified.value = true; compiledReady.value = false; revisionVisible.value = false;
  selectionEpoch++;
  rememberSession();
};
const discardChanges = () => {
  if (!previousCompilation.value) return;
  const result = clone(previousCompilation.value);
    compilationResult.value = result;
    generatedCode.value = result.generated_python || result.generated_code;
  workingDraft.value = draftFromResult(result); modified.value = false; compiledReady.value = true; codeRequiresValidation.value = false;
  selectionEpoch++; rememberSession();
};

const hasCode = (value?: null | string) => Boolean((value || '').trim());

const selectedRule = computed(() => {
  return list.value.find((item) => item.id === selectedRuleId.value) || null;
});

const canCompile = computed(() => {
  return Boolean(selectedRule.value && selectedRule.value.description.trim());
});

const canSave = computed(() => {
  return Boolean(
    selectedRule.value &&
      compiledReady.value &&
      generatedCode.value.trim() &&
      !saving.value && !compiling.value && !modified.value && !codeEditorVisible.value,
  );
});

const resetCompileState = () => {
  selectionEpoch++;
  compilationSource.value = null;
  modified.value = false; revisionVisible.value = false; revising.value = false;
  revisionProposal.value = null; workingDraft.value = null; previousCompilation.value = null;
  compiling.value = false;
  generatedCode.value = '';
  compilationResult.value = null;
  sourceDialogVisible.value = false;
  selectedBinding.value = null;
  knowledgeDialogVisible.value = false;
  selectedKnowledge.value = [];
  intermediateVisible.value = false;
  compiledReady.value = false;
  codeEditorVisible.value = false;
  codeDraft.value = '';
  codeRequiresValidation.value = false;
};

const displayIrr = computed(() => {
  if (!selectedRule.value) return null;
  return {
    ruleCategory: getRuleTypeLabel(selectedRule.value.type) || 'Translation unavailable',
    ruleCategoryTone: ruleTypeTone(selectedRule.value.type),
    constraintObject:
      getRuleNameEnglish(selectedRule.value.drugName) ||
      selectedRule.value.drugNameEnglish ||
      'Translation unavailable',
    constraintCondition:
      selectedRule.value.descriptionEnglish ||
      getRuleDescriptionEnglish(selectedRule.value.description) ||
      'Translation unavailable',
  };
});

const constraintBindings = computed(() => {
  const atomicConstraints = compilationResult.value?.atomic_constraints || [];
  const bindings = compilationResult.value?.execution_bindings || [];
  const applicability = compilationResult.value?.applicability_binding;
  const bindingByAtomicId = new Map(
    bindings.map((binding) => [binding.atomic_constraint_id, binding]),
  );
  const rows: Array<Record<string, any>> = atomicConstraints.map((constraint) => ({
    ...constraint,
    ...(bindingByAtomicId.get(constraint.id) || {}),
  }));
  if (applicability) {
    rows.unshift({
      id: 'Applies when',
      normalized_constraint: `The current item matches ${displayIrr.value?.constraintObject || 'the constraint object'}.`,
      ...applicability,
    });
  }
  return rows;
});

const constraintRelation = computed(() =>
  resolveConstraintRelation(
    `${selectedRule.value?.drugName || ''} ${displayIrr.value?.constraintObject || ''}`,
    compilationResult.value?.atomic_constraints || [],
  ),
);

const executionExplanations = computed(() =>
  resolveExecutionExplanations(
    constraintBindings.value.filter((row) => row.id !== 'Applies when'),
  ),
);

const evidenceSources = (row: Record<string, any>): EvidenceSource[] => {
  if (!Array.isArray(row.evidence_sources)) return [];
  return row.evidence_sources.filter(
    (source: any): source is EvidenceSource =>
      source && typeof source.path === 'string' && Boolean(source.path.trim()),
  );
};

const physicalSource = (source: EvidenceSource) =>
  source.data_source || source.path.split('.').slice(0, -1).join('.');

const physicalField = (source: EvidenceSource) =>
  source.field || source.path.split('.').at(-1) || '';

const sourceLabel = (value: string) =>
  SOURCE_LABELS[value] || (/^[\x00-\x7F]+$/.test(value) && value ? value : 'Untranslated source');

const fieldLabel = (value: string) =>
  FIELD_LABELS[value] || (/^[\x00-\x7F]+$/.test(value) ? value : 'Original field');

const sourceNames = (row: Record<string, any>) => {
  const groups = [...new Set(evidenceSources(row).map(physicalSource).filter(Boolean))];
  if (!groups.length) return [sourceLabel(row.data_source || '')];
  return groups.map(sourceLabel);
};

const englishSourcePath = (source: EvidenceSource) =>
  `${sourceLabel(physicalSource(source))} · ${fieldLabel(physicalField(source))}`;

const sourceGroups = computed(() => {
  const groups = new Map<string, EvidenceSource[]>();
  for (const source of selectedBinding.value ? evidenceSources(selectedBinding.value) : []) {
    const name = physicalSource(source);
    groups.set(name, [...(groups.get(name) || []), source]);
  }
  return [...groups].map(([name, sources]) => ({ name, sources }));
});

const openSourceDialog = (row: Record<string, any>) => {
  selectedBinding.value = row;
  sourceDialogVisible.value = true;
};

const medicalKnowledgeFor = (row: Record<string, any>) =>
  resolveMedicalKnowledge(
    row,
    selectedRule.value?.drugName || '',
    selectedRule.value?.drugNameEnglish || displayIrr.value?.constraintObject || '',
  );

const hasMedicalKnowledge = computed(() =>
  constraintBindings.value.some((row) => medicalKnowledgeFor(row).length > 0),
);

const openKnowledgeDialog = (
  row: Record<string, any>,
  entry?: MedicalKnowledgeEntry,
) => {
  selectedKnowledge.value = entry ? [entry] : medicalKnowledgeFor(row);
  knowledgeDialogVisible.value = selectedKnowledge.value.length > 0;
};

const getErrorMessage = (error: any, fallback: string) => {
  const data = error?.response?.data;
  if (typeof data === 'string') {
    if (data.includes('504 Gateway Time-out')) {
      return 'Rule compilation timed out. Please try again later or shorten the rule description.';
    }
    return data.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim() || fallback;
  }
  return (
    data?.message ||
    data?.detail ||
    data?.error ||
    data?.result?.error ||
    error?.message ||
    fallback
  );
};

const normalizeList = (rawList: any[]) => {
  return rawList.map((item) => ({
    id: item.id,
    ruleId: item.ruleId || item.rule_id || `R-${item.id}`,
    drugName: item.drugName || item.drug_name || '',
    drugNameEnglish: item.drugNameEnglish || item.drug_name_english || '',
    type: item.type || '',
    description: item.description || '',
    descriptionEnglish: item.descriptionEnglish || item.description_english || '',
    enabled: Boolean(item.enabled),
    ruleCode: item.rule_code || item.ruleCode || '',
    logicExpression: item.logicExpression || item.logic_expression || '',
  })) as RuleListItem[];
};

const ruleNameDisplay = (item: RuleListItem) =>
  getRuleNameEnglish(item.drugName) ||
  getRuleNameEnglish(item.drugNameEnglish) ||
  item.drugNameEnglish ||
  'Translation unavailable';

const openedFromFeedback = computed(() => Boolean(route.query.feedbackId));

const selectRequestedRule = () => {
  const requestedId = String(route.query.ruleId || '');
  if (!requestedId || compileMode.value === 'batch') return;
  const requestedRule = allRules.value.find((item) => String(item.id) === requestedId);
  if (!requestedRule) return;
  const page = Math.floor(allRules.value.findIndex((item) => item.id === requestedRule.id) / pageSize.value) + 1;
  if (page !== currentPage.value) {
    currentPage.value = page;
    const start = (page - 1) * pageSize.value;
    list.value = allRules.value.slice(start, start + pageSize.value);
  }
  if (selectedRuleId.value !== requestedRule.id) {
    selectedRuleId.value = requestedRule.id;
    resetCompileState();
  }
};

const fetchData = async () => {
  rememberSession();
  loading.value = true;
  try {
    const res = await getRuleList({
      compile: true,
      paginate: false,
      ordering: 'id',
    });
    const rawList = res?.results || (Array.isArray(res) ? res : []);
    allRules.value = normalizeList(rawList);
    const demoList = allRules.value;
    total.value = demoList.length;
    const start = (currentPage.value - 1) * pageSize.value;
    list.value = demoList.slice(start, start + pageSize.value);

    if (list.value.length === 0) {
      if (compileMode.value === 'batch') return;
      selectedRuleId.value = null;
      resetCompileState();
      return;
    }

    if (compileMode.value === 'batch') return;
    selectRequestedRule();
    if (selectedRuleId.value !== null && !list.value.some((item) => item.id === selectedRuleId.value)) {
      selectedRuleId.value = null;
      resetCompileState();
    }
  } catch (error) {
    console.error(error);
    ElMessage.error('Failed to load the rule list');
  } finally {
    loading.value = false;
  }
};

const handleSelectRule = (rule: RuleListItem) => {
  if (batchDetail.value && rule.id !== selectedRuleId.value) { backToBatch(); compileMode.value = 'single'; }
  rememberSession();
  selectedRuleId.value = rule.id;
  resetCompileState();
};

const handleCompile = async () => {
  if (!selectedRule.value) {
    ElMessage.warning('Please select a rule first');
    return;
  }
  if (!selectedRule.value.description.trim()) {
    ElMessage.warning('The selected rule has no description and cannot be compiled');
    return;
  }

  const ruleId = selectedRule.value.id;
  const epoch = ++selectionEpoch;
  compiling.value = true;
  try {
    const result = modified.value && workingDraft.value
      ? await recompileRuleDraft(ruleId, clone(workingDraft.value)) : await generateRuleApi(ruleId);
    if (epoch !== selectionEpoch) return;
    const nextCode = result?.generated_python || result?.generated_code || '';
    if (!nextCode.trim()) {
      const validationError = result?.validation?.errors?.join('; ');
      ElMessage.error(validationError || 'The compilation result is empty');
      return;
    }
    compilationResult.value = result;
    compilationSource.value = 'new';
    generatedCode.value = nextCode;
    workingDraft.value = draftFromResult(result); previousCompilation.value = clone(result);
    modified.value = false; compiledReady.value = true; codeRequiresValidation.value = false; rememberSession();
    if (batchDetail.value) detailValidation.value = 'Not validated';
    ElMessage.success('Rule compiled successfully');
  } catch (error) {
    console.error(error);
    if (epoch === selectionEpoch) ElMessage.error((error as any)?.response?.data?.error || getErrorMessage(error, 'Rule compilation failed. Your draft was preserved.'));
  } finally {
    if (epoch === selectionEpoch) compiling.value = false;
  }
};

const openCodeEditor = () => {
  if (!generatedCode.value.trim()) return;
  codeDraft.value = generatedCode.value;
  codeEditorVisible.value = true;
};

const applyCodeEdit = () => {
  const nextCode = codeDraft.value.trim();
  if (!nextCode) {
    ElMessage.warning('Executable code cannot be empty.');
    return;
  }
  generatedCode.value = nextCode;
  if (compilationResult.value) {
    // The readable view was derived from the previous plan.  Once source is
    // edited, retain the exact edited Python rather than showing stale logic.
    compilationResult.value = {
      ...compilationResult.value,
      generated_code: nextCode,
      generated_python: nextCode,
      readable_python: '',
    };
  }
  compiledReady.value = true;
  codeRequiresValidation.value = true;
  codeEditorVisible.value = false;
  rememberSession();
  ElMessage.info('Code updated. It will be validated automatically when saved.');
};

const handleSave = async () => {
  if (!selectedRule.value) {
    ElMessage.warning('Please select a rule first');
    return;
  }
  if (modified.value || !compiledReady.value || !generatedCode.value.trim()) {
    ElMessage.warning('Please complete compilation first');
    return;
  }

  const rule = selectedRule.value;
  const code = generatedCode.value;
  saving.value = true;
  try {
    if (codeRequiresValidation.value) {
      const validation = await validateRuleCodeApi(code);
      const valid = Boolean(validation?.valid);
      if (batchDetail.value) detailValidation.value = valid ? 'Valid' : 'Invalid';
      if (!valid) {
        await ElMessageBox.alert(
          validation?.errors?.join('\n') || 'Program validation failed.',
          'Program Validation',
          { confirmButtonText: 'OK', type: 'error' },
        );
        return;
      }
      codeRequiresValidation.value = false;
      rememberSession();
    }
    await updateRule(
      rule.id,
      {
        drug_name: selectedRule.value.drugName,
        ruleId: selectedRule.value.ruleId,
        type: selectedRule.value.type,
        description: selectedRule.value.description,
        logicExpression:
          compilationResult.value?.logical_expression ||
          selectedRule.value.logicExpression ||
          '',
        enabled: true,
        rule_code: generatedCode.value,
      },
      { compileScope: true },
    );
    ElMessage.success('Rule library updated');
    rule.ruleCode = code;
    rule.enabled = true;
  } catch (error: any) {
    console.error(error);
    const message =
      error?.response?.data?.enabled?.[0] ||
      error?.response?.data?.enabled ||
      error?.response?.data?.detail ||
      'Failed to update the rule library';
    ElMessage.error(message);
  } finally {
    saving.value = false;
  }
};

const handleDelete = async () => {
  const rule = selectedRule.value;
  if (!rule || deleting.value) return;

  const name = ruleNameDisplay(rule);
  try {
    await ElMessageBox.confirm(
      `Delete “${name}” from the rule database? This action cannot be undone.`,
      'Delete Rule',
      {
        type: 'warning',
        confirmButtonText: 'Delete Rule',
        cancelButtonText: 'Cancel',
        confirmButtonClass: 'el-button--danger',
      },
    );
  } catch {
    return;
  }

  const ruleId = rule.id;
  deleting.value = true;
  try {
    await deleteRule(ruleId);
    sessions.delete(String(ruleId));
    batchSelection.value = batchSelection.value.filter((id) => id !== ruleId);
    batchRows.value = batchRows.value.filter((row) => row.rule.id !== ruleId);
    selectedRuleId.value = null;
    resetCompileState();
    currentPage.value = Math.max(
      1,
      Math.min(currentPage.value, Math.ceil(Math.max(total.value - 1, 0) / pageSize.value) || 1),
    );
    await fetchData();
    ElMessage.success(`“${name}” was deleted from the rule database.`);
  } catch (error) {
    ElMessage.error(getErrorMessage(error, 'Failed to delete the rule from the database.'));
  } finally {
    deleting.value = false;
  }
};

const requestedBatchRuleIds = () => {
  const raw = route.query.ruleIds;
  const values = Array.isArray(raw) ? raw : [raw];
  return values
    .flatMap((value) => String(value || '').split(','))
    .map((value) => value.trim())
    .filter(Boolean);
};

const initializeCompilePage = async () => {
  const requestedIds = requestedBatchRuleIds();
  if (String(route.query.mode || '') === 'batch' || requestedIds.length) {
    compileMode.value = 'batch';
  }
  await fetchData();
  if (compileMode.value !== 'batch' || !requestedIds.length) return;

  const requested = new Set(requestedIds);
  batchSelection.value = allRules.value
    .filter((rule) => requested.has(String(rule.id)) || requested.has(String(rule.ruleId)))
    .map((rule) => rule.id);
  if (batchSelection.value.length) startBatch();
};

onMounted(() => {
  void initializeCompilePage();
});
</script>

<template>
  <div class="compile-page">
    <header class="page-title">
      <span class="page-title__icon" aria-hidden="true"><Workflow :size="24" :stroke-width="1.75" /></span>
      <div class="page-title__copy">
        <h1 class="title-main">Rule Compilation</h1>
        <p class="title-sub">Turn policy constraints into inspectable execution logic.</p>
      </div>
    </header>

    <el-alert
      v-if="openedFromFeedback"
      class="feedback-context"
      type="info"
      :closable="false"
      show-icon
      title="Opened from Rule Feedback"
      description="Review the clinician's observation, revise the structured rule if needed, then recompile and save the executable rule."
    />

    <div class="compile-mode-row">
      <el-radio-group v-model="compileMode" class="compile-mode" @change="changeCompileMode">
        <el-radio-button value="single">Single Rule</el-radio-button>
        <el-radio-button value="batch">Batch Compilation</el-radio-button>
      </el-radio-group>
      <div class="compile-mode-row__actions">
        <el-button class="return-task-button" type="primary" @click="returnToTaskExecution">Return to Task Execution</el-button>
        <el-button v-if="compileMode === 'single' && batchDetail" link type="primary" class="compile-mode-row__back" @click="backToBatch">← Back to Batch Results</el-button>
      </div>
    </div>
    <div class="compile-layout">
      <el-card class="left-panel" shadow="never">
        <template #header>
          <div class="panel-header">
            <span class="panel-header__label"><BookOpenText :size="18" :stroke-width="1.75" aria-hidden="true" />Rule Library</span>
            <el-button link type="primary" @click="fetchData"><RotateCw :size="16" aria-hidden="true" />Refresh</el-button>
          </div>
        </template>

        <div v-if="compileMode === 'batch'" class="batch-selection">
          <el-button link type="primary" :disabled="!list.length" @click="selectVisibleRules">{{ list.length && list.every((item) => batchSelection.includes(item.id)) ? 'Deselect All' : 'Select All' }}</el-button>
          <span>{{ batchSelection.length }} selected</span>
        </div>

        <div v-loading="loading" class="rule-list">
          <div
            v-for="(item, index) in list"
            :key="item.id"
            class="rule-item"
            :class="{ active: compileMode === 'single' ? item.id === selectedRuleId : batchSelection.includes(item.id) }"
            @click="compileMode === 'single' ? handleSelectRule(item) : toggleBatchRule(item.id)"
          >
            <div class="rule-item__top">
              <el-checkbox v-if="compileMode === 'batch'" :model-value="batchSelection.includes(item.id)" @click.stop @change="toggleBatchRule(item.id)" />
              <span class="rule-number">{{ (currentPage - 1) * pageSize + index + 1 }}.</span>
              <span class="rule-name">{{ ruleNameDisplay(item) }}</span>
            </div>
            <div class="rule-item__meta">
              <span class="rule-type" :class="`rule-type--${ruleTypeTone(item.type)}`">{{ getRuleTypeLabel(item.type) || 'Translation unavailable' }}</span>
            </div>
          </div>
          <el-empty
            v-if="!loading && list.length === 0"
            description="No rules available"
          />
        </div>

        <div class="pager">
          <div class="pager__meta">
            <span class="pager__count"><b>{{ total }}</b> rule{{ total === 1 ? '' : 's' }}</span>
            <label class="pager__size">
              <span>Show</span>
              <el-select v-model="pageSize" size="small" @change="handlePageSizeChange">
                <el-option v-for="size in PAGE_SIZE_OPTIONS" :key="size" :label="`${size} / page`" :value="size" />
              </el-select>
            </label>
          </div>
          <el-pagination
            v-model:current-page="currentPage"
            :total="total"
            :page-size="pageSize"
            :pager-count="5"
            layout="prev, pager, next"
            small
            background
            @current-change="fetchData"
          />
        </div>
      </el-card>

      <el-card class="right-panel" shadow="never">
        <template v-if="compileMode === 'batch'" #header>
          <div class="panel-header">
            <span>Batch Compilation Workspace</span>
          </div>
        </template>

        <template v-if="compileMode === 'batch'">
          <section class="pipeline-section">
            <div class="section-title">{{ batchSelection.length }} Rules Selected</div>
            <div class="toolbar">
              <el-button type="primary" :disabled="!batchSelection.length || batchBusy" @click="startBatch">Compile Selected</el-button>
              <el-button :disabled="!batchCompiled || batchBusy" @click="validateBatch">Validate All</el-button>
              <el-button :disabled="!batchCompiled || batchBusy" @click="saveBatch">Save Compiled</el-button>
              <el-button :disabled="!batchFailed || batchBusy" @click="retryFailed">Retry Failed</el-button>
            </div>
          </section>
          <section class="pipeline-section">
            <div class="compilation-progress-layout">
              <div class="section-title">Compilation Progress</div>
              <div class="batch-metrics"><span><small>Total Rules</small><strong>{{ batchRows.length }}</strong></span><span><small>Compiled</small><strong>{{ batchCompiled }}</strong></span><span><small>Failed</small><strong>{{ batchFailed }}</strong></span><span><small>Processed</small><strong>{{ batchProcessed }} / {{ batchRows.length }}</strong></span></div>
              <el-progress class="compilation-progress-bar" :percentage="batchRows.length ? Math.round(batchProcessed * 100 / batchRows.length) : 0" />
            </div>
          </section>
          <section class="pipeline-section">
            <div class="section-title">Compilation Results</div>
            <el-table class="batch-results-table" :data="batchRows" empty-text="Select rules and click Compile Selected to begin.">
              <el-table-column label="Rule Name" min-width="150"><template #default="scope">{{ ruleNameDisplay(scope.row.rule) }}</template></el-table-column>
              <el-table-column label="Category" min-width="150"><template #default="scope"><span class="rule-type" :class="`rule-type--${ruleTypeTone(scope.row.rule.type)}`">{{ getRuleTypeLabel(scope.row.rule.type) || scope.row.rule.type }}</span></template></el-table-column>
              <el-table-column label="Compilation Status" min-width="140"><template #default="scope"><el-tag :type="scope.row.status === 'Compiled' ? 'success' : scope.row.status === 'Failed' ? 'danger' : 'info'">{{ scope.row.status }}</el-tag><div v-if="scope.row.error" class="batch-error">{{ scope.row.error }}</div></template></el-table-column>
              <el-table-column prop="validation" label="Validation Status" min-width="120" />
              <el-table-column label="Actions" width="120"><template #default="scope"><el-button v-if="scope.row.status === 'Compiled' || scope.row.status === 'Needs revision'" link type="primary" @click="viewBatchDetail(scope.row)">View Details</el-button><el-button v-else-if="scope.row.status === 'Failed'" link type="primary" :disabled="batchBusy" @click="retryRow(scope.row)">Retry</el-button></template></el-table-column>
            </el-table>
          </section>
        </template>
        <template v-else-if="selectedRule">
          <section class="pipeline-section">
            <div class="section-heading">
              <div class="irr-rule-name">{{ ruleNameDisplay(selectedRule) }}</div>
              <el-tag :type="modified ? 'warning' : 'primary'">
                {{
                  modified ? 'Modified · Recompile required'
                    : compilationResult ? (compilationSource === 'saved' ? 'Saved Compilation' : 'Compiled · Unsaved')
                    : hasCode(selectedRule.ruleCode) ? 'Saved Compilation Available' : 'Not Compiled'
                }}
              </el-tag>
            </div>
            <div class="irr-summary">
              <div class="irr-field irr-field--condition">
                <span class="label">Constraint Condition</span>
                <div class="description-box">{{ displayIrr?.constraintCondition }}</div>
              </div>
            </div>
          </section>

          <div v-if="modified" class="revision-status revision-status--modified"><TriangleAlert :size="16" aria-hidden="true" />Modified · Recompile required <el-button link type="primary" @click="discardChanges">Discard changes</el-button></div>
          <div v-else-if="codeRequiresValidation" class="revision-status revision-status--modified"><TriangleAlert :size="16" aria-hidden="true" />Code edited · Validation will run when saved</div>
          <div class="toolbar">
            <div class="toolbar__primary"><el-button
              type="primary"
              :disabled="!canCompile"
              :loading="compiling"
              @click="handleCompile"
            >
              <RotateCw v-if="modified && !compiling" :size="16" aria-hidden="true" /><Play v-else-if="!compiling" :size="16" aria-hidden="true" />{{ modified ? 'Recompile' : 'Compile' }}
            </el-button>
            <el-button
              type="success"
              :disabled="!canSave"
              :loading="saving"
              @click="handleSave"
            >
              <Save :size="16" aria-hidden="true" />Save
            </el-button>
            <el-button v-if="hasCode(selectedRule.ruleCode) && !batchDetail" :disabled="compiling || modified" @click="loadSaved(selectedRule, ++selectionEpoch)"><Archive :size="16" aria-hidden="true" />View Saved</el-button></div>
            <div class="toolbar__secondary">
            <el-button
              class="revision-entry-button"
              plain
              :disabled="!workingDraft || compiling || saving || revising"
              @click="openRevision"
            >
              <PencilLine :size="16" aria-hidden="true" />Request Revision
            </el-button>
            <el-button
              plain
              :disabled="!generatedCode.trim() || compiling || saving"
              @click="codeEditorVisible ? applyCodeEdit() : openCodeEditor()"
            >
              <PencilLine :size="16" aria-hidden="true" />{{ codeEditorVisible ? 'Apply Changes' : 'Edit Code' }}
            </el-button>
            <el-button v-if="codeEditorVisible" plain @click="codeEditorVisible = false">Cancel Edit</el-button>
            <el-button
              plain
              type="danger"
              :disabled="deleting || saving || compiling || revising || batchBusy"
              :loading="deleting"
              @click="handleDelete"
            >
              <Trash2 v-if="!deleting" :size="16" aria-hidden="true" />Delete
            </el-button>
            </div>
          </div>

          <div v-if="compilationResult && compilationSource === 'saved'" class="revision-status revision-status--saved"><Archive :size="16" aria-hidden="true" />Saved Compilation · Previously compiled and saved result</div>
          <section v-if="compilationResult" class="pipeline-section generated-program-section">
            <div class="section-heading">
              <div class="section-title">
                <CodeXml :size="18" aria-hidden="true" />
                Python Logic
              </div>
              <div class="generated-program-section__actions">
                <span class="section-hint">READABLE PYTHON</span>
                <el-button type="primary" class="intermediate-button" @click="intermediateVisible = true">
                  <Workflow :size="16" aria-hidden="true" />
                  Rule Compilation Details
                </el-button>
              </div>
            </div>
            <div class="code-box" :class="{ 'code-box--editing': codeEditorVisible }">
              <el-input v-if="codeEditorVisible" v-model="codeDraft" class="code-editor-input" type="textarea" spellcheck="false" />
              <pre v-else>{{ displayedCode || 'Select a rule and click "Compile" to generate Python logic.' }}</pre>
            </div>
          </section>

          <el-dialog
            v-model="intermediateVisible"
            width="min(1100px, 96vw)"
            top="4vh"
            destroy-on-close
            class="intermediate-dialog"
          >
            <template #header>
              <div class="intermediate-dialog__header">
                <span class="section-icon"><Workflow :size="18" aria-hidden="true" /></span>
                <div>
                  <div class="intermediate-dialog__title">Rule Compilation Details</div>
                </div>
              </div>
            </template>
            <div class="intermediate-structure" :class="{ 'intermediate-structure--paired': constraintRelation }">
              <div class="decision-logic">
                <div class="decision-logic__title"><GitBranch :size="16" aria-hidden="true" />Logical Tree</div>
                <div class="expression-box" :class="{ 'expression-box--empty': !compilationResult?.logical_expression }">
                  <code>{{ compilationResult?.logical_expression || 'Compile to view the logical expression' }}</code>
                </div>
              </div>
              <section v-if="constraintRelation" class="intermediate-explanation intermediate-explanation--relation">
                <h3>Inter-constraint Relation</h3>
                <div class="intermediate-explanation__body">
                  <span class="intermediate-explanation__link">{{ constraintRelation.sourceIds.join(' / ') }} → {{ constraintRelation.targetId }}</span>
                  <p>{{ constraintRelation.description }}</p>
                </div>
              </section>
            </div>
            <div v-if="constraintBindings.length" class="binding-table-scroll"><el-table
              :data="constraintBindings"
              class="binding-table combined-binding-table"
              size="small"
            >
              <el-table-column prop="id" label="Atomic ID" width="100">
                <template #default="scope">
                  <el-tag size="small" effect="plain">{{ scope.row.id }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column
                prop="normalized_constraint"
                label="Atomic Constraint"
                min-width="240"
              />
              <el-table-column v-if="hasMedicalKnowledge" label="Medical Knowledge" min-width="220">
                <template #default="scope">
                  <div v-if="medicalKnowledgeFor(scope.row).length" class="knowledge-cell">
                    <div class="knowledge-cell__labels">
                      <el-tag
                        v-for="entry in medicalKnowledgeFor(scope.row)"
                        :key="entry.id"
                        class="knowledge-tag"
                        size="small"
                        effect="plain"
                        type="info"
                        role="button"
                        tabindex="0"
                        :aria-label="`View medical knowledge: ${entry.shortLabel}`"
                        @click="openKnowledgeDialog(scope.row, entry)"
                        @keydown.enter="openKnowledgeDialog(scope.row, entry)"
                        @keydown.space.prevent="openKnowledgeDialog(scope.row, entry)"
                      >
                        {{ entry.shortLabel }}
                      </el-tag>
                    </div>
                  </div>
                  <span v-else class="knowledge-cell--empty">—</span>
                </template>
              </el-table-column>
              <el-table-column label="EMR Data Source" min-width="170">
                <template #default="scope">
                  <div class="binding-sources">
                    <template v-for="(name, index) in sourceNames(scope.row)" :key="`${name}-${index}`">
                      <el-button
                        v-if="evidenceSources(scope.row).length"
                        link
                        type="primary"
                        class="binding-source-button"
                        :aria-label="`View EMR fields for ${name}`"
                        @click="openSourceDialog(scope.row)"
                      >
                        <Database class="binding-cell__icon binding-cell__icon--source" :size="16" aria-hidden="true" />
                        <span>{{ name }}</span>
                      </el-button>
                      <span v-else class="binding-cell">
                        <Database class="binding-cell__icon binding-cell__icon--source" :size="16" aria-hidden="true" />
                        <span>{{ name }}</span>
                      </span>
                    </template>
                  </div>
                </template>
              </el-table-column>
            </el-table></div>
            <el-empty v-else :image-size="54" description="Compile to view the intermediate process" />
            <section v-if="executionExplanations.length" class="intermediate-explanation">
              <h3>Execution Specification</h3>
              <div class="intermediate-explanation__items">
                <article v-for="item in executionExplanations" :key="`${item.atomicId}-${item.title}`" class="intermediate-explanation__item">
                  <div class="intermediate-explanation__item-title">
                    <span class="intermediate-explanation__atom">{{ item.atomicId }}</span>
                    <strong>{{ item.title }}</strong>
                  </div>
                  <p>{{ item.description }}</p>
                </article>
              </div>
            </section>
          </el-dialog>

          <el-dialog v-model="revisionVisible" title="Request revision" width="min(680px, 94vw)" class="revision-dialog" :close-on-click-modal="false" :close-on-press-escape="!revising" :show-close="!revising">
            <div class="revision-form">
              <p class="revision-help">Describe what should change. After applying the revision, recompile to update the executable program.</p>
              <label class="revision-label" for="revision-feedback">Revision feedback</label>
              <el-input id="revision-feedback" v-model="revisionFeedback" @input="revisionError = ''" type="textarea" :rows="4" maxlength="8000" placeholder="Describe changes to Applies when, conditions, logic, or evidence sources. For example: Match the medication name instead of the generic drug name." :disabled="revising" />
              <el-alert v-if="revisionError" class="revision-error" type="error" :closable="false" show-icon title="Revision could not be applied" :description="revisionError" />
            </div>
            <template #footer><el-button :disabled="revising" @click="revisionVisible = false">Cancel</el-button><el-button type="primary" :loading="revising" :disabled="!revisionFeedback.trim() || compiling" @click="submitRevision">Apply revision</el-button></template>
          </el-dialog>

          <el-dialog
            v-model="sourceDialogVisible"
            title="EMR Evidence Sources"
            width="min(720px, 92vw)"
            destroy-on-close
          >
            <template v-if="selectedBinding">
              <div class="source-dialog-summary">
                <el-tag size="small" effect="plain">{{ selectedBinding.id }}</el-tag>
                <span v-if="selectedBinding.logical_label">{{ fieldLabel(selectedBinding.logical_label) }}</span>
                <span class="source-dialog-count">{{ evidenceSources(selectedBinding).length }} fields</span>
              </div>
              <div class="source-dialog-description">Fields used by this binding, grouped by data source. Names are displayed in English.</div>
              <div v-for="group in sourceGroups" :key="group.name" class="source-group">
                <div class="source-group__heading">
                  <Database :size="16" aria-hidden="true" />
                  <span>{{ sourceLabel(group.name) }}</span>
                </div>
                <div v-for="(source, index) in group.sources" :key="`${source.path}-${index}`" class="source-field">
                  <span class="source-field__name">{{ fieldLabel(physicalField(source)) }}</span>
                  <span class="source-field__path">{{ englishSourcePath(source) }}</span>
                </div>
              </div>
            </template>
          </el-dialog>

          <el-dialog
            v-model="knowledgeDialogVisible"
            title="Medical Knowledge"
            width="min(760px, 92vw)"
            destroy-on-close
            class="knowledge-dialog"
          >
            <template #header>
              <div class="knowledge-dialog__header">
                <span class="knowledge-dialog__icon">
                  <BookOpenText :size="18" aria-hidden="true" />
                </span>
                <div>
                  <div class="knowledge-dialog__title">Medical Knowledge</div>
                </div>
              </div>
            </template>
            <article v-for="entry in selectedKnowledge" :key="entry.id" class="knowledge-entry">
              <header class="knowledge-entry__header">
                <div>
                  <h3>{{ entry.title }}</h3>
                  <p>{{ entry.subtitle }}</p>
                </div>
              </header>
              <p class="knowledge-entry__description">{{ entry.description }}</p>
              <div v-if="entry.icdCodes?.length" class="knowledge-field">
                <div class="knowledge-field__label">ICD-10</div>
                <div class="knowledge-code-list">
                  <span v-for="item in entry.icdCodes" :key="item.code" class="knowledge-code">
                    <code>{{ item.code }}</code>
                    <span>{{ item.label }}</span>
                  </span>
                </div>
              </div>
              <div v-if="entry.synonyms?.length" class="knowledge-field">
                <div class="knowledge-field__label">Synonyms</div>
                <div class="knowledge-chip-list">
                  <span v-for="synonym in entry.synonyms" :key="synonym" class="knowledge-chip">
                    {{ synonym }}
                  </span>
                </div>
              </div>
              <div
                v-for="section in entry.sections"
                :key="section.label"
                class="knowledge-field"
                :class="`knowledge-field--${section.tone || 'default'}`"
              >
                <div class="knowledge-field__label">{{ section.label }}</div>
                <ul class="knowledge-list">
                  <li v-for="value in section.values" :key="value">{{ value }}</li>
                </ul>
              </div>
              <div v-if="entry.note" class="knowledge-note">
                <strong>Note</strong>
                <span>{{ entry.note }}</span>
              </div>
            </article>
          </el-dialog>

        </template>
        <div v-else class="selection-prompt"><strong>Select a rule to compile</strong><p>Choose a rule from the library to inspect its details and start compilation.</p></div>
      </el-card>
    </div>
  </div>
</template>

<style scoped>
.rule-number { flex: 0 0 auto; color: #71839a; font-size: 13px; font-weight: 500; }
.selection-prompt { padding: 24px 8px; color: #344456; }.selection-prompt p { margin-top: 8px; color: #71839a; }
.batch-selection, .batch-metrics { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; color: #64758a; font-size: 13px; }
.batch-error { margin-top: 5px; color: #b45345; font-size: 12px; overflow-wrap: anywhere; }
.revision-status { padding: 8px 12px; background: #fff8e7; color: #8b6417; border-radius: 6px; }
.revision-context { margin: 14px 0; padding: 12px; background: #f5f7fb; color: #344456; line-height: 1.6; }
.revision-atom { margin: 6px 0; }
.revision-atom__source { padding-left: 1em; color: #64758a; font-size: 0.95em; }
.revision-context strong { display: block; margin-top: 6px; }.revision-context p { margin: 4px 0; }
.revision-error { margin-top: 12px; }
.revision-help { color: #64758a; line-height: 1.5; }.revision-submit { margin-top: 12px; }
/* ---------- Request revision dialog ----------
   The body used to be a stack of bare children, so the "Revision feedback"
   label sat flush against the help paragraph above and the textarea below.
   The form is now an explicit stack with a deliberate rhythm: the help
   paragraph is separated from the field by a clear break, and the label
   stays attached to the control it names.
   --------------------------------------------------------------- */
.revision-form { display: flex; flex-direction: column; }
.revision-form .revision-help { margin: 0 0 22px; }
.revision-label {
  display: block;
  margin: 0 0 8px;
  color: #0f172a;
  font-size: 13px;
  font-weight: 600;
  line-height: 20px;
}
.revision-form :deep(.el-textarea__inner) {
  padding: 10px 12px;
  line-height: 1.6;
  border-radius: 8px;
}
.revision-form .revision-error { margin-top: 14px; }
.code-editor-input { display:block; height:100%; }
.code-editor-input :deep(.el-textarea), .code-editor-input :deep(textarea) { height:100%; }
.code-editor-input :deep(textarea) { min-height:360px; padding:20px; color:#1e293b; caret-color:#2563eb; background:#f8fafc; border:0; border-radius:0; font-family:'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace; font-size:13px; line-height:22px; resize:vertical; }
.revision-operations { display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0; }
.revision-diff { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 12px; }
.revision-diff pre { padding: 10px; max-height: 300px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; background: #f5f7fb; font-size: 12px; }
@media(max-width: 700px) { .revision-diff { grid-template-columns: 1fr; } }

.compile-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-height: calc(100vh - 120px);
  padding: 18px;
  background: #f5f7fb;
}

/* The alert sits between the header rule and the mode switch. Both
   neighbours are 16px away from it, so the alert reads as a band that
   belongs to neither. The header carries an extra 16px of margin that
   would otherwise push the alert away from the rule above; the negative
   top margin cancels it and equalises the two gaps. */
.feedback-context {
  margin: -16px 0 0;
}

.page-title {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  padding: 6px 0 14px;
}




.compile-layout {
  display: grid;
  grid-template-columns: minmax(280px, 25%) minmax(0, 75%);
  gap: 16px;
  flex: 1;
  min-height: 0;
}

.left-panel,
.right-panel {
  display: flex;
  flex-direction: column;
  border-radius: 10px;
}

.left-panel :deep(.el-card__body),
.right-panel :deep(.el-card__body) {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 12px;
  min-height: 0;
}

.panel-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-weight: 600;
}

.rule-list {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 10px;
  min-height: 0;
  overflow-y: auto;
}

.rule-item {
  padding: 12px;
  cursor: pointer;
  background: #f8fafc;
  border: 1px solid #e5e7eb;
  border-radius: 10px;
  transition: all 0.2s ease;
}

.rule-item:hover,
.rule-item.active {
  border-color: #409eff;
  box-shadow: 0 0 0 1px rgb(64 158 255 / 18%);
}

.rule-item__top {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  justify-content: flex-start;
}

.rule-name {
  font-weight: 600;
  color: #1f2937;
}

.rule-item__meta {
  margin-top: 8px;
  font-size: 12px;
  color: #6b7280;
}

.rule-item__meta {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pager {
  display: flex;
  justify-content: flex-end;
}

.pipeline-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 13px 14px;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 9px;
  box-shadow: none;
}

.section-heading {
  display: flex;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
  min-height: 20px;
}

.section-title {
  font-size: 14px;
  font-weight: 700;
  color: #263d59;
}

.section-hint {
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.055em;
  color: #8b9bb1;
}

.irr-summary {
  display: grid;
  grid-template-columns: minmax(180px, 0.8fr) minmax(200px, 1fr) minmax(280px, 2.2fr);
  gap: 12px;
  align-items: stretch;
}

.irr-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  padding: 10px 12px;
  background: #f8faff;
  border: 1px solid #edf2f8;
  border-radius: 7px;
}

.irr-field strong {
  overflow-wrap: anywhere;
  color: #263d59;
  line-height: 1.35;
}

.label {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.02em;
  color: #73849a;
}

.description-box {
  width: 100%;
  line-height: 1.5;
  color: #40546d;
  white-space: pre-wrap;
}

.toolbar {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.revision-entry-button {
  font-weight: 650;
}

.binding-table {
  border: 1px solid #e5ebf3;
  border-radius: 7px;
  overflow: hidden;
}

.binding-table :deep(th.el-table__cell) {
  height: 38px;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.015em;
  color: #4a607d;
  background: #f3f7fc;
}

.binding-table :deep(td.el-table__cell) {
  padding-top: 8px;
  padding-bottom: 8px;
  color: #40546d;
}

.binding-table :deep(.el-table__row:hover > td.el-table__cell) {
  background: #f7faff;
}

.binding-cell {
  display: inline-flex;
  gap: 7px;
  align-items: center;
  min-width: 0;
  color: #40546d;
}

.binding-sources {
  display: flex;
  flex-direction: column;
  gap: 5px;
  align-items: flex-start;
}

.binding-cell__icon {
  flex: 0 0 auto;
  font-size: 15px;
}

.binding-cell__icon--source {
  color: #5b8dd6;
}

.binding-cell__icon--field {
  color: #7a8eaa;
}

.knowledge-cell {
  display: flex;
  gap: 6px;
  align-items: flex-start;
  justify-content: space-between;
  min-width: 0;
}

.knowledge-cell__labels {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  min-width: 0;
}

.knowledge-cell__labels :deep(.el-tag) {
  max-width: 155px;
}

.knowledge-cell__labels :deep(.knowledge-tag) {
  cursor: pointer;
  transition: color 160ms ease, background-color 160ms ease, box-shadow 160ms ease;
}

.knowledge-cell__labels :deep(.knowledge-tag:hover) {
  color: #3730a3;
  background: #e0e7ff;
}

.knowledge-cell__labels :deep(.knowledge-tag:focus-visible) {
  outline: 2px solid #4f46e5;
  outline-offset: 2px;
}

.knowledge-cell__labels :deep(.el-tag__content) {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.knowledge-cell--empty {
  color: #8a9ab0;
  font-size: 12px;
}

.source-dialog-summary {
  display: flex;
  gap: 10px;
  align-items: center;
  font-weight: 600;
  color: #263d59;
}

.source-dialog-count {
  margin-left: auto;
  font-size: 12px;
  font-weight: 500;
  color: #788ba4;
}

.source-dialog-description {
  margin: 9px 0 16px;
  font-size: 12px;
  color: #71839a;
}

.source-group {
  overflow: hidden;
  margin-top: 12px;
  border: 1px solid #e5ebf3;
  border-radius: 8px;
}

.source-group__heading {
  display: flex;
  gap: 7px;
  align-items: center;
  padding: 9px 12px;
  font-weight: 700;
  color: #37577e;
  background: #f3f7fc;
}

.source-field {
  display: grid;
  grid-template-columns: minmax(150px, 1fr) minmax(0, 1.5fr);
  gap: 12px;
  padding: 9px 12px;
  border-top: 1px solid #edf1f6;
}

.source-field__name {
  color: #40546d;
}

.source-field__path {
  color: #7689a2;
  overflow-wrap: anywhere;
}

.knowledge-dialog__header {
  display: flex;
  gap: 10px;
  align-items: center;
}

.knowledge-dialog :deep(.el-dialog__body) {
  max-height: min(70vh, 720px);
  overflow-y: auto;
}

.knowledge-dialog__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  color: #315f94;
  background: #edf5ff;
  border-radius: 8px;
}

.knowledge-dialog__title {
  color: #263d59;
  font-size: 16px;
  font-weight: 700;
}

.knowledge-entry {
  padding: 16px;
  border: 1px solid #e1e8f1;
  border-radius: 9px;
}

.knowledge-entry + .knowledge-entry {
  margin-top: 12px;
}

.knowledge-entry__header h3,
.knowledge-entry__header p,
.knowledge-entry__description {
  margin: 0;
}

.knowledge-entry__header h3 {
  color: #253b56;
  font-size: 15px;
}

.knowledge-entry__header p {
  margin-top: 3px;
  color: #71839a;
  font-size: 12px;
}

.knowledge-entry__description {
  margin-top: 10px;
  color: #50657e;
  line-height: 1.55;
}

.knowledge-field {
  margin-top: 14px;
}

.knowledge-field__label {
  margin-bottom: 7px;
  color: #536a86;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.035em;
  text-transform: uppercase;
}

.knowledge-code-list,
.knowledge-chip-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.knowledge-code {
  display: inline-flex;
  gap: 7px;
  align-items: center;
  padding: 6px 8px;
  color: #40546d;
  background: #f8fafc;
  border: 1px solid #dfe6ee;
  border-radius: 6px;
}

.knowledge-code code {
  color: #1f568f;
  font-weight: 700;
}

.knowledge-chip {
  padding: 4px 8px;
  color: #52677f;
  background: #f5f7fa;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  font-size: 12px;
}

.knowledge-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 20px;
  padding-left: 19px;
  margin: 0;
  color: #40546d;
  line-height: 1.55;
}

.knowledge-field--positive .knowledge-field__label {
  color: #34745a;
}

.knowledge-field--negative .knowledge-field__label {
  color: #a34b43;
}

.knowledge-note {
  display: flex;
  gap: 8px;
  padding: 9px 10px;
  margin-top: 14px;
  color: #755421;
  background: #fff9ec;
  border: 1px solid #f1dfb8;
  border-radius: 7px;
  line-height: 1.5;
}

.knowledge-note strong {
  flex: 0 0 auto;
}

@media (max-width: 700px) {
  .knowledge-list {
    grid-template-columns: 1fr;
  }

  .knowledge-note {
    flex-direction: column;
    gap: 2px;
  }
}

.decision-logic {
  display: flex;
  gap: 10px;
  align-items: center;
  padding-top: 8px;
  margin-top: 0;
  border-top: 1px dashed #dce5f0;
}

.decision-logic__title {
  flex: 0 0 auto;
  font-size: 12px;
  font-weight: 700;
  color: #526a88;
}

.decision-logic .expression-box {
  min-height: 38px;
  padding: 6px 10px;
}

.decision-logic .expression-glyph {
  flex-basis: 22px;
  width: 22px;
  height: 22px;
  font-size: 15px;
}

.decision-logic .expression-box code {
  font-size: 12px;
  line-height: 1.35;
}

.expression-box {
  display: flex;
  flex: 1;
  gap: 10px;
  align-items: center;
  min-height: 76px;
  padding: 12px 14px;
  color: #234a77;
  font-family:
    'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, Courier, monospace;
  background: linear-gradient(135deg, #f3f8ff, #f9fbff);
  border: 1px solid #dce9f8;
  border-radius: 7px;
}

.expression-box code {
  overflow-wrap: anywhere;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.65;
}

.expression-box--empty {
  color: #8495aa;
}

.expression-glyph {
  display: grid;
  flex: 0 0 28px;
  width: 28px;
  height: 28px;
  place-items: center;
  color: #3b82d0;
  font-size: 19px;
  font-weight: 700;
  background: #e5f0ff;
  border-radius: 7px;
}

.generated-program-section {
  flex: 1;
}

.preview-note {
  font-size: 12px;
  line-height: 1.5;
  color: #71839a;
}

.code-box {
  flex: 1;
  min-height: 320px;
  overflow: auto;
  background: #f3f8ff;
  border: 1px solid #cfe0f5;
  border-radius: 10px;
}

.code-box pre {
  margin: 0;
  padding: 16px;
  color: #24364a;
  font-size: 13px;
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-word;
  font-family:
    'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, Courier, monospace;
}

/* RuleFlow Compiler Studio: visual-only layer; all data and action guards stay above. */
.compile-page {
  --rf-blue: #2563eb;
  --rf-ink: #0f172a;
  --rf-muted: #64748b;
  --rf-line: #e2e8f0;
  gap: 14px;
  min-width: 0;
  padding: 16px clamp(16px, 2vw, 32px) 32px;
  color: var(--rf-ink);
  background: #f5f7fb;
}
.page-title {
  gap: 10px;
  align-items: center;
  min-height: 56px;
  padding: 0 0 8px;
  border-bottom: 1px solid #e2e8f0;
}
.page-title__icon {
  display: grid;
  flex: 0 0 32px;
  width: 32px;
  height: 32px;
  place-items: center;
  color: #0e7490;
  background: #ecfeff;
  border: 1px solid #c8eaf0;
  border-radius: 8px;
}
.page-title__copy { min-width: 0; }
.title-main { margin: 0; color: #0f172a; font-size: 24px; font-weight: 650; line-height: 1.15; letter-spacing: -0.015em; }
.title-sub { margin: 2px 0 0; color: #475569; font-size: 13px; line-height: 18px; }
/* ---------- Mode switch ----------
   The segmented control used to shrink-wrap its content, so its right edge
   stopped 20px short of the card below it, and the two options shared a
   border so they read as one block. It now sits in a grid row that
   mirrors the layout below: the control spans the full width of the left
   column, and the options are two separate buttons with a real gap.
   --------------------------------------------------------------- */
.compile-mode-row {
  display: grid;
  grid-template-columns: minmax(272px, 288px) minmax(0, 1fr);
  gap: 24px;
}
.compile-mode {
  display: flex;
  gap: 8px;
  align-self: stretch;
  padding: 0;
  background: transparent;
  border-radius: 0;
}
.compile-mode :deep(.el-radio-button) { flex: 1 1 0; min-width: 0; }
.compile-mode :deep(.el-radio-button__inner) {
  display: flex;
  width: 100%;
  height: 32px;
  padding: 0 12px;
  align-items: center;
  justify-content: center;
  color: #475569;
  background: transparent;
  border: 1px solid #dce3ee;
  border-radius: 8px !important;
  box-shadow: none !important;
  font-weight: 500;
}
.compile-mode :deep(.el-radio-button__original-radio:checked + .el-radio-button__inner) {
  color: #0f172a;
  background: #fff;
  border-color: #dce3ee;
  box-shadow: 0 1px 3px rgb(15 23 42 / 9%) !important;
  font-weight: 600;
}
.compile-layout { grid-template-columns: minmax(300px, 320px) minmax(0, 1fr); gap: 24px; align-items: start; }
.left-panel, .right-panel { min-width: 0; border: 0; background: transparent; box-shadow: none !important; }
.left-panel { min-height: 760px; border: 1px solid var(--rf-line); background: white; border-radius: 10px; }
.left-panel :deep(.el-card__header) { padding: 16px; border-bottom-color: var(--rf-line); }
.left-panel :deep(.el-card__body) { gap: 12px; padding: 16px; }
.right-panel :deep(.el-card__header) { padding: 0 0 14px; border: 0; background: transparent; }
.right-panel :deep(.el-card__body) { gap: 16px; padding: 0; }
.panel-header { min-width: 0; color: #334155; font-size: 15px; }
/* The "Back to Batch Results" escape hatch lives in the mode row, in the
   right column of the same grid. It is vertically centred against the
   mode switch, so the two read as one toolbar line, and it sits directly
   above the compilation-state tag in the panel header below. */
.compile-mode-row__actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  min-width: 0;
}
.compile-mode-row__back {
  height: 20px;
  padding: 0;
  font-size: 12px;
  font-weight: 500;
}
.compile-mode-row__back :deep(span) { display: inline-flex; align-items: center; }
.panel-header__label, .section-title { display: inline-flex; gap: 9px; align-items: center; }
.panel-header__label { color: #0f172a; font-size: 16px; font-weight: 600; }
.panel-header .el-button svg, .toolbar .el-button svg { flex: none; margin-right: 7px; }
.return-task-button { min-height: 34px; padding: 0 12px; border-radius: 8px; }
.rule-list { gap: 0; max-height: none; }
.rule-item { position: relative; min-height: 85px; padding: 16px 14px; background: white; border: 0; border-bottom: 1px solid #eef2f6; border-radius: 0; box-shadow: none; transition: background 120ms ease, color 120ms ease; }
.rule-item:hover { background: #f8fafc; border-color: #eef2f6; box-shadow: none; }
.rule-item.active, .rule-item.active:hover { background: #eff6ff; border-color: #eef2f6; box-shadow: inset 3px 0 #2563eb; }
.rule-item__top { gap: 8px; line-height: 1.5; }
.rule-name { min-width: 0; color: #0f172a; font-size: 14px; line-height: 21px; overflow-wrap: anywhere; }
.rule-item.active .rule-name { color: #1e40af; }
.rule-number { color: #64748b; font-size: 12px; line-height: 21px; }
.rule-item__meta { margin: 5px 0 0 25px; color: #64748b; font-size: 12px; line-height: 18px; overflow: visible; text-overflow: clip; white-space: normal; }
/* Keep every category label neutral so the selected rule remains the primary
   visual cue instead of competing with several category colors. */
.rule-type {
  color: #334155 !important;
  background: #f1f5f9 !important;
  border-color: #d8dee9 !important;
}

/* ---------- Pagination ----------
   The stock Element Plus pagination ("total, sizes, prev, pager, next")
   cannot fit a 280px sidebar: it wrapped onto four ragged rows. The
   count and the page size now live in one quiet meta row, and the pager
   itself keeps to a single line of number buttons.
   --------------------------------------------------------------- */
.pager {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 12px;
  border-top: 1px solid var(--rf-line);
}
.pager__meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.pager__count {
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}
.pager__count b {
  color: #0f172a;
  font-weight: 600;
}
.pager__size {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}
.pager__size :deep(.el-select) { width: 108px; }
.pager__size :deep(.el-select__wrapper) {
  min-height: 26px;
  padding: 0 8px;
  border-radius: 6px;
  font-size: 12px;
}
.pager :deep(.el-pagination) {
  flex-wrap: nowrap;
  gap: 6px;
  justify-content: flex-start;
  white-space: nowrap;
}
/* The pager group hugs the "prev" button on the left, and "next" is pushed
   to the far right so both ends land on the same edges as the rest of the
   column content. */
.pager :deep(.el-pager) { gap: 6px; margin-right: auto; }
.pager :deep(.el-pagination button),
.pager :deep(.el-pagination li) {
  min-width: 26px;
  height: 26px;
  margin: 0;
  border-radius: 6px;
  font-size: 12px;
  line-height: 24px;
}
.pager :deep(.el-pagination li.is-active) { background: #2563eb; }
.pager :deep(.el-pagination .btn-prev),
.pager :deep(.el-pagination .btn-next) {
  padding: 0;
  background: #fff;
}
.pager :deep(.el-pagination .btn-prev:hover),
.pager :deep(.el-pagination .btn-next:hover) { color: #2563eb; }
.right-panel .panel-header :deep(.el-tag) { border-radius: 6px; }
.pipeline-section { gap: 14px; padding: 20px; border: 1px solid #e2e8f0; border-radius: 12px; box-shadow: none; }
.pipeline-section:has(.irr-summary) { gap: 10px; padding: 16px 18px; border-color: #e2e8f0; border-radius: 10px; box-shadow: none; }
.section-heading { min-height: 24px; gap: 12px; align-items: center; }
.section-title { min-width: 0; color: #0f172a; font-size: 16px; font-weight: 600; line-height: 24px; }
.pipeline-section:has(.irr-summary) .section-title { font-size: 14px; color: #475569; }
.pipeline-section:has(.irr-summary) .section-title svg { color: #4338ca; }
.section-hint { color: #64748b; font-size: 11px; letter-spacing: .05em; text-align: right; }
.irr-rule-name { min-width: 0; color: #0f172a; font-size: 20px; font-weight: 600; line-height: 28px; overflow-wrap: anywhere; }
.irr-summary { grid-template-columns: minmax(0, 2fr) minmax(0, 3fr); gap: 14px; }
.irr-field { gap: 6px; padding: 0; background: transparent; border: 0; }
.irr-field--condition { grid-column: 1 / -1; gap: 6px; padding: 12px 14px; background: #f8fafc; border-radius: 8px; }
.irr-field .label { color: #64748b; font-size: 12px; font-weight: 500; }
.irr-field strong { color: #0f172a; font-size: 14px; line-height: 22px; }
.irr-field :deep(.el-tag) { align-self: flex-start; color: #475569; background: #fff; border-color: #dce3ee; }
.irr-field .rule-type { align-self: flex-start; }
.description-box { color: #0f172a; font-size: 16px; line-height: 26px; }
.toolbar { gap: 12px 16px; align-items: center; padding: 0; }
.toolbar__primary, .toolbar__secondary { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.toolbar__secondary { padding-left: 16px; border-left: 1px solid #d8e0ec; }
.toolbar .el-button { min-height: 40px; margin: 0; padding: 0 14px; font-size: 14px; font-weight: 500; border-radius: 8px; }
.toolbar .el-button--primary:not(.is-plain) { background: #2563eb; border-color: #2563eb; color: white; font-weight: 600; }
.toolbar .el-button--primary:not(.is-plain):hover { background: #1d4ed8; border-color: #1d4ed8; }
.revision-status { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; min-height: 36px; padding: 8px 12px; font-size: 13px; line-height: 20px; }
.revision-status--modified { color: #92400e; background: #fffbeb; border-left: 3px solid #d97706; }
.revision-status--saved { color: #475569; background: #edf2f8; }
.section-title--binding .section-icon { display: grid; flex: 0 0 32px; width: 32px; height: 32px; place-items: center; color: #4338ca; background: #eef2ff; border-radius: 8px; }
.binding-table-scroll { max-width: 100%; overflow-x: auto; }
.binding-table { border-color: #e2e8f0; border-radius: 8px; }
.binding-table :deep(th.el-table__cell) { height: 36px; color: #475569; background: #f8fafc; font-size: 12px; }
.binding-table :deep(td.el-table__cell) { padding: 8px 0; color: #334155; font-size: 14px; line-height: 21px; }
.binding-table :deep(.cell) { overflow-wrap: anywhere; }
.binding-table :deep(td.el-table__cell .cell) { white-space: normal; }
.binding-table :deep(.el-table__row:hover > td.el-table__cell) { background: #f8fafc; }
.binding-table :deep(.el-tag) { color: #4338ca; background: #eef2ff; border: 0; border-radius: 6px; font-family: Consolas, monospace; }
.binding-cell { color: #334155; overflow-wrap: anywhere; }
.binding-cell__icon--source { color: #0e7490; }
.binding-source-button { display: inline-flex; height: auto; min-height: 28px; max-width: 100%; align-items: center; gap: 7px; margin: 0; padding: 2px 0; color: #2554ad; font-size: 14px; line-height: 21px; text-align: left; white-space: normal; }
.binding-source-button span { overflow-wrap: anywhere; }
.binding-source-button:hover { color: #1d4ed8; text-decoration: underline; }
.binding-source-button:focus-visible { outline: 2px solid #2563eb; outline-offset: 2px; }
.decision-logic { display: block; margin-top: 2px; padding: 12px 14px; background: #f5f3ff; border: 1px solid #e4dffb; border-radius: 8px; }
.decision-logic__title { display: inline-flex; gap: 8px; align-items: center; color: #4338ca; font-size: 13px; }
.decision-logic .expression-box { min-height: 0; width: 100%; margin-top: 5px; padding: 0; color: #3730a3; background: transparent; border: 0; }
.decision-logic .expression-box code { color: #3730a3; font-size: 14px; line-height: 24px; white-space: pre-wrap; overflow-wrap: anywhere; }
.generated-program-section { overflow: hidden; padding: 0; }
.generated-program-section .section-heading { justify-content: space-between; padding: 16px 20px; border-bottom: 1px solid #e2e8f0; background: #f8fafc; }
.generated-program-section .preview-note { padding: 0 20px; color: #475569; font-size: 12px; line-height: 18px; }
.generated-program-section__actions { display: flex; gap: 12px; align-items: center; }
.intermediate-button { min-height: 34px; color: #fff; background: #2563eb; border-color: #2563eb; border-radius: 7px; }
.intermediate-button:hover { color: #fff; background: #1d4ed8; border-color: #1d4ed8; }
.intermediate-button svg { margin-right: 7px; }
.code-box { flex: none; min-height: 248px; max-height: 390px; margin: 0; color: #1e293b; background: linear-gradient(180deg, #fff 0%, #f8fafc 100%); border: 0; border-radius: 0 0 11px 11px; box-shadow: inset 0 1px 0 rgb(255 255 255 / 75%); }
.code-box pre { padding: 22px 24px; color: #1e293b; font-size: 13px; line-height: 22px; white-space: pre; word-break: normal; tab-size: 4; }
.intermediate-dialog__header { display: flex; gap: 12px; align-items: center; }
.intermediate-dialog__header .section-icon { display: grid; flex: 0 0 36px; width: 36px; height: 36px; place-items: center; color: #4338ca; background: #eef2ff; border-radius: 9px; }
.intermediate-dialog__title { color: #0f172a; font-size: 17px; font-weight: 650; line-height: 24px; }
.intermediate-dialog :deep(.el-dialog) { max-width: 1100px; border-radius: 12px; }
.intermediate-dialog :deep(.el-dialog__header) { padding: 14px 18px 10px; border-bottom: 1px solid #e2e8f0; }
.intermediate-dialog :deep(.el-dialog__body) { max-height: calc(92vh - 80px); padding: 12px 18px 16px; overflow-y: auto; }
.intermediate-structure { display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px; align-items: start; }
.intermediate-structure--paired { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.intermediate-dialog .decision-logic { margin-top: 0; }
.intermediate-dialog .binding-table-scroll { margin-top: 12px; }
.intermediate-explanation { margin-top: 12px; padding: 12px 14px; color: #334155; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; }
.intermediate-explanation--relation { min-width: 0; margin-top: 0; }
.intermediate-explanation h3 { margin: 0 0 7px; color: #0f172a; font-size: 13px; font-weight: 650; line-height: 20px; }
.intermediate-explanation__body { display: flex; align-items: flex-start; gap: 10px; }
.intermediate-explanation__link { flex: none; padding: 4px 8px; color: #2554ad; background: #e4edfc; border-radius: 5px; font-family: Consolas, monospace; font-size: 12px; line-height: 18px; white-space: nowrap; }
.intermediate-explanation p { margin: 0; font-size: 13px; line-height: 21px; }
.intermediate-explanation__items { display: grid; gap: 8px; }
.intermediate-explanation__item + .intermediate-explanation__item { padding-top: 10px; border-top: 1px solid #e2e8f0; }
.intermediate-explanation__item-title { display: flex; align-items: center; gap: 8px; margin-bottom: 5px; font-size: 13px; }
.intermediate-explanation__atom { padding: 2px 6px; color: #2554ad; background: #e4edfc; border-radius: 5px; font-family: Consolas, monospace; font-size: 12px; line-height: 18px; }
.batch-metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 0; padding: 4px 0; }
.batch-metrics > span { display: flex; flex-direction: column; gap: 4px; padding: 8px 16px; border-right: 1px solid #e2e8f0; }
.batch-metrics > span:last-child { border-right: 0; }
.batch-metrics small { color: #64748b; font-size: 12px; }
.batch-metrics strong { color: #0f172a; font-size: 26px; line-height: 32px; font-variant-numeric: tabular-nums; }
.batch-metrics > span:nth-child(2) strong { color: #15803d; }
.batch-metrics > span:nth-child(3) strong { color: #b91c1c; }
.batch-metrics > span:nth-child(4) strong { color: #2563eb; }
.compilation-progress-layout {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr) minmax(220px, 30%);
  gap: 20px;
  align-items: center;
}
.compilation-progress-layout .section-title {
  color: #0f172a;
  white-space: nowrap;
}
.compilation-progress-layout .batch-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  padding: 0;
  color: #0f172a;
}
.compilation-progress-layout .batch-metrics > span {
  display: inline-flex;
  flex-direction: row;
  align-items: baseline;
  gap: 6px;
  padding: 0;
  border-right: 0;
}
.compilation-progress-layout .batch-metrics small,
.compilation-progress-layout .batch-metrics strong,
.compilation-progress-layout .batch-metrics > span:nth-child(2) strong,
.compilation-progress-layout .batch-metrics > span:nth-child(3) strong,
.compilation-progress-layout .batch-metrics > span:nth-child(4) strong {
  color: #0f172a;
}
.compilation-progress-layout .batch-metrics small {
  font-size: 12px;
  font-weight: 600;
}
.compilation-progress-layout .batch-metrics strong {
  font-size: 18px;
  line-height: 24px;
}
.compilation-progress-bar {
  width: 100%;
}
.batch-results-table :deep(th.el-table__cell) {
  color: #0f172a;
  background: #f8fafc;
  font-weight: 700;
}
.source-group__heading { color: #0e7490; background: #f8fafc; }
.source-group__heading svg { flex: none; }
.selection-prompt { display: grid; min-height: 280px; padding: 48px 24px; place-content: center; text-align: center; background: #fff; border: 1px dashed #cbd5e1; border-radius: 12px; }
.selection-prompt strong { font-size: 18px; }
.compile-page :deep(.el-button:focus-visible), .rule-item:focus-visible { outline: 2px solid #1d4ed8; outline-offset: 2px; }
@media (prefers-reduced-motion: reduce) { .rule-item { transition: none; } }

@media (max-width: 1024px) {
  .compile-layout { grid-template-columns: 1fr; }
  .left-panel { min-height: 0; }
  .compile-mode-row { grid-template-columns: 1fr; }
  .code-box { min-height: 240px; }
  .irr-summary { grid-template-columns: 1fr; }
  .irr-field--condition { grid-column: 1; }
  .toolbar__secondary { padding-left: 0; border-left: 0; }
  .batch-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .compilation-progress-layout { grid-template-columns: 1fr; gap: 12px; }
  .compilation-progress-layout .batch-metrics { justify-content: flex-start; }
  .decision-logic { align-items: flex-start; flex-direction: column; }
  .decision-logic .expression-box { width: 100%; }
}
@media (max-width: 768px) {
  .intermediate-structure--paired { grid-template-columns: minmax(0, 1fr); }
  .intermediate-explanation__body { flex-direction: column; gap: 8px; }
  .page-title { align-items: flex-start; flex-wrap: wrap; }
  .title-main { font-size: 24px; }
  .page-title__icon { width: 36px; height: 36px; border-radius: 10px; }
  .toolbar__primary, .toolbar__secondary { width: 100%; }
  .generated-program-section .section-heading { align-items: flex-start; flex-direction: column; }
  .generated-program-section__actions { width: 100%; align-items: flex-start; flex-direction: column; }
  .intermediate-button { width: 100%; }
  .batch-metrics { grid-template-columns: minmax(0, 1fr); }
  .batch-metrics > span:nth-child(2) { border-right: 0; }
}
</style>
