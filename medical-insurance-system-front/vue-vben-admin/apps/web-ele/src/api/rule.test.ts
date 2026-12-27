import { beforeEach, describe, expect, it, vi } from 'vitest';

const { download, get, post } = vi.hoisted(() => ({
  download: vi.fn(),
  get: vi.fn(),
  post: vi.fn(),
}));
vi.mock('@vben/utils', () => ({ downloadFileFromBlob: download }));
vi.mock('./request', () => ({ baseRequestClient: { get, post } }));

import { downloadRuleExportApi, generateRuleApi } from './rule';

const validCode = 'def execute_rule(ctx):\n    return submit_result(is_applicable=False)';

describe('规则编译请求与结果校验', () => {
  beforeEach(() => vi.clearAllMocks());

  it('请求等待预算大于后端模型预算，返回已校验的代码', async () => {
    const result = { generated_code: validCode, validation: { valid: true, errors: [] } };
    post.mockResolvedValue({ data: { code: 0, result } });
    await expect(generateRuleApi('同日重复收费')).resolves.toEqual(result);
    expect(post).toHaveBeenCalledWith('/rules/agenta/generate/',
      { rule_text: '同日重复收费' }, { timeout: 150_000 });
  });

  it('HTTP 200 中校验失败的非空代码不能被当成编译成功', async () => {
    post.mockResolvedValue({ data: { code: 0, result: {
      generated_code: 'def execute_rule(ctx):\n    return True',
      validation: { valid: false, errors: ['missing return submit_result(...)'] },
    } } });
    await expect(generateRuleApi('规则')).rejects.toThrow('missing return submit_result(...)');
  });

  it('缺失产物时不生成可被误保存的占位注释', async () => {
    post.mockResolvedValue({ data: { code: 0, result: {} } });
    await expect(generateRuleApi('规则')).rejects.toThrow('模型未返回规则代码');
  });

  it('HTTP 200 中的业务失败也会拒绝', async () => {
    post.mockResolvedValue({ data: { code: 1, message: '模型输出被截断', result: null } });
    await expect(generateRuleApi('规则')).rejects.toThrow('模型输出被截断');
  });

  it('将后端连接/配置错误反馈给调用页面，而不是 Axios 通用错误', async () => {
    post.mockRejectedValue({ message: 'Request failed with status code 503',
      response: { data: { code: 1, message: '无法连接规则编译模型，请检查本地模型服务' } } });
    await expect(generateRuleApi('规则')).rejects.toThrow('无法连接规则编译模型，请检查本地模型服务');
  });

  it('前端超时提供明确的编译超时提示', async () => {
    post.mockRejectedValue({ code: 'ECONNABORTED', message: 'timeout of 150000ms exceeded' });
    await expect(generateRuleApi('规则')).rejects.toThrow('规则编译请求超时');
  });
});

describe('全部规则及字段导出', () => {
  beforeEach(() => vi.clearAllMocks());

  it('下载完整规则库的 JSON 文件，不传列表筛选条件', async () => {
    const data = new Blob(['{"rules":[]}'], { type: 'application/json' });
    get.mockResolvedValue({ data });

    await downloadRuleExportApi();

    expect(get).toHaveBeenCalledWith('/rules/export/', { responseType: 'blob' });
    expect(download).toHaveBeenCalledWith({ source: data, fileName: 'audit-rules.json' });
  });

  it('不会把登录跳转返回的网页保存成 JSON 文件', async () => {
    get.mockResolvedValue({ data: new Blob(['<html></html>'], { type: 'text/html' }) });

    await expect(downloadRuleExportApi()).rejects.toThrow('规则导出文件格式异常');

    expect(download).not.toHaveBeenCalled();
  });
});
