import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { post } = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('../../api/request', () => ({ baseRequestClient: { post }, requestClient: { post } }));

import { useRuleFlowStore } from './ruleFlow';

describe('批量规则编译失败状态', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setActivePinia(createPinia());
  });

  it('重编译失败时清空原有代码，校验失败行不得进入成功状态', async () => {
    const store = useRuleFlowStore();
    store.batchRules = [{ rule: '重复收费', status: 'success', artifacts: { generated_code: 'old-code' } }];
    post.mockResolvedValue({ data: { code: 0, result: {
      generated_code: 'def execute_rule(ctx): return True',
      validation: { valid: false, errors: ['missing return submit_result(...)'] },
    } } });
    await store.runBatchCompile();
    expect(store.batchRules[0].status).toBe('error');
    expect(store.batchRules[0].artifacts).toBeNull();
    expect(store.batchRules[0].error).toContain('missing return submit_result(...)');
  });
});
