import { flushPromises, shallowMount } from '@vue/test-utils';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { createTask, getRules, searchCases } = vi.hoisted(() => ({
  createTask: vi.fn(),
  getRules: vi.fn(),
  searchCases: vi.fn(),
}));

vi.mock('../../api/task', () => ({
  createTaskApi: createTask,
  getRuleListApi: getRules,
  searchInhosApi: searchCases,
}));
vi.mock('vue-router', () => ({ useRouter: () => ({ back: vi.fn() }) }));
vi.mock('element-plus', async (importOriginal) => ({
  ...(await importOriginal<typeof import('element-plus')>()),
  ElMessage: { error: vi.fn(), info: vi.fn(), success: vi.fn(), warning: vi.fn() },
}));

import TaskExecutionAddNewTask from './TaskExecutionAddNewTask.vue';

const searchResult = {
  count: 1,
  inhos_numbers: ['VISIT-1'],
  limit: 500,
  success: true,
  truncated: false,
};

const mountForm = () => shallowMount(TaskExecutionAddNewTask, {
  global: {
    directives: { loading: () => {} },
    stubs: { ElCollapseTransition: { template: '<section><slot /></section>' } },
  },
});

describe('新增审核任务的病历来源', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    createTask.mockResolvedValue({});
    getRules.mockResolvedValue([]);
    searchCases.mockResolvedValue(searchResult);
  });

  it('用机构和病种查询海南病例，提交时保留病历来源与已有规则', async () => {
    const wrapper = mountForm();
    await flushPromises();
    const vm = wrapper.vm as any;
    Object.assign(vm.form, {
      name: '海南病例审核',
      data_source: 'hainan_emr',
      mdc_org_cd: ' ORG-1 ',
      dss_nm: ' 示例病种 ',
      discharge_date_start: '2026-11',
      drug_name: '上一个数据源的药名',
      selected_rule_ids: [9],
    });

    await vm.searchInhosNumbers();
    expect(searchCases).toHaveBeenCalledWith({
      data_source: 'hainan_emr',
      dss_nm: '示例病种',
      mdc_org_cd: 'ORG-1',
      start_date: '2026-11',
    });
    vm.selectAllInhosNumbers();
    await vm.createTask();
    expect(createTask).toHaveBeenCalledWith(expect.objectContaining({
      data_source: 'hainan_emr',
      dss_nm: '示例病种',
      hospitalization_ids: ['VISIT-1'],
      mdc_org_cd: 'ORG-1',
      rule_ids: [9],
      selectedSchemas: ['超限定用药'],
    }));
    wrapper.unmount();
  });

  it('切换病历来源会清除跨库选择并丢弃尚未返回的旧查询', async () => {
    let finishSearch!: (result: typeof searchResult) => void;
    searchCases.mockReturnValueOnce(new Promise((resolve) => { finishSearch = resolve; }));
    const wrapper = mountForm();
    const vm = wrapper.vm as any;
    Object.assign(vm.form, {
      mdc_org_cd: 'ORG-1',
      drug_name: '示例药名',
      hospitalization_ids: ['LEGACY-VISIT'],
    });

    const pendingSearch = vm.searchInhosNumbers();
    expect(searchCases).toHaveBeenCalledWith({ mdc_org_cd: 'ORG-1', drug_name: '示例药名' });
    vm.form.data_source = 'hainan_emr';
    finishSearch(searchResult);
    await pendingSearch;

    expect(vm.form.hospitalization_ids).toEqual([]);
    expect(vm.inhosSearchResults).toEqual([]);
    wrapper.unmount();
  });

  it('分解住院与挂床住院分别选规则，共用同一任务的住院号', async () => {
    getRules.mockImplementation(({ type__in }) => Promise.resolve([
      { id: type__in === '分解住院' ? 71 : 72, type: type__in, drug_name: type__in },
    ]));
    const wrapper = mountForm();
    await flushPromises();
    const vm = wrapper.vm as any;
    Object.assign(vm.form, {
      name: '跨住院审核',
      mdc_org_cd: 'ORG-1',
      hospitalization_ids: ['VISIT-1', 'VISIT-2'],
    });
    Object.assign(vm.detectionSchemes, {
      overLimit: false,
      splitAdmission: true,
      hangingBed: true,
    });
    await flushPromises();
    for (const type__in of ['分解住院', '挂床住院']) {
      expect(getRules).toHaveBeenCalledWith(expect.objectContaining({
        type__in, view: 'selector', paginate: 'false',
      }));
    }
    await vm.createTask();
    expect(createTask).not.toHaveBeenCalled();
    for (const table of wrapper.findAllComponents({ name: 'ElTable' })) {
      table.vm.$emit('selection-change', table.props('data'));
    }
    vm.form.hospitalization_ids = ['VISIT-1', ' VISIT-1 '];
    await vm.createTask();
    expect(createTask).not.toHaveBeenCalled();
    vm.form.hospitalization_ids = ['VISIT-1', 'VISIT-2'];
    await vm.createTask();
    expect(createTask).toHaveBeenCalledWith(expect.objectContaining({
      hospitalization_ids: ['VISIT-1', 'VISIT-2'],
      selectedSchemas: ['挂床住院', '分解住院'],
      rule_ids: [72, 71],
    }));
    wrapper.unmount();
  });
});
