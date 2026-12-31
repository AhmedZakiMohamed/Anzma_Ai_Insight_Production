// Query key factory. No ad-hoc key arrays elsewhere.
import type { AlertFilters, AuditFilters, UserFilters, DashboardFilters, DataGapFilters, FreshnessFilters, IncidentFilters, LivenessFilters } from './normalize'

export const keys = {
  auth: {
    all: ['auth'] as const,
    me: ['auth', 'me'] as const,
  },
  dashboard: {
    all: ['dashboard'] as const,
    filters: ['dashboard', 'filters'] as const,
    /** Prefix of every overview query (incident bars change when an incident does). */
    overviewAll: ['dashboard', 'overview'] as const,
    /** Shared by the Overview widgets, the page header and the static fallback; ends in real/mock so a mock never serves a real screen. */
    overview: (f: DashboardFilters, mock: boolean) => ['dashboard', 'overview', f, mock ? 'mock' : 'real'] as const,
    trends: (f: DashboardFilters, mock: boolean) => ['dashboard', 'trends', f, mock ? 'mock' : 'real'] as const,
  },
  equipment: {
    /** Shared by the Equipment page and the equipment_health widget; ends in real/mock so a mock never serves a real screen. */
    health: (f: DashboardFilters, mock: boolean) => ['equipment', 'health', f, mock ? 'mock' : 'real'] as const,
  },
  chat: {
    /** Ends in real/mock so a mock never serves the real screen. */
    questions: (mock: boolean) => ['chat', 'questions', mock ? 'mock' : 'real'] as const,
  },
  freshness: {
    // Shared by the Freshness screen and the overview widgets; the trailing flag keeps real and mock data apart.
    list: (f: FreshnessFilters, mock: boolean) => ['freshness', 'list', f, mock ? 'mock' : 'real'] as const,
    liveness: (f: LivenessFilters, mock: boolean) => ['freshness', 'liveness', f, mock ? 'mock' : 'real'] as const,
    gaps: (f: DataGapFilters, mock: boolean) => ['freshness', 'gaps', f, mock ? 'mock' : 'real'] as const,
  },
  alerts: {
    all: ['alerts'] as const,
    lists: ['alerts', 'list'] as const,
    // Index 2 must stay the filters (alertCache reads it); the trailing flag keeps real and mock data apart.
    list: (filters: AlertFilters, mock = false) => ['alerts', 'list', filters, mock ? 'mock' : 'real'] as const,
    /** Prefix of one alert's detail queries (real and mock). */
    detailOf: (id: number) => ['alerts', 'detail', id] as const,
    detail: (id: number, mock = false) => ['alerts', 'detail', id, mock ? 'mock' : 'real'] as const,
  },
  incidents: {
    all: ['incidents'] as const,
    // Shared by the Incidents page and the overview widget; the trailing flag keeps real and mock data apart.
    list: (f: IncidentFilters, mock = false) => ['incidents', 'list', f, mock ? 'mock' : 'real'] as const,
    detail: (id: number, mock = false) => ['incidents', 'detail', id, mock ? 'mock' : 'real'] as const,
    evidence: (id: number, mock = false) => ['incidents', 'evidence', id, mock ? 'mock' : 'real'] as const,
  },
  dashboardBuilder: {
    all: ['dashboard-builder'] as const,
    catalog: ['dashboard-builder', 'widgets'] as const,
    layout: ['dashboard-builder', 'layout'] as const,
    /** The user's dashboards: the list and, under the same prefix, each dashboard (so one invalidation refreshes both). */
    dashboards: ['dashboard-builder', 'dashboards'] as const,
    dashboard: (id: number) => ['dashboard-builder', 'dashboards', id] as const,
    grants: (id: number) => ['dashboard-builder', 'dashboards', id, 'grants'] as const,
    shareTargets: (q: string) => ['dashboard-builder', 'share-targets', q] as const,
  },
  bmsConnections: {
    all: ['bms-connections'] as const,
    profiles: ['bms-connections', 'profiles'] as const,
    list: ['bms-connections', 'list'] as const,
    detail: (id: string) => ['bms-connections', 'detail', id] as const,
  },
  tickets: {
    all: ['tickets'] as const,
    list: (query: object, mock: boolean) => ['tickets', 'list', query, mock ? 'mock' : 'real'] as const,
    detail: (id: number, mock: boolean) => ['tickets', 'detail', id, mock ? 'mock' : 'real'] as const,
    options: (mock: boolean) => ['tickets', 'options', mock ? 'mock' : 'real'] as const,
  },
  devices: {
    all: ['devices'] as const,
    list: (query: object) => ['devices', 'list', query] as const,
    history: (id: number) => ['devices', 'history', id] as const,
  },
  admin: {
    all: ['admin'] as const,
    users: (f: UserFilters) => ['admin', 'users', f] as const,
    userCount: (q: string, status: string) => ['admin', 'users', 'count', q, status] as const,
    user: (id: number) => ['admin', 'user', id] as const,
    access: (id: number) => ['admin', 'user', id, 'access'] as const,
    roles: ['admin', 'roles'] as const,
    scopeOptions: ['admin', 'scope-options'] as const,
    teams: ['admin', 'teams'] as const,
    teamRoles: ['admin', 'team-roles'] as const,
    teamOptions: ['admin', 'team-options'] as const,
    people: (q: string) => ['admin', 'people', q] as const,
    audit: (f: AuditFilters) => ['admin', 'audit', f] as const,
  },
}
