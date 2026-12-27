<script setup lang="ts">
import type { RuleFeedbackPreview } from '#/api/result';

import { computed, nextTick, ref } from 'vue';

import { ElButton, ElDialog, ElInput } from 'element-plus';

import { applyRuleFeedbackApi, previewRuleFeedbackApi } from '#/api/result';

const props = defineProps<{
  resultId: number;
  ruleName: string;
  taskId: string;
}>();
const emit = defineEmits<{ close: []; queued: [] }>();

const feedback = ref('');
const preview = ref<null | RuleFeedbackPreview>(null);
const generating = ref(false);
const applying = ref(false);
const error = ref('');
const comparison = ref<HTMLElement>();

// 以共同的首尾行为界，突出修改区域，保留所有代码和缩进。
const columns = computed(() => {
  if (!preview.value) return [];
  const original = preview.value.original_code.split('\n');
  const proposed = preview.value.proposed_code.split('\n');
  const limit = Math.min(original.length, proposed.length);
  let first = 0;
  while (first < limit && original[first] === proposed[first]) first++;
  let tail = 0;
  while (tail < limit - first && original.at(-1 - tail) === proposed.at(-1 - tail)) tail++;
  return [original, proposed].map((lines, index) => ({
    title: index === 0 ? '当前代码' : '模型建议代码',
    lines: lines.map((text, line) => ({
      text: line === lines.length - 1 ? text : text + '\n',
      changed: line >= first && line < lines.length - tail,
    })),
  }));
});

function feedbackError(reason: any, fallback: string) {
  const data = reason?.response?.data ?? reason;
  const message = data?.error || data?.detail || data?.message;
  return typeof message === 'string' && message.trim() ? message : fallback;
}

async function generate() {
  if (generating.value || !feedback.value.trim()) return;
  generating.value = true;
  error.value = '';
  try {
    const response = await previewRuleFeedbackApi(props.resultId, feedback.value.trim());
    if (
      response?.scope !== 'task' || !response.token ||
      !response.original_code || !response.proposed_code ||
      response.original_code === response.proposed_code
    ) {
      error.value = '未收到有效的规则修改，请调整反馈后重新生成。';
      return;
    }
    preview.value = response;
    await nextTick();
    const box = comparison.value;
    const mark = box?.querySelector('.changed');
    if (box && mark) {
      const offset = mark.getBoundingClientRect().top - box.getBoundingClientRect().top;
      box.scrollTop = Math.max(0, offset - box.clientHeight / 3);
    }
  } catch (reason) {
    error.value = feedbackError(reason, '生成修改预览失败，请稍后重试。');
  } finally {
    generating.value = false;
  }
}

async function apply() {
  if (applying.value || !preview.value) return;
  applying.value = true;
  error.value = '';
  try {
    const response = await applyRuleFeedbackApi(props.resultId, preview.value.token);
    if (String(response?.task_id) !== props.taskId) {
      error.value = '未能确认任务状态，请返回列表核实。';
      return;
    }
    emit('queued');
  } catch (reason) {
    error.value = feedbackError(reason, '提交失败，请核实任务状态后重试。');
  } finally {
    applying.value = false;
  }
}
</script>

<template>
  <ElDialog
    :model-value="true"
    :title="preview ? '确认规则修改' : '反馈规则问题'"
    :width="preview ? 'min(1120px, 94vw)' : 'min(560px, 94vw)'"
    top="7vh"
    append-to-body
    :close-on-click-modal="false"
    :close-on-press-escape="!applying"
    :show-close="!applying"
    @close="emit('close')"
  >
    <div class="feedback-body">
      <strong>任务 #{{ taskId }} · {{ ruleName }}</strong>
      <template v-if="!preview">
        <label for="rule-feedback">反馈意见</label>
        <ElInput
          id="rule-feedback"
          v-model="feedback"
          type="textarea"
          :rows="5"
          maxlength="1000"
          show-word-limit
          :disabled="generating"
          placeholder="说明哪项判定需要调整，以及期望的判断条件或例外情况。"
        />
        <span>请勿填写姓名、证件号、住院号等患者信息。模型生成修改后，您可以先核对代码。</span>
      </template>
      <template v-else>
        <p class="feedback-text">{{ feedback }}</p>
        <div ref="comparison" class="comparison">
          <div v-for="column in columns" :key="column.title">
            <strong>{{ column.title }}</strong>
            <pre><span
              v-for="(line, index) in column.lines"
              :key="index"
              :class="{ changed: line.changed }"
            >{{ line.text }}</span></pre>
          </div>
        </div>
        <p class="impact">
          修改仅对本任务生效。确认后将重算整个任务，成功后更新规则和违规明细，失败时保留原规则和结果。预览有效期为 15 分钟。
        </p>
      </template>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
    </div>
    <template #footer>
      <ElButton :disabled="applying" @click="emit('close')">取消</ElButton>
      <template v-if="preview">
        <ElButton :disabled="applying" @click="preview = null; error = ''">
          修改意见
        </ElButton>
        <ElButton type="primary" :loading="applying" @click="apply">
          确认修改并重新计算
        </ElButton>
      </template>
      <ElButton
        v-else
        type="primary"
        :loading="generating"
        :disabled="!feedback.trim()"
        @click="generate"
      >
        {{ generating ? '模型生成中' : '生成修改预览' }}
      </ElButton>
    </template>
  </ElDialog>
</template>

<style scoped>
.feedback-body {
  display: grid;
  gap: 12px;
  max-height: 65vh;
  overflow: auto;
  overflow-wrap: anywhere;
  line-height: 1.6;
}
.feedback-body strong {
  color: var(--el-text-color-primary);
}
.feedback-text {
  max-height: 10vh;
  overflow: auto;
  white-space: pre-wrap;
}
.comparison {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  max-height: 42vh;
  overflow: auto;
}
.comparison strong {
  position: sticky;
  top: 0;
  display: block;
  padding-bottom: 6px;
  background: var(--el-bg-color);
}
.comparison pre {
  padding: 12px;
  border-radius: 6px;
  font-size: 13px;
  white-space: pre-wrap;
  background: var(--el-fill-color-light);
}
.comparison .changed {
  background: #ffe1df;
  color: #952829;
}
.comparison > div:last-child .changed {
  background: #d6f5e5;
  color: #106440;
}
.impact {
  color: #88500e;
}
.error {
  color: var(--el-color-danger);
}
@media (max-width: 720px) {
  .comparison {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
