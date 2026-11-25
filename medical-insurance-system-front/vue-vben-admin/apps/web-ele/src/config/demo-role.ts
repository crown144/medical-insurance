import { computed, ref } from 'vue';

export type DemoRole = 'engineer' | 'hospital';

const STORAGE_KEY = 'ruleflow-demo-role';

function readRole(): DemoRole {
  if (typeof window === 'undefined') return 'hospital';
  return window.localStorage.getItem(STORAGE_KEY) === 'engineer' ? 'engineer' : 'hospital';
}

const activeDemoRole = ref<DemoRole>(readRole());

export const demoRole = computed(() => activeDemoRole.value);

export const demoRoleLabel = computed(() =>
  activeDemoRole.value === 'hospital' ? 'Hospital Reviewer' : 'Rule Engineer',
);

export function setDemoRole(role: DemoRole) {
  activeDemoRole.value = role;
  window.localStorage.setItem(STORAGE_KEY, role);
}

export function isRouteVisibleForDemoRole(meta: { demoRoles?: DemoRole[] } | undefined) {
  const allowed = meta?.demoRoles;
  return !allowed || allowed.includes(activeDemoRole.value);
}
