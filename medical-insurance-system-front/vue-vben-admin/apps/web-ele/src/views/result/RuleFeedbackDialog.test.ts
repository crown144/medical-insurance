import { flushPromises, mount } from '@vue/test-utils';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import RuleFeedbackDialog from './RuleFeedbackDialog.vue';

const { post } = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('#/api/request', () => ({ baseRequestClient: { post } }));
vi.mock('@vben/stores', () => ({ useAccessStore: vi.fn() }));

const preview = {
  original_code: 'gap <= 3',
  proposed_code: 'gap <= 2',
  scope: 'task',
  token: 'signed-preview',
};

function mountDialog() {
  const wrapper = mount(RuleFeedbackDialog, {
    props: { resultId: 17, taskId: '12', ruleName: '分解住院' },
    global: {
      stubs: {
        ElDialog: {
          template: '<div><slot /><slot name="footer" /></div>',
        },
      },
    },
  });
  const click = async (label: string) => {
    await wrapper.findAll('button').find((b) => b.text() === label)!.trigger('click');
    await flushPromises();
  };
  return { click, wrapper };
}

describe('违规详情反馈', () => {
  beforeEach(() => {
    post.mockReset();
  });

  it('只发送反馈意见，展示代码和作用范围，确认后仅凭服务器签名发起重算', async () => {
    post.mockResolvedValueOnce({ data: preview }).mockResolvedValueOnce({
      data: { task_id: 12, status: 'pending' },
    });
    const { wrapper, click } = mountDialog();
    try {
      await wrapper.get('textarea').setValue('   ');
      await click('生成修改预览');
      expect(post).not.toHaveBeenCalled();
      await wrapper.get('textarea').setValue('  改为两日内  ');
      await click('生成修改预览');
      expect(post).toHaveBeenCalledExactlyOnceWith(
        '/results/17/feedback/',
        { feedback: '改为两日内' },
        { timeout: 180_000 },
      );
      expect(wrapper.text()).toContain('仅对本任务生效');
      expect(wrapper.findAll('pre').map((node) => node.text())).toEqual([
        preview.original_code, preview.proposed_code,
      ]);
      expect(wrapper.emitted('queued')).toBeUndefined();
      await click('确认修改并重新计算');
      expect(post).toHaveBeenLastCalledWith('/results/17/apply-feedback/', { token: preview.token });
      expect(wrapper.emitted('queued')).toHaveLength(1);
    } finally {
      wrapper.unmount();
    }
  });

  it('生成和提交失败时保留意见，禁止沿用撤回的代码预览', async () => {
    post.mockRejectedValueOnce({ error: '模型暂不可用' })
      .mockResolvedValueOnce({ data: preview })
      .mockRejectedValueOnce({ response: { data: { error: '预览已过期' } } });
    const { wrapper, click } = mountDialog();
    try {
      await wrapper.get('textarea').setValue('改为两日内');
      await click('生成修改预览');
      expect(wrapper.get('[role="alert"]').text()).toBe('模型暂不可用');
      await click('生成修改预览');
      await click('确认修改并重新计算');
      expect(wrapper.get('[role="alert"]').text()).toBe('预览已过期');
      expect(wrapper.emitted('queued')).toBeUndefined();
      await click('修改意见');
      expect(wrapper.get('textarea').element.value).toBe('改为两日内');
      expect(wrapper.text()).not.toContain('确认修改并重新计算');
    } finally {
      wrapper.unmount();
    }
  });
});
