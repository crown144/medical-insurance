<script setup lang="ts">
import type { KnowledgeValues } from '#/api/knowledge';

import type { KnowledgeField } from './fields';

import KnowledgeCatalog from './KnowledgeCatalog.vue';

const fields: KnowledgeField[] = [
  {
    key: 'chargeCode',
    label: '收费编码',
    width: 150,
    placeholder: '与医保统一编码至少填一项',
  },
  {
    key: 'code',
    label: '医保统一编码',
    width: 240,
    placeholder: '与收费编码至少填一项',
  },
  { key: 'name', label: '项目名称', required: true, width: 200 },
  { key: 'unit', label: '计价单位', width: 100 },
  { key: 'nationalCode', label: '国家编码' },
  { key: 'categoryLarge', label: '项目大类' },
  { key: 'categoryType', label: '项目类别' },
  { key: 'categorySub', label: '项目子类' },
  { key: 'connotation', label: '项目内涵', control: 'textarea', width: 220 },
  { key: 'excluded', label: '除外内容', control: 'textarea', width: 180 },
  { key: 'description', label: '说明', control: 'textarea', width: 180 },
  { key: 'price1', label: '一类价', section: '价格', width: 100 },
  { key: 'price2', label: '二类价', width: 100 },
  { key: 'price3', label: '三类价', width: 100 },
  { key: 'priceType', label: '价格类型' },
];

function validate(form: KnowledgeValues) {
  if (!form.code && !form.chargeCode) return '请填写收费编码或医保统一编码';
}
</script>

<template>
  <KnowledgeCatalog
    kind="items"
    title="项目内涵知识库"
    placeholder="搜索编码、名称或项目大类"
    add-label="新增项目"
    :fields="fields"
    :validate="validate"
  />
</template>
