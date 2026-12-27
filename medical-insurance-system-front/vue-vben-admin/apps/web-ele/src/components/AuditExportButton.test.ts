import { flushPromises, mount } from '@vue/test-utils';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import AuditExportButton from './AuditExportButton.vue';
import CaseIssuesButton from './CaseIssuesButton.vue';
import TaskRuleIssues from './TaskRuleIssues.vue';

const { get, save, error } = vi.hoisted(() => ({
  get: vi.fn(),
  save: vi.fn(),
  error: vi.fn(),
}));
vi.mock('../api/request', () => ({ baseRequestClient: { get } }));
vi.mock('@vben/utils', () => ({ downloadFileFromBlob: save }));
vi.mock('element-plus', () => ({ ElMessage: { error } }));

const global = {
  stubs: {
    ElButton: { template: '<button><slot /></button>' },
    ElDialog: { template: '<div><slot /></div>' },
    ElPagination: true,
    ElSelectV2: true,
    ElInput: true,
  },
};
const blob = new Blob(['workbook'], {
  type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
});
const props = { taskId: 55, taskName: '核查任务' };

describe('病例问题 Excel 导出', () => {
  beforeEach(() => vi.resetAllMocks());

  it.each([true, false])('仅在点击导出时下载当前任务，保存过逐项报错 %s', async (hasRows) => {
    const issues = hasRows
      ? [{ rule_id: 'R1', reason: '报错', hospitalization_ids: ['A'] }]
      : [];
    get.mockResolvedValueOnce({ data: { rule_issues: issues } })
      .mockResolvedValueOnce({ data: blob });
    const dialog = mount(CaseIssuesButton, { props, global });
    await dialog.get('button').trigger('click');
    await flushPromises();
    expect(get).toHaveBeenCalledTimes(1);
    expect(dialog.findAll('button').map((b) => b.text())).toEqual([
      '病例问题',
      '下载全部报错 Excel',
    ]);
    const button = dialog.getComponent(AuditExportButton);
    if (hasRows) expect(button.get('button').element.closest('.issue-actions')).toBeTruthy();
    await button.get('button').trigger('click');
    await flushPromises();
    expect(get).toHaveBeenLastCalledWith('/tasks/55/rule-issues/export/', expect.objectContaining({
      responseType: 'blob',
    }));
    expect(save).toHaveBeenCalledWith({ source: blob, fileName: '报错与核查_任务55.xlsx' });
    dialog.unmount();
  });

  it('筛选时保留原下载位置，筛选 CSV 只含匹配病例，完整核查不带筛选条件', async () => {
    const wrapper = mount(TaskRuleIssues, {
      props: {
        taskId: '55', taskName: '核查任务', hospitalQuery: '001',
        issues: [{ rule_id: 'R1', reason: '错误', name: '示例', type: '其他', hospitalization_ids: ['001', '002'] }],
      },
      global,
    });
    const buttons = wrapper.findAll('.issue-actions button');
    expect(buttons.map((b) => b.text())).toEqual(['下载筛选结果', '下载全部报错 Excel']);
    await buttons[0]!.trigger('click');
    const filtered = save.mock.calls[0]![0];
    expect(filtered.fileName).toMatch(/筛选结果\.csv$/);
    expect(await filtered.source.text()).toContain('001');
    expect(await filtered.source.text()).not.toContain('002');
    expect(get).not.toHaveBeenCalled();
    get.mockResolvedValueOnce({ data: blob });
    await buttons[1]!.trigger('click');
    await flushPromises();
    expect(get.mock.calls[0]![0]).toBe('/tasks/55/rule-issues/export/');
    expect(get.mock.calls[0]![1].params).toBeUndefined();
    expect(save.mock.calls[1]![0].fileName).toMatch(/\.xlsx$/);
    wrapper.unmount();
  });

  it('阻止重复提交，切换任务时取消旧下载', async () => {
    let resolve: (data: any) => void = () => {};
    get.mockReturnValueOnce(new Promise((done) => { resolve = done; }));
    const wrapper = mount(AuditExportButton, { props, global });
    await wrapper.get('button').trigger('click');
    await wrapper.get('button').trigger('click');
    expect(get).toHaveBeenCalledTimes(1);
    await wrapper.setProps({ taskId: 58 });
    expect(get.mock.calls[0]![1].signal.aborted).toBe(true);
    resolve({ data: blob });
    await flushPromises();
    expect(save).not.toHaveBeenCalled();
    expect(error).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it('服务端返回异常时提示重试，避免把登录页保存为 Excel', async () => {
    get.mockResolvedValueOnce({ data: new Blob(['login'], { type: 'text/html' }) })
      .mockRejectedValueOnce({ response: { status: 409 } })
      .mockResolvedValueOnce({ data: blob });
    const wrapper = mount(AuditExportButton, { props, global });
    for (const message of ['重试', '状态已变化']) {
      await wrapper.get('button').trigger('click');
      await flushPromises();
      expect(error).toHaveBeenLastCalledWith(expect.stringContaining(message));
      expect(save).not.toHaveBeenCalled();
    }
    await wrapper.get('button').trigger('click');
    await flushPromises();
    expect(save).toHaveBeenCalledTimes(1);
    wrapper.unmount();
  });
});
