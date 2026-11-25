import { defineOverridesPreferences } from '@vben/preferences';

/** RuleFlow application-shell preferences. */
export const overridesPreferences = defineOverridesPreferences({
  app: {
    defaultAvatar: '',
    defaultHomePath: '/task/manage/execution',
    enableCheckUpdates: false,
    enablePreferences: false,
    layout: 'sidebar-nav',
    name: 'RuleFlow',
  },
  breadcrumb: {
    enable: true,
    hideOnlyOne: false,
    showHome: false,
    showIcon: false,
    styleType: 'normal',
  },
  header: {
    height: 56,
  },
  logo: {
    enable: true,
    fit: 'contain',
    source: '/ruleflow-mark.svg',
  },
  navigation: {
    accordion: false,
    styleType: 'rounded',
  },
  shortcutKeys: {
    enable: false,
    globalLockScreen: false,
    globalLogout: false,
    globalPreferences: false,
    globalSearch: false,
  },
  sidebar: {
    collapseWidth: 72,
    fixedButton: false,
    width: 248,
  },
  tabbar: {
    height: 40,
    showIcon: true,
    styleType: 'brisk',
  },
  theme: {
    colorPrimary: 'hsl(221 83% 53%)',
    mode: 'light',
    radius: '0.5',
  },
  widget: {
    fullscreen: false,
    globalSearch: false,
    languageToggle: false,
    lockScreen: false,
    notification: false,
    refresh: false,
    sidebarToggle: true,
    themeToggle: false,
  },
});
