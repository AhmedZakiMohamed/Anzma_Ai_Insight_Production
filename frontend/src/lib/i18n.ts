// Tiny i18n: one English catalog, one active locale. Add catalogs (e.g. ar) later.
const en = {
  'app.name': 'Anzma Insight',
  'app.skip': 'Skip to content',

  'nav.operate': 'Operate',
  'nav.assets': 'Assets',
  'nav.assist': 'Assist',
  'nav.overview': 'Overview',
  'nav.alerts': 'Alerts',
  'nav.incidents': 'Incidents',
  'nav.equipment': 'Equipment',
  'nav.freshness': 'Data freshness',
  'nav.chat': 'Chat',
  'nav.main': 'Main navigation',
  'nav.collapse': 'Collapse navigation',
  'nav.expand': 'Expand navigation',

  'theme.toggle': 'Toggle theme',
  'theme.light': 'Light',
  'theme.dark': 'Dark',
  'theme.system': 'System',

  'user.menu': 'User menu',
  'user.logout': 'Sign out',
  'user.loggingOut': 'Signing out…',

  'login.title': 'Sign in',
  'login.subtitle': 'Use your Anzma account to open the operations dashboard.',
  'login.email': 'Email',
  'login.password': 'Password',
  'login.submit': 'Sign in',
  'login.submitting': 'Signing in…',
  'login.error.AUTH_INVALID_CREDENTIALS': 'Email or password is incorrect. Check both and try again.',
  'login.error.AUTH_RATE_LIMITED': 'Too many sign-in attempts. Wait a few minutes, then try again.',
  'login.error.generic': 'Could not sign in. Try again.',
  'login.error.network': 'Cannot reach the server. Check your connection and try again.',

  'state.loading': 'Loading',
  'state.retry': 'Retry',
  'state.error.title': 'Something went wrong',
  'state.error.fallback': 'The request failed. Try again.',
  'state.forbidden.title': 'You do not have access',
  'state.forbidden.body': 'Your account is missing the permission for this page. Ask an administrator to grant it.',
  'state.empty.action': 'Nothing here yet',

  'page.overview.title': 'Overview',
  'page.overview.empty': 'System health, trends and incident totals will appear here.',
  'page.alerts.title': 'Alerts',
  'page.alerts.empty': 'Live and recent alerts will appear here, newest first.',
  'page.incidents.title': 'Incidents',
  'page.incidents.empty': 'Grouped incidents you can acknowledge and resolve will appear here.',
  'page.equipment.title': 'Equipment',
  'page.equipment.empty': 'Asset health by building and system will appear here.',
  'page.freshness.title': 'Data freshness',
  'page.freshness.empty': 'Freshness, source liveness and open data gaps will appear here.',
  'page.chat.title': 'Chat',
  'page.chat.empty': 'Ask the operator assistant about alerts, incidents and equipment.',
  'page.notfound.title': 'Page not found',
  'page.notfound.empty': 'This address does not match any page. Pick a section from the navigation.',
} as const

export type MessageKey = keyof typeof en

export const locale = { lang: 'en', dir: 'ltr' as 'ltr' | 'rtl' }

export function t(key: MessageKey): string {
  return en[key]
}

/** Looks up a key built at runtime (e.g. error codes); falls back when missing. */
export function tDynamic(key: string, fallback: MessageKey): string {
  return key in en ? en[key as MessageKey] : en[fallback]
}

export function applyLocale(el: HTMLElement = document.documentElement) {
  el.lang = locale.lang
  el.dir = locale.dir
}
