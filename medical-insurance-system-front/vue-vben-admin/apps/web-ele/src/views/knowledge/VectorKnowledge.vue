<script setup lang="ts">
import type { KnowledgeRow, KnowledgeValues } from '#/api/knowledge';

import type { KnowledgeField } from './fields';

import KnowledgeCatalog from './KnowledgeCatalog.vue';

const fields: KnowledgeField[] = [
  {
    key: 'knowledgeType',
    label: '知识类型',
    required: true,
    control: 'radio',
    options: ['项目内涵', '医保药品'],
  },
  { key: 'effectiveTime', label: '生效时间', control: 'date' },
  {
    key: 'content',
    label: '知识内容',
    required: true,
    control: 'textarea',
    width: 300,
  },
  {
    key: 'vector',
    label: '向量数组',
    control: 'textarea',
    width: 230,
    placeholder:
      '可留空，或粘贴 1 至 8192 维的 JSON 数值数组。修改知识内容后，请清空或更换向量。',
  },
];

function validate(form: KnowledgeValues, original?: KnowledgeRow) {
  if (!form.vector) return;
  if (
    original?.vector &&
    original.content !== form.content &&
    original.vector === form.vector
  ) {
    return '知识内容已修改，请清空向量或填写与新内容对应的向量';
  }
  try {
    const vector: unknown = JSON.parse(form.vector);
    if (
      Array.isArray(vector) &&
      vector.length > 0 &&
      vector.length <= 8192 &&
      vector.every(Number.isFinite)
    )
      return;
  } catch {
    // 格式和数值错误共用提示。
  }
  return '请填写 1 至 8192 维的 JSON 数值数组，或留空';
}
</script>

<template>
  <KnowledgeCatalog
    kind="vectors"
    title="医保知识向量库"
    placeholder="搜索知识 ID、内容或类型"
    add-label="新增向量知识"
    :fields="fields"
    :validate="validate"
  >
    <template #knowledgeType="{ row }">
      <el-tag :type="row.knowledgeType === '项目内涵' ? 'primary' : 'success'">
        {{ row.knowledgeType }}
      </el-tag>
    </template>
    <template #vector="{ row }">
      <span v-if="!row.vector">未提供</span>
      <code v-else>{{
        row.vector.length > 64 ? row.vector.slice(0, 64) + '…' : row.vector
      }}</code>
    </template>
  </KnowledgeCatalog>
</template>
