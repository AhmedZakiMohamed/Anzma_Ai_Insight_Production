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

  'drawer.close': 'Close',

  'filter.label': 'Filters',
  'filter.severity': 'Severity',
  'filter.status': 'Status',
  'filter.system': 'System',
  'filter.any': 'Any',
  'filter.clear': 'Clear filters',
  'filter.clearN': 'Clear filters ({n})',

  'severity.critical': 'Critical',
  'severity.warning': 'Warning',
  'severity.info': 'Info',
  'status.open': 'Open',
  'status.acknowledged': 'Acknowledged',
  'status.resolved': 'Resolved',
  'system.HVAC': 'HVAC',
  'system.NETWORK': 'Network',
  'system.ACCESS': 'Access control',
  'system.CCTV': 'CCTV',
  'system.FIRE_ALARM': 'Fire alarm',
  'detection.threshold': 'Threshold',
  'detection.anomaly': 'Anomaly',

  'table.prev': 'Previous page',
  'table.next': 'Next page',
  'table.range': '{from}–{to} of {total}',
  'table.pageSize': 'Rows per page',
  'table.density': 'Compact rows',

  'alerts.table.label': 'Alerts',
  'alerts.col.severity': 'Severity',
  'alerts.col.title': 'Alert',
  'alerts.col.asset': 'Asset',
  'alerts.col.system': 'System',
  'alerts.col.detection': 'Detection',
  'alerts.col.status': 'Status',
  'alerts.col.detected': 'Detected',
  'alerts.count.one': '{n} alert',
  'alerts.count.other': '{n} alerts',
  'alerts.new.one': '{n} new alert, show latest',
  'alerts.new.other': '{n} new alerts, show latest',
  'alerts.live.critical': 'Critical alert: {title} ({asset})',
  'alerts.live.criticalMany': '{n} new critical alerts',
  'alerts.live.view': 'View alert',
  'alerts.live.viewAll': 'View alerts',
  'alerts.live.forbidden': 'Live updates are off for your account, so new alerts will not appear on their own. Reload the page to refresh the list.',
  'connection.live': 'Live',
  'connection.connecting': 'Connecting',
  'connection.reconnecting': 'Reconnecting',
  'connection.offline': 'Offline',
  'connection.unavailable': 'Live updates unavailable',
  'alerts.live.unavailable.title': 'Live updates are unavailable',
  'alerts.live.unavailable.body': 'The live connection could not be opened. The list still works; retry to turn live updates back on.',
  'connection.forbidden': 'Live updates off',
  'connection.label': 'Live alerts connection',
  'alerts.open': 'Open alert details',
  'alerts.empty.filtered.title': 'No alerts match these filters',
  'alerts.empty.filtered.body': 'Clear the filters to see every alert, or loosen one of them.',
  'alerts.empty.title': 'No alerts yet',
  'alerts.empty.body': 'New alerts appear here as soon as a rule detects a problem.',
  'alerts.empty.page.title': 'This page has no alerts',
  'alerts.empty.page.body': 'The list is shorter than this page. Go back to the first page.',
  'alerts.empty.page.action': 'First page',

  'alert.detail.title': 'Alert details',
  'alert.field.rule': 'Rule',
  'alert.field.asset': 'Asset',
  'alert.field.zone': 'Zone',
  'alert.field.system': 'System',
  'alert.field.detection': 'Detection',
  'alert.field.firstSeen': 'First seen',
  'alert.field.lastSeen': 'Last seen',
  'alert.field.detected': 'Detected',
  'alert.field.incident': 'Incident',
  'alert.field.none': 'None',
  'state.backToAlerts': 'Back to alerts',
  'common.yes': 'Yes',
  'common.no': 'No',
  'common.showJson': 'Show data',
  'explanation.causes': 'Probable causes',
  'explanation.recommendations': 'Recommendations',
  'explanation.limitations': 'Limitations',
  'explanation.references': 'References',
  'explanation.details': 'Details',
  'explanation.window': 'Window',
  'explanation.data_sufficiency': 'Data sufficiency',
  'explanation.validation': 'Validation',
  'explanation.evidence_verification': 'Evidence verification',
  'explanation.ai_source': 'AI source',
  'explanation.model_used': 'Model',
  'explanation.tool_used': 'Tool',
  'explanation.language': 'Language',
  'evidence.title': 'Evidence',
  'evidence.facts': 'Facts',
  'evidence.thresholds': 'Thresholds',
  'evidence.events': 'Events',
  'evidence.eventCount': 'Event count',
  'evidence.none': 'No evidence was recorded for this alert.',
  'evidence.noEvents': 'No events were recorded.',
  'evidence.event.source': 'Source',
  'evidence.event.value': 'Value',
  'evidence.event.details': 'Details',
  'evidence.explanation': 'Explanation',
  'evidence.explanation.source': 'Source: {source}',
  'evidence.explanation.none': 'No explanation is stored for this alert.',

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

/** `t` with {name} placeholders. */
export function tf(key: MessageKey, params: Record<string, string | number>): string {
  return en[key].replace(/\{(\w+)\}/g, (_, k: string) => String(params[k] ?? ''))
}

/** Looks up a key built at runtime (e.g. error codes); falls back when missing. */
export function tDynamic(key: string, fallback: MessageKey): string {
  return key in en ? en[key as MessageKey] : en[fallback]
}

export function applyLocale(el: HTMLElement = document.documentElement) {
  el.lang = locale.lang
  el.dir = locale.dir
}
