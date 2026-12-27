import type { KnowledgeValues } from '#/api/knowledge';

export interface KnowledgeField {
  key: string;
  label: string;
  width?: number;
  required?: boolean;
  section?: string;
  detailOnly?: boolean;
  control?: 'date' | 'radio' | 'textarea';
  options?: string[];
  placeholder?: string;
}

export function fieldValues(
  fields: KnowledgeField[],
  row: KnowledgeValues = {},
) {
  // 仅发送本目录定义的可写字段，保留空值以支持清除字段。
  return Object.fromEntries(
    fields.map(({ key, options }) => [
      key,
      row[key]?.trim() ?? options?.[0] ?? '',
    ]),
  ) as KnowledgeValues;
}
