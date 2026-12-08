export type DemoRole = 'engineer' | 'hospital';

export function isRouteVisibleForDemoRole(meta: { demoRoles?: DemoRole[] } | undefined) {
  // The demo uses one unified workspace. Keep the metadata for documentation,
  // but do not hide either the hospital-audit or rule-engineering routes.
  void meta;
  return true;
}
