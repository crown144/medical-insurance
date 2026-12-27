<script setup lang="ts">
import { onBeforeUnmount, onDeactivated, ref, watch } from 'vue';

import { downloadFileFromBlob } from '@vben/utils';
import { Download } from '@element-plus/icons-vue';
import { ElMessage } from 'element-plus';

import { baseRequestClient } from '../api/request';

const props = defineProps<{ taskId: number | string }>();
const exporting = ref(false);
let request: AbortController | undefined;

function cancel() {
  request?.abort();
  request = undefined;
  exporting.value = false;
}

watch(() => props.taskId, cancel);
onBeforeUnmount(cancel);
onDeactivated(cancel);

async function download() {
  if (exporting.value || !props.taskId) return;
  const controller = new AbortController();
  const id = props.taskId;
  request = controller;
  exporting.value = true;
  try {
    const { data } = await baseRequestClient.get(
      `/tasks/${id}/rule-issues/export/`,
      { responseType: 'blob', signal: controller.signal, timeout: 180_000 },
    );
    if (controller.signal.aborted) return;
    if (
      !(data instanceof Blob) ||
      !data.size ||
      !data.type.includes('spreadsheetml.sheet')
    ) {
      throw new Error('未收到 Excel 文件');
    }
    downloadFileFromBlob({
      source: data,
      fileName: `报错与核查_任务${id}.xlsx`,
    });
  } catch (error: any) {
    if (controller.signal.aborted) return;
    ElMessage.error(
      error?.response?.status === 409
        ? '任务状态已变化，请在任务结束后刷新页面再导出。'
        : '核查导出失败，请重试。如持续失败，请核对前后端版本。',
    );
  } finally {
    if (request === controller) {
      request = undefined;
      exporting.value = false;
    }
  }
}
</script>

<template>
  <el-button
    type="primary"
    plain
    :icon="Download"
    :loading="exporting"
    :disabled="!taskId"
    title="导出错误规则完整代码、逐行定位、报错明细、规则代码核查、病例字段核查和汇总，不受筛选影响"
    @click="download"
  >
    {{ exporting ? '正在生成核查表…' : '下载全部报错 Excel' }}
  </el-button>
</template>
