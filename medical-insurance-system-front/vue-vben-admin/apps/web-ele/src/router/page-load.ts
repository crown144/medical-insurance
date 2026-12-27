import type { RouteLocationNormalized, Router } from 'vue-router';

import { preferences } from '@vben/preferences';
import { startProgress, stopProgress } from '@vben/utils';
import { ElMessage, ElMessageBox } from 'element-plus';

const assetFailure =
  /dynamically imported module|importing a module script failed|loading (?:css )?chunk|unable to preload css|module script.*mime type/i;

export function setupPageLoad(router: Router) {
  const loadedPaths = new Set<string>();
  let pending: RouteLocationNormalized | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let prompting = false;

  function finish() {
    pending = undefined;
    clearTimeout(timer);
    if (preferences.transition.progress) void stopProgress();
  }

  async function offerReload(to: RouteLocationNormalized) {
    if (prompting) return;
    prompting = true;
    try {
      await ElMessageBox.confirm(
        '页面资源未能加载，可能是系统已更新或网络暂时不可用。刷新会丢失未保存的输入。',
        '页面加载失败',
        {
          confirmButtonText: '刷新并打开',
          cancelButtonText: '留在当前页',
          type: 'warning',
        },
      );
      // A failed import is cached by this document. Fetch fresh HTML with
      // a new query string before the hash and retain the intended route.
      const url = new URL(
        router.resolve(to.fullPath).href,
        window.location.href,
      );
      if (url.origin !== window.location.origin) return;
      url.searchParams.set('reload', String(Date.now()));
      window.location.replace(url.href);
    } catch {
      // The user chose to keep the current tab and its unsaved edits.
    } finally {
      prompting = false;
    }
  }

  router.beforeEach((to, from) => {
    clearTimeout(timer);
    pending = to;
    to.meta.loaded = loadedPaths.has(to.path);
    if (!to.meta.loaded && preferences.transition.progress)
      void startProgress();
    // Only time out in-app navigation. Initial sign-in can involve a CAS redirect.
    if (from.name && /^\/(rule|knowledge|result)\//.test(to.path)) {
      timer = setTimeout(() => {
        if (pending !== to) return;
        if (preferences.transition.progress) void stopProgress();
        ElMessage.warning(
          '页面加载时间较长，请检查网络，或按 Ctrl + F5 刷新页面。',
        );
      }, 15_000);
    }
  });

  router.afterEach((to, _from, failure) => {
    if (!failure) loadedPaths.add(to.path);
    if (pending === to) finish();
  });

  // Failed lazy imports bypass afterEach. Never leave the blue bar running.
  router.onError((error, to) => {
    if (pending && pending !== to) return;
    finish();
    if (assetFailure.test(error.message)) {
      void offerReload(to);
    } else {
      console.error('页面切换失败', error);
      ElMessage.error('页面切换失败，请重试。');
    }
  });
}
