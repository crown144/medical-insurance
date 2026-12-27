import type { AxiosResponse } from 'axios';

import { downloadFileFromBlob } from '@vben/utils';

import { baseRequestClient } from '#/api/request';

// The backend model call has a 120s budget. Allow time for its structured error
// or validation result to reach the browser before Axios aborts the request.
const LLM_REQUEST_TIMEOUT = 150_000;

export interface RuleItem {
  id: number;
  ruleId: string;
  drug_name: string;
  drugName?: string;
  type: string;
  description: string;
  enabled: boolean;
  rule_code?: string | null;
  logicExpression?: string;
  created_at?: string;
  updated_at?: string;
}

export interface RuleGenerateResult {
  generated_code: string;
  finish_reason?: string;
  llm_config?: Record<string, any>;
  raw_output?: any;
  rule_snapshot?: Record<string, any>;
  rule_text: string;
  runtime_label?: string;
  runtime_mode?: string;
  system_prompt?: string;
  tool_schema?: Record<string, any>;
  validation?: { errors?: string[]; valid?: boolean };
}

export function getRuleCompileErrorMessage(error: any, fallback = '规则编译失败'): string {
  const payload = error?.response?.data;
  const message = payload?.message || payload?.detail;
  if (typeof message === 'string' && message.trim()) return message;
  if (['ECONNABORTED', 'ETIMEDOUT'].includes(error?.code)) {
    return '规则编译请求超时，请稍后重试';
  }
  return typeof error?.message === 'string' && error.message.trim()
    ? error.message
    : fallback;
}

export async function getRuleList(params: any) {
  const response = await baseRequestClient.get<any>('/rules/', { params });
  return response.data;
}

export async function downloadRuleExportApi() {
  const { data } = await baseRequestClient.get<AxiosResponse<Blob>>(
    '/rules/export/',
    { responseType: 'blob' },
  );
  if (!(data instanceof Blob) || !data.size || data.type.split(';')[0] !== 'application/json') {
    throw new Error('规则导出文件格式异常');
  }
  downloadFileFromBlob({ source: data, fileName: 'audit-rules.json' });
}

export function toggleRuleStatus(id: number | string, enabled: boolean) {
  return baseRequestClient.request(`/rules/${id}/`, {
    data: { enabled },
    method: 'PATCH',
  });
}

export function deleteRule(id: number | string) {
  return baseRequestClient.delete(`/rules/${id}/`);
}

export function createRule(data: Partial<RuleItem>) {
  return baseRequestClient.post('/rules/', data);
}

export function updateRule(id: number | string, data: Partial<RuleItem>) {
  return baseRequestClient.put(`/rules/${id}/`, data);
}

export async function generateRuleApi(ruleText: string) {
  try {
    const response = await baseRequestClient.post<any>(
      '/rules/agenta/generate/',
      { rule_text: ruleText },
      { timeout: LLM_REQUEST_TIMEOUT },
    );
    const payload = response.data;
    if (payload?.code !== 0) {
      throw new Error(payload?.message || '规则编译响应格式异常');
    }
    const result = payload.result as RuleGenerateResult;
    if (typeof result?.generated_code !== 'string' || !result.generated_code.trim()) {
      throw new Error('模型未返回规则代码');
    }
    if (result.validation?.valid !== true) {
      const details = result.validation?.errors?.join('；');
      throw new Error(details ? `规则代码校验失败：${details}` : '规则代码未通过校验，请重新编译');
    }
    return result;
  } catch (error) {
    throw new Error(getRuleCompileErrorMessage(error));
  }
}

export async function validateRuleCodeApi(ruleCode: string) {
  const response = await baseRequestClient.post<any>('/rules/agenta/validate/', {
    rule_code: ruleCode,
  });
  return response.data?.result;
}

export async function runGeneratedRuleApi(ruleText: string, caseJson: any) {
  const response = await baseRequestClient.post<any>(
    '/rules/agenta/run/',
    {
      case_json: caseJson,
      rule_text: ruleText,
    },
    { timeout: LLM_REQUEST_TIMEOUT },
  );
  return response.data?.result;
}

export async function importGeneratedRuleApi(data: {
  description: string;
  drugName: string;
  ruleCode: string;
  ruleId?: string;
  status: boolean;
  type: string;
}) {
  const response = await baseRequestClient.post<any>(
    '/rules/agenta/import/',
    {
      description: data.description,
      drugName: data.drugName,
      ruleCode: data.ruleCode,
      ruleId: data.ruleId,
      status: data.status,
      type: data.type,
    },
    { timeout: LLM_REQUEST_TIMEOUT },
  );
  return response.data?.result;
}
