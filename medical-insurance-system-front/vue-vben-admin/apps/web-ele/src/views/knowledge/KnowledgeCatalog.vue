<script setup lang="ts">
import type {
  KnowledgeKind,
  KnowledgeRow,
  KnowledgeValues,
} from '#/api/knowledge';

import type { KnowledgeField } from './fields';

import {
  computed,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  ref,
  shallowRef,
} from 'vue';

import { ElMessage, ElMessageBox } from 'element-plus';

import { knowledgeApi, knowledgeError } from '#/api/knowledge';

import { fieldValues } from './fields';

const props = defineProps<{
  kind: KnowledgeKind;
  title: string;
  addLabel: string;
  placeholder: string;
  fields: KnowledgeField[];
  validate?: (
    form: KnowledgeValues,
    original?: KnowledgeRow,
  ) => string | undefined;
}>();

const api = knowledgeApi(props.kind);
const columns = computed(() =>
  props.fields.filter((field) => !field.detailOnly),
);
const keyword = ref('');
const rows = shallowRef<KnowledgeRow[]>([]);
const selected = ref<string[]>([]);
const canManage = ref(false);
const total = ref(0);
const page = ref(1);
const pageSize = ref(20);
const loading = ref(false);
const loadError = ref('');
const busy = ref(false);
const disabled = computed(() => loading.value || busy.value);
const fileInput = ref<HTMLInputElement>();
let request: AbortController | undefined;
let timer: ReturnType<typeof setTimeout> | undefined;

async function load(
  nextPage = page.value,
  size = pageSize.value,
): Promise<void> {
  clearTimeout(timer);
  request?.abort();
  request = new AbortController();
  const { signal } = request;
  loading.value = true;
  loadError.value = '';
  selected.value = [];
  try {
    const data = await api.list(keyword.value.trim(), nextPage, size, signal);
    if (signal.aborted) return;
    // 删除当前页的最后一条记录后，回到仍有数据的最后一页。
    const last = Math.max(1, Math.ceil(data.count / size));
    if (nextPage > last) return load(last, size);
    canManage.value = data.can_manage;
    rows.value = data.results;
    total.value = data.count;
    pageSize.value = size;
    page.value = nextPage;
  } catch (error) {
    if (signal.aborted) return;
    rows.value = [];
    total.value = 0;
    canManage.value = false;
    loadError.value = knowledgeError(error, '加载知识库失败');
  } finally {
    if (!signal.aborted) loading.value = false;
  }
}

function scheduleSearch() {
  request?.abort();
  clearTimeout(timer);
  loading.value = true;
  timer = setTimeout(() => load(1), 300);
}

function stopLoading() {
  clearTimeout(timer);
  request?.abort();
}

onMounted(() => load());
onBeforeUnmount(stopLoading);
onDeactivated(stopLoading);
onActivated(() => {
  if (request?.signal.aborted) void load();
});

const dialogVisible = ref(false);
const readOnly = ref(false);
const original = shallowRef<KnowledgeRow>();
const form = ref<KnowledgeValues>({});
const dialogTitle = computed(() => {
  if (readOnly.value) return `${props.title}详情`;
  return original.value ? '编辑记录' : props.addLabel;
});

async function openRecord(row?: KnowledgeRow, view = false) {
  if (disabled.value || (!view && !canManage.value)) return;
  busy.value = true;
  try {
    original.value = row ? await api.detail(row.id) : undefined;
    form.value = fieldValues(props.fields, original.value);
    readOnly.value = view;
    dialogVisible.value = true;
  } catch (error) {
    ElMessage.error(knowledgeError(error, '读取详情失败'));
  } finally {
    busy.value = false;
  }
}

async function save() {
  if (!canManage.value || readOnly.value || busy.value) return;
  const values = fieldValues(props.fields, form.value);
  const missing = props.fields.find(
    ({ required, key }) => required && !values[key],
  );
  const message = missing
    ? `请填写${missing.label}`
    : props.validate?.(values, original.value);
  if (message) {
    ElMessage.warning(message);
    return;
  }
  busy.value = true;
  try {
    const id = original.value?.id;
    await api.save(values, id);
    dialogVisible.value = false;
    ElMessage.success(id ? '更新成功' : '新增成功');
    if (!id) keyword.value = '';
    await load(1);
  } catch (error) {
    ElMessage.error(knowledgeError(error, '保存失败'));
  } finally {
    busy.value = false;
  }
}

function select(rows: KnowledgeRow[]) {
  selected.value = rows.map((row) => row.id);
}

async function remove(row?: KnowledgeRow) {
  if (!canManage.value || disabled.value) return;
  const ids = row ? [row.id] : selected.value;
  if (!ids.length) return;
  const label =
    row?.chargeCode ||
    row?.code ||
    row?.drugCode ||
    row?.diagnosisCode ||
    row?.id;
  const target = row ? `记录「${label}」` : `本页选中的 ${ids.length} 条记录`;
  const confirmed = await ElMessageBox.confirm(
    `确定删除${target}吗？`,
    '确认删除',
    {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    },
  ).catch(() => false);
  if (!confirmed) return;
  busy.value = true;
  try {
    await api.remove(ids);
    ElMessage.success('删除成功');
    await load();
  } catch (error) {
    ElMessage.error(knowledgeError(error, '删除失败'));
  } finally {
    busy.value = false;
  }
}

async function downloadTemplate() {
  if (!canManage.value || disabled.value) return;
  busy.value = true;
  try {
    await api.downloadTemplate();
  } catch (error) {
    ElMessage.error(knowledgeError(error, '下载模板失败'));
  } finally {
    busy.value = false;
  }
}

async function importCsv(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = '';
  if (!canManage.value || disabled.value || !file) return;
  if (!/\.csv$/i.test(file.name) || !file.size || file.size > 5 * 1024 * 1024) {
    ElMessage.warning('请选择非空且不超过 5 MiB 的 CSV 文件');
    return;
  }
  const confirmed = await ElMessageBox.confirm(
    `将「${file.name}」导入${props.title}。每次最多新增 5000 条，任一行校验失败则整批取消。请使用 UTF-8 编码并保留模板表头。`,
    '确认导入',
    { confirmButtonText: '导入', cancelButtonText: '取消' },
  ).catch(() => false);
  if (!confirmed) return;
  busy.value = true;
  try {
    const created = await api.importCsv(file);
    ElMessage.success(`导入成功，新增 ${created} 条记录`);
    keyword.value = '';
    await load(1);
  } catch (error) {
    ElMessage.error(knowledgeError(error, '导入失败'));
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="page-card">
    <div class="header">
      <h2 class="title">{{ title }}</h2>
      <div class="header-actions">
        <el-input
          v-model="keyword"
          clearable
          :placeholder="placeholder"
          :disabled="busy"
          :maxlength="200"
          @input="scheduleSearch"
          @keyup.enter="load(1)"
          @clear="load(1)"
        />
        <template v-if="canManage">
          <el-button :disabled="disabled" @click="downloadTemplate"
            >下载模板</el-button
          >
          <input
            ref="fileInput"
            type="file"
            accept=".csv"
            hidden
            @change="importCsv"
          />
          <el-button :disabled="disabled" @click="fileInput?.click()"
            >导入 CSV</el-button
          >
          <el-button type="primary" :disabled="disabled" @click="openRecord()">
            {{ addLabel }}
          </el-button>
        </template>
      </div>
    </div>

    <div v-if="canManage && selected.length" class="bulk-bar">
      本页已选择 {{ selected.length }} 条
      <el-button type="danger" :disabled="disabled" @click="remove()"
        >批量删除</el-button
      >
    </div>

    <div v-if="loadError" class="load-error" role="alert">
      {{ loadError }}
      <el-button type="primary" link @click="load()">重试</el-button>
    </div>
    <template v-else>
      <el-table
        v-loading="disabled"
        :data="rows"
        border
        stripe
        row-key="id"
        max-height="max(260px, calc(100vh - 290px))"
        :empty-text="keyword ? '没有找到匹配的记录' : '暂无数据'"
        @selection-change="select"
      >
        <el-table-column
          v-if="canManage"
          type="selection"
          width="45"
          align="center"
          fixed
        />
        <el-table-column
          v-if="kind === 'vectors'"
          prop="id"
          label="医保知识 ID"
          width="180"
          show-overflow-tooltip
          fixed
        />
        <el-table-column
          v-for="(field, index) in columns"
          :key="field.key"
          :prop="field.key"
          :label="field.label"
          :min-width="field.width || 140"
          :fixed="index === 0 && kind !== 'vectors'"
          show-overflow-tooltip
        >
          <template #default="{ row }">
            <slot :name="field.key" :row="row">{{
              row[field.key] || '—'
            }}</slot>
          </template>
        </el-table-column>
        <el-table-column
          prop="source"
          label="数据来源"
          min-width="160"
          show-overflow-tooltip
        />
        <el-table-column
          label="操作"
          :width="canManage ? 160 : 80"
          fixed="right"
          align="center"
        >
          <template #default="{ row }">
            <el-button link type="primary" @click="openRecord(row, true)"
              >详情</el-button
            >
            <template v-if="canManage">
              <el-button link type="primary" @click="openRecord(row)"
                >编辑</el-button
              >
              <el-button link type="danger" @click="remove(row)"
                >删除</el-button
              >
            </template>
          </template>
        </el-table-column>
      </el-table>
      <div class="footer-pagination">
        <el-pagination
          :current-page="page"
          :page-size="pageSize"
          :page-sizes="[10, 20, 50, 100]"
          :total="total"
          :disabled="disabled"
          layout="total, sizes, prev, pager, next, jumper"
          @update:current-page="load($event)"
          @update:page-size="load(1, $event)"
        />
      </div>
    </template>

    <el-dialog
      v-model="dialogVisible"
      :title="dialogTitle"
      width="min(860px, 94vw)"
      :show-close="!busy"
      :close-on-click-modal="false"
      :close-on-press-escape="!busy"
      align-center
      append-to-body
      destroy-on-close
    >
      <div class="dialog-body">
        <el-descriptions
          v-if="readOnly && original"
          border
          :column="1"
          label-width="160px"
        >
          <el-descriptions-item label="记录 ID">{{
            original.id
          }}</el-descriptions-item>
          <el-descriptions-item label="数据来源">{{
            original.source || '—'
          }}</el-descriptions-item>
          <el-descriptions-item
            v-for="field in fields"
            :key="field.key"
            :label="field.label"
          >
            <span class="detail-value">{{ original[field.key] || '—' }}</span>
          </el-descriptions-item>
        </el-descriptions>
        <el-form
          v-else
          :model="form"
          :disabled="busy"
          class="form-grid"
          :label-width="kind === 'operations' ? '152px' : '132px'"
          @submit.prevent
        >
          <el-form-item v-if="original" label="数据来源" class="full">
            {{ original.source || '—' }}
          </el-form-item>
          <template v-for="field in fields" :key="field.key">
            <el-divider
              v-if="field.section"
              class="full"
              content-position="left"
              >{{ field.section }}</el-divider
            >
            <el-form-item
              :label="field.label"
              :required="field.required"
              :class="{ full: field.control === 'textarea' }"
            >
              <el-radio-group
                v-if="field.control === 'radio'"
                v-model="form[field.key]"
              >
                <el-radio
                  v-for="option in field.options"
                  :key="option"
                  :value="option"
                  >{{ option }}</el-radio
                >
              </el-radio-group>
              <el-date-picker
                v-else-if="field.control === 'date'"
                v-model="form[field.key]"
                type="date"
                value-format="YYYY-MM-DD"
                placeholder="选择日期"
                style="width: 100%"
              />
              <el-input
                v-else
                v-model="form[field.key]"
                :placeholder="field.placeholder"
                :type="field.control === 'textarea' ? 'textarea' : 'text'"
                :rows="3"
              />
            </el-form-item>
          </template>
        </el-form>
      </div>
      <template #footer>
        <el-button :disabled="busy" @click="dialogVisible = false">{{
          readOnly ? '关闭' : '取消'
        }}</el-button>
        <el-button
          v-if="!readOnly && canManage"
          type="primary"
          :loading="busy"
          @click="save"
        >
          保存
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.page-card {
  min-height: calc(100vh - 120px);
  padding: 18px 18px 14px;
  background: var(--el-bg-color);
  border-radius: 14px;
  box-shadow: 0 8px 26px rgb(16 24 40 / 8%);
}

.header,
.header-actions,
.bulk-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}

.header,
.bulk-bar {
  justify-content: space-between;
  margin-bottom: 14px;
}

.title {
  display: flex;
  gap: 10px;
  align-items: center;
  font-size: 18px;
  font-weight: 700;
  color: var(--el-text-color-primary);
}

.title::before {
  width: 4px;
  height: 18px;
  content: '';
  background: var(--el-color-primary);
  border-radius: 10px;
}

.header-actions {
  flex: 1 1 620px;
  justify-content: flex-end;
  min-width: 0;
}

.header-actions :deep(.el-input) {
  width: min(300px, 100%);
}

.header-actions :deep(.el-button) {
  margin-left: 0;
}

.bulk-bar {
  padding: 10px 12px;
  background: var(--el-color-primary-light-9);
  border: 1px solid var(--el-color-primary-light-7);
  border-radius: 12px;
}

.load-error {
  padding: 32px;
  color: var(--el-color-danger);
  text-align: center;
}

.footer-pagination {
  display: flex;
  justify-content: end;
  margin-top: 16px;
  overflow: auto;
}

.dialog-body {
  max-height: 65vh;
  padding-right: 8px;
  overflow: auto;
}

.detail-value {
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 345px), 1fr));
  column-gap: 20px;
}

.full {
  grid-column: 1 / -1;
}
</style>
