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
    overview: (f: DashboardFilters) => ['dashboard', 'overview', f] as const,
    trends: (f: DashboardFilters) => ['dashboard', 'trends', f] as const,
  },
  equipment: {
    health: (f: DashboardFilters) => ['equipment', 'health', f] as const,
  },
  chat: {
    questions: ['chat', 'questions'] as const,
  },
  freshness: {
    list: (f: FreshnessFilters) => ['freshness', 'list', f] as const,
    liveness: (f: LivenessFilters) => ['freshness', 'liveness', f] as const,
    gaps: (f: DataGapFilters) => ['freshness', 'gaps', f] as const,
  },
  alerts: {
    all: ['alerts'] as const,
    lists: ['alerts', 'list'] as const,
    list: (filters: AlertFilters) => ['alerts', 'list', filters] as const,
    detail: (id: number) => ['alerts', 'detail', id] as const,
  },
  incidents: {
    all: ['incidents'] as const,
    list: (f: IncidentFilters) => ['incidents', 'list', f] as const,
    detail: (id: number) => ['incidents', 'detail', id] as const,
    evidence: (id: number) => ['incidents', 'evidence', id] as const,
  },
  dashboardBuilder: {
    all: ['dashboard-builder'] as const,
    catalog: ['dashboard-builder', 'widgets'] as const,
    layout: ['dashboard-builder', 'layout'] as const,
  },
  admin: {
    all: ['admin'] as const,
    users: (f: UserFilters) => ['admin', 'users', f] as const,
    userCount: (q: string, status: string) => ['admin', 'users', 'count', q, status] as const,
    user: (id: number) => ['admin', 'user', id] as const,
    access: (id: number) => ['admin', 'user', id, 'access'] as const,
    roles: ['admin', 'roles'] as const,
    scopeOptions: ['admin', 'scope-options'] as const,
    audit: (f: AuditFilters) => ['admin', 'audit', f] as const,
  },
}
