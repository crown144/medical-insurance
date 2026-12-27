<script setup lang="ts">
import type { KnowledgeField } from '../fields';

import KnowledgeCatalog from '../KnowledgeCatalog.vue';

const fields: KnowledgeField[] = [
  { key: 'diagnosisCode', label: '诊断代码', required: true, width: 150 },
  { key: 'diagnosisName', label: '诊断名称', required: true, width: 220 },
  { key: 'chapter', label: '章', width: 80, section: '分类信息' },
  { key: 'chapterRange', label: '章代码范围' },
  { key: 'chapterName', label: '章名称', width: 170 },
  { key: 'sectionRange', label: '节代码范围' },
  { key: 'sectionName', label: '节名称', width: 170 },
  { key: 'categoryCode', label: '类目代码' },
  { key: 'categoryName', label: '类目名称', width: 170 },
  { key: 'subcategoryCode', label: '亚目代码' },
  { key: 'subcategoryName', label: '亚目名称', width: 190 },
];
</script>

<template>
  <KnowledgeCatalog
    kind="icd"
    title="ICD 编码库"
    placeholder="搜索诊断代码、名称或分类"
    add-label="新增诊断"
    :fields="fields"
  />
</template>
