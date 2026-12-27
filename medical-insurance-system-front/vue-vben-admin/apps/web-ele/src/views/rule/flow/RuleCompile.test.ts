import { flushPromises, shallowMount } from '@vue/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { generate, getRules, update, validate, messageError, messageSuccess, alert } = vi.hoisted(() => ({
  generate: vi.fn(), getRules: vi.fn(), update: vi.fn(), validate: vi.fn(),
  messageError: vi.fn(), messageSuccess: vi.fn(), alert: vi.fn(),
}));
vi.mock('#/api/rule', () => ({
  generateRuleApi: generate,
  getRuleList: getRules,
  updateRule: update,
  validateRuleCodeApi: validate,
  getRuleCompileErrorMessage: (error: any, fallback = '规则编译失败') => error?.response?.data?.message || error?.message || fallback,
}));
vi.mock('element-plus', () => ({
  ElMessage: { error: messageError, success: messageSuccess, warning: vi.fn() },
  ElMessageBox: { alert },
}));

import RuleCompile from './RuleCompile.vue';

const code = 'def execute_rule(ctx):\n    return submit_result(is_applicable=False)';
const mountCompile = () => shallowMount(RuleCompile, {
  global: {
    stubs: Object.fromEntries(['ElCard', 'ElInput', 'ElButton', 'ElTag', 'ElEmpty', 'ElPagination'].map((name) => [name, true])),
    directives: { loading: () => {} },
  },
});

describe('规则编译页面', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.spyOn(console, 'error').mockImplementation(() => {});
    getRules.mockResolvedValue({ count: 2, results: [
      { id: 1, ruleId: 'A', drugName: '规则甲', description: '甲描述' },
      { id: 2, ruleId: 'B', drugName: '规则乙', description: '乙描述' },
    ] });
  });
  afterEach(() => vi.restoreAllMocks());

  it('编译期间切换到乙规则，不会把甲的生成代码写回乙', async () => {
    let resolve!: (value: any) => void;
    generate.mockReturnValue(new Promise((done) => { resolve = done; }));
    const wrapper = mountCompile();
    await flushPromises();
    const vm = wrapper.vm as any;
    const request = vm.handleCompile();
    vm.handleSelectRule(vm.list[1]);
    resolve({ generated_code: code, validation: { valid: true } });
    await request;
    expect(vm.generatedCode).toBe('');
    expect(vm.canSave).toBe(false);
    await vm.handleSave();
    expect(update).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it('后端编译失败时展示具体原因并禁止保存', async () => {
    generate.mockRejectedValue(new Error('规则编译模型连接失败'));
    const wrapper = mountCompile();
    await flushPromises();
    const vm = wrapper.vm as any;
    await vm.handleCompile();
    expect(messageError).toHaveBeenCalledWith('规则编译模型连接失败');
    expect(vm.canSave).toBe(false);
    expect(messageSuccess).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it('代码校验失败时不弹出原来的测试通过提示', async () => {
    generate.mockResolvedValue({ generated_code: code, validation: { valid: true } });
    validate.mockResolvedValue({ valid: false, errors: ['missing execute_rule function'] });
    const wrapper = mountCompile();
    await flushPromises();
    const vm = wrapper.vm as any;
    await vm.handleCompile();
    await vm.handleTest();
    expect(validate).toHaveBeenCalledWith(code);
    expect(messageError).toHaveBeenCalledWith('missing execute_rule function');
    expect(alert).not.toHaveBeenCalled();
    wrapper.unmount();
  });
});
