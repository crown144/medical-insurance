import { flushPromises, shallowMount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { post, messageError } = vi.hoisted(() => ({ post: vi.fn(), messageError: vi.fn() }));
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock('../../../api/request', () => ({ baseRequestClient: { post }, requestClient: { post } }));
vi.mock('element-plus', () => ({
  ElMessage: { error: messageError, success: vi.fn(), warning: vi.fn() },
}));

import { useRuleFlowStore } from '../../../store/modules/ruleFlow';
import RuleCompileGenerate from './RuleCompileGenerate.vue';

describe('规则生成流程页', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers();
    setActivePinia(createPinia());
  });
  afterEach(() => vi.useRealTimers());

  it('重编译失败后不能继续使用上一次产物，也不会将占位注释当代码', async () => {
    const store = useRuleFlowStore();
    store.ruleText = '重复收费规则';
    store.artifacts = { generated_code: 'old-code' };
    store.runResult = { passed: true };
    post.mockRejectedValue({ response: { data: { message: '本地规则模型服务不可达' } } });
    const wrapper = shallowMount(RuleCompileGenerate, {
      global: { stubs: Object.fromEntries(['ElCard', 'ElButton', 'ElInput', 'ElIcon', 'ElEmpty', 'ElDrawer', 'ElTable',
        'ElTableColumn', 'ElProgress', 'ElTag', 'ElTabs', 'ElTabPane', 'ElAlert', 'ElDivider'].map((name) => [name, true])) },
    });
    await (wrapper.vm as any).handleCompile();
    await flushPromises();
    expect(store.artifacts).toBeNull();
    expect(store.runResult).toBeNull();
    expect((wrapper.vm as any).executionCode).toBe('');
    expect((wrapper.vm as any).compileProgress).not.toBe(100);
    expect(messageError).toHaveBeenCalledWith('本地规则模型服务不可达');
    wrapper.unmount();
  });
});
