import { addIcon } from '@vben/icons';

export const OFFLINE_ICON_NAMES = [
  'ant-design:unordered-list-outlined',
  'carbon:workspace',
  'ic:baseline-view-in-ar',
  'logos:naiveui',
  'lucide:area-chart',
  'lucide:book-open-text',
  'lucide:clipboard-check',
  'lucide:copyright',
  'lucide:file-search',
  'lucide:layout-dashboard',
  'lucide:user',
  'lucide:workflow',
  'mdi:alert-circle-outline',
  'mdi:book-medical',
  'mdi:cash-multiple',
  'mdi:check-decagram-outline',
  'mdi:clipboard-check-outline',
  'mdi:clipboard-text-outline',
  'mdi:clipboard-text-search-outline',
  'mdi:cog-outline',
  'mdi:code-tags',
  'mdi:database-outline',
  'mdi:database-search-outline',
  'mdi:file-document-outline',
  'mdi:file-eye-outline',
  'mdi:file-search-outline',
  'mdi:folder-cog-outline',
  'mdi:format-list-bulleted',
  'mdi:format-list-bulleted-type',
  'mdi:github',
  'mdi:knife',
  'mdi:marker-check',
  'mdi:pill',
  'mdi:play-circle-outline',
  'mdi:plus-box-outline',
  'mdi:repeat',
  'mdi:script-text-outline',
  'mdi:shape-outline',
  'mdi:stethoscope',
  'mdi:tray-arrow-up',
  'mdi:vector-arrange-above',
  'mdi:view-dashboard-variant-outline',
] as const;

const fallbackIcon = {
  body: '<path fill="currentColor" d="M4 4h16v16H4V4Zm3 3v10h10V7H7Zm2 2h6v2H9V9Zm0 4h6v2H9v-2Z"/>',
  height: 24,
  width: 24,
};

const ruleflowNavigationIcons: Partial<
  Record<(typeof OFFLINE_ICON_NAMES)[number], typeof fallbackIcon>
> = {
  'lucide:clipboard-check': {
    body: '<g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.75"><rect width="8" height="4" x="8" y="2" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><path d="m9 14 2 2 4-4"/></g>',
    height: 24,
    width: 24,
  },
  'lucide:file-search': {
    body: '<g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.75"><path d="M14.5 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h7.5"/><path d="M14 2v6h6"/><circle cx="15" cy="15" r="3"/><path d="m17.1 17.1 3.9 3.9"/></g>',
    height: 24,
    width: 24,
  },
  'lucide:workflow': {
    body: '<g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.75"><rect width="8" height="8" x="3" y="3" rx="2"/><path d="M7 11v4a2 2 0 0 0 2 2h4"/><rect width="8" height="8" x="13" y="13" rx="2"/></g>',
    height: 24,
    width: 24,
  },
};

export function registerOfflineIcons() {
  for (const name of OFFLINE_ICON_NAMES) {
    addIcon(name, ruleflowNavigationIcons[name] ?? fallbackIcon);
  }
}
