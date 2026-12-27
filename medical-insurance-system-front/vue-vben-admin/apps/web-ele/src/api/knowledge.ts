import type { AxiosResponse } from 'axios';

import { downloadFileFromBlob } from '@vben/utils';

import { baseRequestClient } from '#/api/request';

export type KnowledgeKind =
  | 'drugs'
  | 'icd'
  | 'items'
  | 'operations'
  | 'vectors';
export type KnowledgeValues = Record<string, string>;
export type KnowledgeRow = KnowledgeValues & { id: string; source: string };

interface KnowledgePage {
  can_manage: boolean;
  count: number;
  results: KnowledgeRow[];
}

function assertRow(row: KnowledgeRow) {
  if (!row || typeof row.id !== 'string' || !row.id) {
    throw new Error('知识库返回的记录无效，请刷新后重试');
  }
}

export function knowledgeError(error: unknown, fallback: string) {
  // RequestClient 对非 2xx 响应直接抛出响应体。
  const data = error as { code?: string; detail?: string; message?: string };
  if (data?.code === 'ERR_CANCELED') return '';
  if (typeof data?.detail === 'string' && data.detail.trim())
    return data.detail;
  if (typeof data?.message === 'string' && data.message.trim())
    return data.message;
  return fallback;
}

export function knowledgeApi(kind: KnowledgeKind) {
  const path = `/knowledge/${kind}/`;
  const detailPath = (id: string) => `${path}${encodeURIComponent(id)}/`;

  return {
    async list(
      search: string,
      page: number,
      pageSize: number,
      signal: AbortSignal,
    ) {
      const { data } = await baseRequestClient.get<
        AxiosResponse<KnowledgePage>
      >(path, {
        params: { search, page, page_size: pageSize },
        signal,
      });
      if (
        !Number.isSafeInteger(data?.count) ||
        data.count < 0 ||
        typeof data.can_manage !== 'boolean' ||
        !Array.isArray(data.results)
      ) {
        throw new Error('知识库列表格式异常，请检查登录状态和后端版本');
      }
      data.results.forEach(assertRow);
      return data;
    },
    async detail(id: string) {
      const { data } = await baseRequestClient.get<AxiosResponse<KnowledgeRow>>(
        detailPath(id),
      );
      assertRow(data);
      return data;
    },
    async save(fields: KnowledgeValues, id?: string) {
      const { data } = id
        ? await baseRequestClient.put<AxiosResponse<KnowledgeRow>>(
            detailPath(id),
            fields,
          )
        : await baseRequestClient.post<AxiosResponse<KnowledgeRow>>(
            path,
            fields,
          );
      assertRow(data);
      return data;
    },
    async remove(ids: string[]) {
      if (ids.length === 0) return;
      const response =
        ids.length === 1
          ? await baseRequestClient.delete<AxiosResponse>(detailPath(ids[0]!))
          : await baseRequestClient.post<AxiosResponse>(`${path}bulk-delete/`, {
              ids,
            });
      if (
        response.status !== 204 &&
        (!response.data || typeof response.data !== 'object')
      ) {
        throw new Error('删除结果异常，请刷新列表核对');
      }
    },
    async importCsv(file: File) {
      const { data } = await baseRequestClient.upload<
        AxiosResponse<{ created: number }>
      >(`${path}import/`, { file });
      if (!Number.isSafeInteger(data?.created) || data.created < 0) {
        throw new Error('导入结果异常，请刷新列表核对');
      }
      return data.created;
    },
    async downloadTemplate() {
      const { data } = await baseRequestClient.get<AxiosResponse<Blob>>(
        `${path}template/`,
        { responseType: 'blob' },
      );
      if (
        !(data instanceof Blob) ||
        !data.size ||
        data.type.split(';')[0] !== 'text/csv'
      ) {
        throw new Error('模板格式异常，请检查登录状态和后端版本');
      }
      downloadFileFromBlob({ source: data, fileName: `knowledge-${kind}.csv` });
    },
  };
}
