import type { RouteRecordRaw } from 'vue-router';

import { BasicLayout } from '#/layouts';

const ParentView = () => import('#/views/_shared/ParentView.vue');

const task: RouteRecordRaw = {
  path: '/task',
  name: 'ExecuteCenter',
  component: BasicLayout,
  meta: {
    title: 'Rule Auditing',
    icon: 'lucide:clipboard-check',
    order: 1,
    demoRoles: ['hospital'],
  },
  redirect: '/task/case-audit',
  children: [
    {
      path: 'case-audit',
      name: 'ExecuteRun',
      component: () => import('#/views/task/RuleExecutionWorkbench.vue'),
      meta: {
        title: 'Task Execution',
        icon: 'lucide:clipboard-check',
        keepAlive: true,
      },
    },
    {
      path: 'historical-replay',
      name: 'HistoricalInspectionReplay',
      component: () => import('#/views/task/RuleExecutionWorkbench.vue'),
      meta: {
        title: 'Finding Verification',
        icon: 'lucide:history',
        keepAlive: true,
      },
    },
    // ===== 计算任务管理 =====
    {
      path: 'manage',
      name: 'ExecuteManage',
      component: ParentView,
      meta: {
        title: 'Task Management',
        icon: 'mdi:format-list-bulleted',
        hideInMenu: true,
        hideChildrenInMenu: true,
      },
      redirect: '/task/case-audit',
      children: [
        {
          path: 'execution',
          name: 'TaskExecutionLegacyNested',
          redirect: '/task/case-audit',
          meta: {
            title: 'Task Execution',
            icon: 'lucide:clipboard-check',
            hideInMenu: true,
          },
        },
        {
          path: 'new',
          name: 'ExecuteNewTask',
          component: () => import('#/views/task/TaskExecutionAddNewTask.vue'),
          meta: {
            title: 'New Task',
            icon: 'mdi:plus-box-outline',
          },
        },
      ],
    },

    // ===== 旧URL兼容 (已补全 title) =====
    {
      path: 'execution',
      name: 'TaskExecutionLegacy',
      redirect: '/task/case-audit',
      meta: {
        title: 'Legacy Task List Redirect', //
        hideInMenu: true,
      },
    },
    {
      path: 'add-new-task',
      name: 'TaskAddLegacy',
      redirect: '/task/manage/new',
      meta: {
        title: 'Legacy New Task Redirect', //
        hideInMenu: true,
      },
    },
  ],
};

export default task;
