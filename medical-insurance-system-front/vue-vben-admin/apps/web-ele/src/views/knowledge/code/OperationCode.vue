<script setup lang="ts">
import type { KnowledgeField } from '../fields';

import KnowledgeCatalog from '../KnowledgeCatalog.vue';

const fields: KnowledgeField[] = [
  { key: 'code', label: '操作代码', required: true, width: 150 },
  { key: 'name', label: '手术名称', required: true, width: 260 },
  { key: 'department', label: '临床学科', width: 160 },
  { key: 'icd10pcs', label: 'ICD10-PCS' },
  { key: 'category', label: '操作类别', width: 150 },
  {
    key: 'systemCode',
    label: '躯体器官系统元码',
    detailOnly: true,
    section: '手术与操作元码',
  },
  { key: 'mainCode', label: '主操作元码', detailOnly: true },
  { key: 'partCode', label: '躯体器官或部件元码', detailOnly: true },
  { key: 'approachCode', label: '手术与操作入路元码', detailOnly: true },
  { key: 'deviceCode', label: '装置器材元码', detailOnly: true },
  { key: 'qualifierCode', label: '限定属性元码', detailOnly: true },
];
</script>

<template>
  <KnowledgeCatalog
    kind="operations"
    title="手术与操作编码库"
    placeholder="搜索操作代码、名称或临床学科"
    add-label="新增手术与操作"
    :fields="fields"
  />
</template>
