// 主号用于定位结果。多次住院时展示顺序由后端按就诊时间给出。
export function visitIds(result: {
  hospitalization_id: string;
  hospitalization_ids?: string[];
}): string[] {
  const visits = Array.isArray(result.hospitalization_ids)
    ? result.hospitalization_ids
    : [];
  return [...new Set([...visits, result.hospitalization_id].filter(Boolean))];
}
