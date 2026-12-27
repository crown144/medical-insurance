import type { Component } from 'vue';

import { markRaw } from 'vue';

import { flushPromises, mount } from '@vue/test-utils';
import ElementPlus, { ElMessage, ElMessageBox } from 'element-plus';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { knowledgeApi } from '#/api/knowledge';

import ICDCode from './code/ICDCode.vue';
import OperationCode from './code/OperationCode.vue';
import DrugKnowledge from './DrugKnowledge.vue';
import ItemKnowledge from './ItemKnowledge.vue';
import KnowledgeCatalog from './KnowledgeCatalog.vue';
import VectorKnowledge from './VectorKnowledge.vue';

const { client, download } = vi.hoisted(() => ({
  client: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
    upload: vi.fn(),
  },
  download: vi.fn(),
}));
vi.mock('#/api/request', () => ({ baseRequestClient: client }));
vi.mock('@vben/utils', () => ({ downloadFileFromBlob: download }));

const example = {
  id: '1',
  source: '手工新增',
  name: '测试项目',
  chargeCode: '001',
};
const lists = (results: unknown[], mayEdit = true, count = results.length) => ({
  data: { count, can_manage: mayEdit, results },
});

async function render(component: Component, data = lists([])) {
  client.get.mockResolvedValue(data);
  const wrapper = mount(component, { global: { plugins: [ElementPlus] } });
  await flushPromises();
  const vm = wrapper.getComponent(KnowledgeCatalog).vm as any;
  return { wrapper, vm };
}

beforeEach(() => {
  vi.resetAllMocks();
  // happy-dom 使用私有字段，保持观察器为原生对象以免被表格的 ref 代理。
  vi.stubGlobal(
    'MutationObserver',
    class extends MutationObserver {
      constructor(callback: MutationCallback) {
        super(callback);
        markRaw(this);
      }
    },
  );
  vi.spyOn(ElMessage, 'success').mockImplementation(vi.fn());
  vi.spyOn(ElMessage, 'warning').mockImplementation(vi.fn());
  vi.spyOn(ElMessage, 'error').mockImplementation(vi.fn());
  vi.spyOn(ElMessageBox, 'confirm').mockImplementation(
    vi.fn().mockResolvedValue('confirm'),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('知识库页面', () => {
  it.each([
    ['items', ItemKnowledge, 15],
    ['drugs', DrugKnowledge, 19],
    ['operations', OperationCode, 11],
    ['icd', ICDCode, 11],
    ['vectors', VectorKnowledge, 4],
  ] as const)(
    '从 %s 拉取分页列表，新增表单覆盖所有业务字段',
    async (kind, page, count) => {
      const { vm, wrapper } = await render(page);
      expect(client.get).toHaveBeenCalledWith(`/knowledge/${kind}/`, {
        params: { search: '', page: 1, page_size: 20 },
        signal: expect.any(AbortSignal),
      });
      expect(vm.rows).toEqual([]);
      await vm.openRecord();
      expect(Object.keys(vm.form)).toHaveLength(count);
      await vm.save();
      expect(client.post).not.toHaveBeenCalled();
      expect(ElMessage.warning).toHaveBeenCalled();
      wrapper.unmount();
    },
  );

  it('普通用户能读完整手术详情，不能维护或导入', async () => {
    const row = {
      id: 'B',
      source: 'CSV 导入',
      name: '测试手术',
      code: '001',
      mainCode: '01',
    };
    const { wrapper, vm } = await render(OperationCode, lists([row], false));
    expect(wrapper.text()).toContain('测试手术');
    expect(wrapper.text()).not.toMatch(/编辑|新增|删除|导入 CSV|下载模板/);
    expect(wrapper.find('input[type=file]').exists()).toBe(false);
    client.get.mockResolvedValueOnce({ data: { ...row, mainCode: '02' } });
    await vm.openRecord(row, true);
    await flushPromises();
    expect(client.get).toHaveBeenLastCalledWith('/knowledge/operations/B/');
    expect(vm.original.mainCode).toEqual('02');
    expect(document.body.textContent).toContain('主操作元码');
    await vm.save();
    await vm.remove(row);
    expect(client.put).not.toHaveBeenCalled();
    expect(client.delete).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it('项目可只填收费编码，更新仅发送可写字段，错误保留表单', async () => {
    const { wrapper, vm } = await render(ItemKnowledge, lists([example]));
    await vm.openRecord();
    vm.form.name = example.name;
    await vm.save();
    expect(client.post).not.toHaveBeenCalled();
    vm.form.chargeCode = example.chargeCode;
    client.post.mockRejectedValueOnce({ detail: '编码重复' });
    await vm.save();
    expect(ElMessage.error).toHaveBeenCalledWith('编码重复');
    expect(vm.dialogVisible).toBe(true);
    client.post.mockResolvedValueOnce({ data: example });
    await vm.save();
    expect(vm.dialogVisible).toBe(false);
    expect(client.post).toHaveBeenCalledWith(
      '/knowledge/items/',
      expect.objectContaining({
        name: example.name,
        chargeCode: '001',
        code: '',
      }),
    );
    client.get.mockResolvedValueOnce({ data: example });
    await vm.openRecord(example);
    vm.form.name = '更新';
    client.put.mockResolvedValueOnce({ data: example });
    await vm.save();
    const [path, body] = client.put.mock.calls[0]!;
    expect(path).toBe('/knowledge/items/1/');
    expect(body.name).toBe('更新');
    expect(body).not.toHaveProperty('source');
    expect(body).not.toHaveProperty('id');
    wrapper.unmount();
  });

  it('医保目录外药品正确显示状态，可按固定备注保存空名称', async () => {
    const row = {
      id: 'D',
      source: '药品库',
      drugCode: '001',
      insuranceRemark: '该药品不在国家医保药品目录',
    };
    const { wrapper, vm } = await render(DrugKnowledge, lists([row]));
    expect(wrapper.text()).toContain('国家医保目录外');
    client.get.mockResolvedValueOnce({ data: row });
    await vm.openRecord(row);
    vm.form.insuranceRemark = '';
    await vm.save();
    expect(client.put).not.toHaveBeenCalled();
    vm.form.insuranceRemark = row.insuranceRemark;
    client.put.mockResolvedValueOnce({ data: row });
    await vm.save();
    expect(client.put).toHaveBeenCalledWith(
      '/knowledge/drugs/D/',
      expect.objectContaining({
        insuranceName: '',
        regName: '',
        insuranceRemark: row.insuranceRemark,
      }),
    );
    wrapper.unmount();
  });

  it('编辑知识内容后要求更新或清空向量，并阻止非法 JSON 或非数值数组', async () => {
    const row = {
      id: 'VEC-1',
      knowledgeType: '医保药品',
      content: '甲',
      vector: '[1,2]',
    };
    const { wrapper, vm } = await render(VectorKnowledge, lists([row]));
    client.get.mockResolvedValueOnce({ data: row });
    await vm.openRecord(row);
    vm.form.content = '乙';
    for (const value of ['[1,2]', '...', '[]', '[true]', '[1e309]']) {
      vm.form.vector = value;
      await vm.save();
    }
    expect(client.put).not.toHaveBeenCalled();
    vm.form.vector = '';
    vm.form.effectiveTime = null;
    client.put.mockResolvedValueOnce({ data: row });
    await vm.save();
    expect(client.put).toHaveBeenCalledWith('/knowledge/vectors/VEC-1/', {
      content: '乙',
      knowledgeType: '医保药品',
      effectiveTime: '',
      vector: '',
    });
    wrapper.unmount();
  });

  it('搜索与分页使用服务器结果，迟到的请求不会覆盖新列表', async () => {
    const { wrapper, vm } = await render(
      ItemKnowledge,
      lists([example], true, 1500),
    );
    let complete!: (value: unknown) => void;
    client.get.mockImplementationOnce(
      () =>
        new Promise((done) => {
          complete = done;
        }),
    );
    const first = vm.load(2);
    vm.keyword = '  001  ';
    vm.select([example]);
    const newer = { ...example, id: 'new' };
    client.get.mockResolvedValueOnce(lists([newer], true, 180));
    await vm.load(3, 50);
    complete(lists([example]));
    await first;
    expect(client.get).toHaveBeenLastCalledWith('/knowledge/items/', {
      params: { search: '001', page: 3, page_size: 50 },
      signal: expect.any(AbortSignal),
    });
    expect(vm.rows).toEqual([newer]);
    expect(vm.selected).toEqual([]);
    expect(vm.total).toBe(180);
    wrapper.unmount();
  });

  it('删除最后一页后回退，批删只提交选中的记录', async () => {
    const { wrapper, vm } = await render(
      ItemKnowledge,
      lists([example], true, 21),
    );
    await vm.load(2);
    client.delete.mockResolvedValueOnce({ status: 204 });
    client.get
      .mockResolvedValueOnce(lists([], true, 20))
      .mockResolvedValueOnce(lists([example], true, 20));
    await vm.remove(example);
    expect(client.delete).toHaveBeenCalledWith('/knowledge/items/1/');
    expect(vm.page).toEqual(1);
    vm.select([example, { ...example, id: '2' }]);
    client.post.mockResolvedValueOnce({ data: { deleted: 2 } });
    await vm.remove();
    expect(client.post).toHaveBeenCalledWith('/knowledge/items/bulk-delete/', {
      ids: ['1', '2'],
    });
    expect(vm.selected).toEqual([]);
    wrapper.unmount();
  });

  it('管理员通过带认证的请求客户端导入 CSV，成功后刷新列表', async () => {
    const { wrapper, vm } = await render(ICDCode);
    const file = new File(['诊断代码,诊断名称\n001,示例'], 'icd.csv');
    client.upload.mockResolvedValueOnce({ data: { created: 1 } });
    await vm.importCsv({ target: { files: [file] } });
    expect(client.upload).toHaveBeenCalledWith('/knowledge/icd/import/', {
      file,
    });
    expect(client.get).toHaveBeenCalledTimes(2);
    expect(ElMessage.success).toHaveBeenCalledWith(
      expect.stringContaining('新增 1 条'),
    );
    wrapper.unmount();
  });

  it('拒绝将登录页面当成空列表或 CSV 模板', async () => {
    const { wrapper, vm } = await render(ItemKnowledge);
    client.get.mockResolvedValueOnce({ data: '<html>' });
    await vm.load();
    expect(wrapper.text()).toContain('重试');
    expect(vm.canManage).toBe(false);
    const api = knowledgeApi('items');
    client.get.mockResolvedValueOnce({
      data: new Blob(['<html>'], { type: 'text/html' }),
    });
    await expect(api.downloadTemplate()).rejects.toThrow();
    expect(download).not.toHaveBeenCalled();
    const csv = new Blob(['收费编码,项目名称'], {
      type: 'text/csv; charset=utf-8',
    });
    client.get.mockResolvedValueOnce({ data: csv });
    await api.downloadTemplate();
    expect(client.get).toHaveBeenLastCalledWith('/knowledge/items/template/', {
      responseType: 'blob',
    });
    expect(download).toHaveBeenCalledWith({
      source: csv,
      fileName: 'knowledge-items.csv',
    });
    wrapper.unmount();
  });
});
