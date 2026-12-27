import { flushPromises, shallowMount } from '@vue/test-utils';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { h } from 'vue';

import AuditDetail from './AuditDetail.vue';

const { getPatientCase, getTaskResultList } = vi.hoisted(() => ({
  getPatientCase: vi.fn(),
  getTaskResultList: vi.fn(),
}));

vi.mock('vue-router', () => ({
  useRoute: () => ({
    query: { taskId: '12', hospitalizationId: 'case-1', resultId: '2' },
  }),
  useRouter: () => ({}),
}));
vi.mock('#/api/request', () => ({
  baseRequestClient: { get: getPatientCase },
}));
vi.mock('#/api/result', () => ({ getTaskResultListApi: getTaskResultList }));
vi.mock('element-plus', () => ({
  ElButton: { name: 'ElButton' },
  ElEmpty: { name: 'ElEmpty' },
  ElIcon: {},
  ElMessage: { info: vi.fn() },
  ElTag: {},
}));

function mountAuditDetail() {
  return shallowMount(AuditDetail, {
    global: {
      directives: { loading: () => {} },
      stubs: {
        ElButton: { template: '<button><slot /></button>' },
        ElEmpty: {
          props: { description: String },
          setup: (props: { description?: string }) => () =>
            h('p', props.description),
        },
      },
    },
  });
}

describe('结果审计详情', () => {
  beforeEach(() => vi.resetAllMocks());

  it('通过统一请求客户端加载病历和所有违规分页', async () => {
    getPatientCase.mockResolvedValue({ data: { 诊断: '示例诊断' } });
    getTaskResultList
      .mockResolvedValueOnce({
        data: {
          next: 'http://backend.internal/api/results/?page=2',
          results: [{ id: 1, reason: '第一页违规' }],
        },
      })
      .mockResolvedValueOnce({
        data: { next: null, results: [{ id: 2, reason: '第二页违规' }] },
      });

    const wrapper = mountAuditDetail();

    try {
      await flushPromises();

      const filters = { task_id: '12', hospitalization_id: 'case-1' };
      expect(getPatientCase).toHaveBeenCalledExactlyOnceWith(
        '/cases/patient-case/',
        { params: filters },
      );
      expect(getTaskResultList.mock.calls).toEqual([
        [{ ...filters, page: 1 }],
        [{ ...filters, page: 2 }],
      ]);
      expect(wrapper.text()).toContain('第一页违规');
      expect(wrapper.text()).toContain('第二页违规');
      expect(wrapper.text()).toContain('示例诊断');
    } finally {
      wrapper.unmount();
    }
  });

  it('请求失败时显示加载失败提示并隐藏数量', async () => {
    getPatientCase.mockRejectedValue(new Error('request failed'));
    getTaskResultList.mockRejectedValue(new Error('request failed'));

    const wrapper = mountAuditDetail();

    try {
      await flushPromises();

      expect(wrapper.find('.panel-badge').exists()).toBe(false);
      expect(wrapper.text()).toContain('违规条目加载失败');
      expect(wrapper.text()).toContain('病历加载失败');
      expect(wrapper.text()).not.toContain('暂无违规数据');
      expect(wrapper.text()).not.toContain('暂无病历数据或加载失败');
      expect(wrapper.text()).not.toContain('行)');
    } finally {
      wrapper.unmount();
    }
  });

  it('按结果 ID 选中多次住院，切换时只重取对应病历，旧请求不覆盖新选择', async () => {
    getPatientCase.mockResolvedValue({ data: { 病历: '后次住院' } });
    getTaskResultList.mockResolvedValue({ data: { results: [
      { id: 1, hospitalization_id: 'case-1', reason: '单次违规' },
      {
        id: 2, reason: '多次违规', has_feedback_code: true,
        rule: { id: 7, drug_name: '分解住院', rule_code: 'days >= 5' },
        hospitalization_id: 'case-1', hospitalization_ids: ['case-0', 'case-1'],
      },
    ] } });
    const wrapper = mountAuditDetail();
    try {
      await flushPromises();
      expect(wrapper.get('.violation-card.active').text()).toContain('多次违规');
      expect(wrapper.get('.task-rule pre').text()).toBe('days >= 5');
      const buttons = wrapper.findAll('.visit-switcher button');
      expect(buttons.map((button) => button.text())).toEqual(['case-0', 'case-1']);
      expect(buttons[1]!.attributes('aria-pressed')).toBe('true');
      let complete!: (value: unknown) => void;
      getPatientCase.mockReturnValueOnce(new Promise((resolve) => { complete = resolve; }));
      await buttons[0]!.trigger('click');
      expect(getPatientCase).toHaveBeenLastCalledWith('/cases/patient-case/', {
        params: { task_id: '12', hospitalization_id: 'case-0' },
      });
      expect(wrapper.text()).not.toContain('后次住院');
      await buttons[1]!.trigger('click');
      complete({ data: { 病历: '过期请求' } });
      await flushPromises();
      expect(wrapper.text()).toContain('后次住院');
      expect(wrapper.text()).not.toContain('过期请求');
      getPatientCase.mockResolvedValueOnce({ data: { 病历: '前次住院' } });
      await buttons[0]!.trigger('click');
      await flushPromises();
      expect(wrapper.text()).toContain('前次住院');
      await wrapper.get('.violation-card').trigger('click');
      await flushPromises();
      expect(wrapper.find('.visit-switcher').exists()).toBe(false);
      expect(wrapper.text()).toContain('后次住院');
      expect(getTaskResultList).toHaveBeenCalledTimes(1);
    } finally {
      wrapper.unmount();
    }
  });

  it('反馈绑定当前结果，重算后自动刷新并清除已消失的违规', async () => {
    vi.useFakeTimers();
    getPatientCase
      .mockResolvedValueOnce({ data: { 病历: '后次住院' } })
      .mockResolvedValueOnce({ data: { status: 'running' } })
      .mockResolvedValueOnce({ data: { status: 'completed', summary: '共发现 0 项违规' } })
      .mockResolvedValueOnce({ data: { 病历: '刷新病历' } });
    getTaskResultList
      .mockResolvedValueOnce({ data: { results: [
        { id: 1, reason: '第一条违规' },
        { id: 2, reason: '第二条违规', rule: { id: 17, drug_name: '分解住院' } },
      ] } })
      .mockResolvedValueOnce({ data: { results: [] } });
    const wrapper = mountAuditDetail();
    try {
      await flushPromises();
      await wrapper.get('.list-panel button').trigger('click');
      const dialog = wrapper.getComponent({ name: 'RuleFeedbackDialog' });
      expect(dialog.props()).toMatchObject({ resultId: 2, taskId: '12', ruleName: '分解住院' });
      dialog.vm.$emit('queued');
      await flushPromises();
      expect(getPatientCase).toHaveBeenLastCalledWith('/tasks/12/', { params: { include_rules: 'false' } });
      expect(wrapper.text()).toContain('正在重新计算');
      expect(wrapper.get('.list-panel button').attributes('disabled')).toBeDefined();
      await vi.advanceTimersByTimeAsync(3000);
      await flushPromises();
      expect(wrapper.text()).toContain('共发现 0 项违规');
      expect(wrapper.text()).toContain('暂无违规数据');
      expect(wrapper.text()).toContain('刷新病历');
      expect(wrapper.text()).not.toContain('第二条违规');
      expect(getTaskResultList).toHaveBeenCalledTimes(2);
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      wrapper.unmount();
      vi.useRealTimers();
    }
  });
});
