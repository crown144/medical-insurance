import { shallowMount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../../api/request', () => ({
  baseRequestClient: { post: vi.fn() }, requestClient: { post: vi.fn() },
}));
vi.mock('element-plus', () => ({
  ElMessage: { error: vi.fn(), success: vi.fn(), warning: vi.fn() },
  ElMessageBox: { confirm: vi.fn() },
  ElLoading: { service: vi.fn() },
}));

import { useRuleFlowStore } from '../../../store/modules/ruleFlow';
import RuleTestRun from './RuleTestRun.vue';

const mountRun = () => shallowMount(RuleTestRun, {
  global: { stubs: Object.fromEntries(['ElCard', 'ElCol', 'ElRow', 'ElButton', 'ElIcon', 'ElAlert', 'ElCollapse',
    'ElCollapseItem', 'ElDialog', 'ElDivider', 'ElInput', 'ElProgress', 'ElTable',
    'ElTableColumn', 'ElTag', 'ElTimeline', 'ElTimelineItem', 'ElTabs', 'ElTabPane'].map((name) => [name, true])) },
});

describe('执行校验页面的病例 JSON 展示', () => {
  beforeEach(() => setActivePinia(createPinia()));

  it('合法 JSON 正常显示并高亮证据，不再误报 JSON 格式错误；键和值保持 HTML 转义', () => {
    const attack = '<img src=x onerror="window.__xss=1"><script>window.__xss=2</script>';
    const store = useRuleFlowStore();
    store.caseJsonText = JSON.stringify({ [attack]: attack, 项目名称: '乌司他丁' });
    const wrapper = mountRun();
    const vm = wrapper.vm as any;
    vm.highlightPaths.add('$.项目名称');
    const html = vm.displayJsonHtml;
    expect(html).not.toContain('JSON 格式错误');
    const root = document.createElement('div');
    root.innerHTML = html;
    expect(root.querySelector('img, script, svg, iframe')).toBeNull();
    expect(root.textContent).toContain(attack);
    expect(root.querySelector('mark')?.textContent).toBe('"乌司他丁"');
    wrapper.unmount();
  });

  it('只有无效的 JSON 文本显示格式错误提示', () => {
    useRuleFlowStore().caseJsonText = '{broken';
    const wrapper = mountRun();
    expect((wrapper.vm as any).displayJsonHtml).toContain('JSON 格式错误');
    wrapper.unmount();
  });
});
