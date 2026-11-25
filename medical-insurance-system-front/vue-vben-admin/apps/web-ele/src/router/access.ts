import type {
  ComponentRecordType,
  GenerateMenuAndRoutesOptions,
  RouteRecordRaw,
} from '@vben/types';

import { generateAccessible } from '@vben/access';
import { preferences } from '@vben/preferences';

import { ElMessage } from 'element-plus';

import { getAllMenusApi } from '#/api';
import { BasicLayout, IFrameView } from '#/layouts';
import { $t } from '#/locales';
import { isRouteVisibleForDemoRole } from '#/config/demo-role';

const forbiddenComponent = () => import('#/views/_core/fallback/forbidden.vue');

async function generateAccess(options: GenerateMenuAndRoutesOptions) {
  const pageMap: ComponentRecordType = import.meta.glob('../views/**/*.vue');

  const layoutMap: ComponentRecordType = {
    BasicLayout,
    IFrameView,
  };

  return await generateAccessible(preferences.app.accessMode, {
    ...options,
    routes: filterRoutesForDemoRole(options.routes),
    fetchMenuListAsync: async () => {
      ElMessage({
        duration: 1500,
        message: `${$t('common.loadingMenu')}...`,
      });
      return await getAllMenusApi();
    },
    // 可以指定没有权限跳转403页面
    forbiddenComponent,
    // 如果 route.meta.menuVisibleWithForbidden = true
    layoutMap,
    pageMap,
  });
}

function filterRoutesForDemoRole(routes: RouteRecordRaw[] = []): RouteRecordRaw[] {
  return routes.flatMap<RouteRecordRaw>((route) => {
    if (!isRouteVisibleForDemoRole(route.meta)) return [];
    const children: RouteRecordRaw[] | undefined = route.children
      ? filterRoutesForDemoRole(route.children)
      : undefined;
    return [{ ...route, ...(children ? { children } : {}) }];
  });
}

export { generateAccess };
