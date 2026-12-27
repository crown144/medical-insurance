// src/api/result.ts
import { baseRequestClient } from '#/api/request';
import { useAccessStore } from '@vben/stores';

enum Api {
  // 🟢 修正：只保留一个基础路径，供列表和详情共用
  Results = '/results/',
}

/**
 * 获取任务结果列表
 * 请求路径: /results/?task=...
 */
export const getTaskResultListApi = (params: any) => {
  return baseRequestClient.get<any>(Api.Results, { params });
};

/**
 * 获取单个病例的审核详情
 * 请求路径: /results/{id}/
 */
export const getAuditDetailApi = (id: number | string) => {
  // 🟢 拼接 ID
  return baseRequestClient.get<any>(`${Api.Results}${id}/`);
};

/**
 * 获取违规统计概览 (如果有的话)
 */
export const getResultOverviewApi = (taskId: number | string) => {
  return baseRequestClient.get<any>(`/tasks/${taskId}/overview/`);
};

/** 仅开发用户可访问：预览结构化违规结果线索。 */
export const getViolationCluesApi = (params: any) => {
  const token = useAccessStore().accessToken;
  return baseRequestClient.get<any>('/results/clues/', {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    params,
  });
};

/** 仅开发用户可下载：任务内病历 JSON 或 ZIP。 */
export async function downloadTaskResultCasesApi(
  taskId: number | string,
): Promise<Blob> {
  const token = useAccessStore().accessToken;
  const response = await baseRequestClient.get<{ data: Blob }>(
    `/tasks/${taskId}/download-result-cases/`,
    {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      responseType: 'blob',
    },
  );
  return response.data;
}

export const pushViolationCluesApi = (data: any[]) => baseRequestClient.post('/results/push-clues/', { data });

export interface RuleFeedbackPreview {
  original_code: string;
  proposed_code: string;
  scope: 'task';
  token: string;
}

export async function previewRuleFeedbackApi(id: number, feedback: string) {
  const { data } = await baseRequestClient.post<{ data: RuleFeedbackPreview }>(
    `${Api.Results}${id}/feedback/`,
    { feedback },
    { timeout: 180_000 },
  );
  return data;
}

export async function applyRuleFeedbackApi(id: number, token: string) {
  const { data } = await baseRequestClient.post<{
    data: { status: string; task_id: number };
  }>(`${Api.Results}${id}/apply-feedback/`, { token });
  return data;
}
