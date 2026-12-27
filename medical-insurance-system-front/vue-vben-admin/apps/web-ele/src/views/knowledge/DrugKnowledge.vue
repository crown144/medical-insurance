<script setup lang="ts">
import type { KnowledgeValues } from '#/api/knowledge';

import type { KnowledgeField } from './fields';

import KnowledgeCatalog from './KnowledgeCatalog.vue';

const outsideCatalog = '该药品不在国家医保药品目录';
const fields: KnowledgeField[] = [
  { key: 'drugCode', label: '药品代码', required: true, width: 240 },
  {
    key: 'insuranceName',
    label: '国家医保药品名称',
    width: 200,
    placeholder: '与注册名称至少填一项',
  },
  {
    key: 'regName',
    label: '注册名称',
    width: 170,
    placeholder: '与医保药品名称至少填一项',
  },
  { key: 'productName', label: '商品名称' },
  { key: 'regDosage', label: '注册剂型' },
  { key: 'regSpec', label: '注册规格' },
  { key: 'dosage', label: '剂型' },
  { key: 'spec', label: '规格' },
  { key: 'packageMaterial', label: '包装材质' },
  { key: 'minPackageCount', label: '最小包装数量' },
  { key: 'minPrepUnit', label: '最小制剂单位' },
  { key: 'minPackageUnit', label: '最小包装单位' },
  { key: 'company', label: '药品企业', width: 180 },
  { key: 'approvalNumber', label: '批准文号' },
  { key: 'standardCode', label: '药品本位码', width: 160 },
  { key: 'insuranceCategory', label: '甲乙类', section: '国家医保药品目录' },
  { key: 'insuranceCode', label: '医保编号' },
  { key: 'insuranceDosage', label: '医保剂型' },
  {
    key: 'insuranceRemark',
    label: '医保备注',
    control: 'textarea',
    width: 220,
  },
];

function validate(form: KnowledgeValues) {
  if (
    !form.regName &&
    !form.insuranceName &&
    form.insuranceRemark !== outsideCatalog
  ) {
    return '请填写注册名称或医保药品名称';
  }
}
</script>

<template>
  <KnowledgeCatalog
    kind="drugs"
    title="医保药品知识库"
    placeholder="搜索药品代码、名称或商品名称"
    add-label="新增药品"
    :fields="fields"
    :validate="validate"
  >
    <template #insuranceName="{ row }">
      <el-tag
        v-if="!row.insuranceName && row.insuranceRemark === outsideCatalog"
        type="info"
      >
        国家医保目录外
      </el-tag>
      <template v-else>{{ row.insuranceName || '—' }}</template>
    </template>
  </KnowledgeCatalog>
</template>
