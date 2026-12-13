// Compile-time only (types, no runtime code): our Raw* models vs the generated OpenAPI response schemas.
// Each pair is checked in both directions. A failing line below means contract drift; see docs/contract-refresh.md.
import type { components, paths } from './types'
import type {
  RawAuditList, RawDeleteUserResult, RawInvitationResult, RawPermissionsList, RawRole, RawRolesList,
  RawScopeOptions, RawUser, RawInvitationBody, RawAccessBody, RawUserPatch, RawUserAccess, RawUsersList,
} from './models/admin'
import type { AuthMeAnonymous, AuthMeScope } from './models/auth_me'
import type { RawLayoutResponse, RawWidgetCatalog } from './models/dashboardBuilder'
import type { IncidentsList } from './models/incidents'
import type { RawIncidentDetail, RawIncidentEvidence, RawIncidentStatusResponse } from './models/incident_draft'
import type { AlertsList } from './models/alerts'
import type { RawAlertDetail } from './models/alert_detail'
import type { DashboardFiltersResponse } from './models/dashboard_filters'
import type { DashboardOverview } from './models/dashboard_overview'
import type { DashboardTrends } from './models/dashboard_trends'
import type { EquipmentHealth } from './models/dashboard_equipment-health'
import type { RawFreshness } from './models/freshness'
import type { RawLiveness } from './models/liveness'
import type { RawDataGaps } from './models/data_gaps'
import type { RawChatQuestions, RawChatReply, RawChatRequest } from './models/chat'
import type { RawAnalyticsRequest, RawAnalyticsResult } from './models/analytics'

type S = components['schemas']

/** The 200/201 application/json response type of paths[P][M]. */
export type Resp<P extends keyof paths, M extends keyof paths[P]> = paths[P][M] extends { responses: infer R }
  ? R extends { 200: { content: { 'application/json': infer J } } }
    ? J
    : R extends { 201: { content: { 'application/json': infer J } } }
      ? J
      : never
  : never
/** The application/json request body type of paths[P][M]. */
export type Body<P extends keyof paths, M extends keyof paths[P]> = paths[P][M] extends {
  requestBody?: { content: { 'application/json': infer J } }
}
  ? J
  : never

/** Drops the `[key: string]: unknown` index signature the generator adds, recursively, so interfaces compare by known keys. */
type Strip<T> = T extends readonly (infer U)[]
  ? Strip<U>[]
  : T extends object
    ? { [K in keyof T as string extends K ? never : K]: Strip<T[K]> }
    : T

type Ok<A, B> = [Strip<A>] extends [Strip<B>] ? true : false
/** Fails to compile unless the model (ours) is assignable to the schema (generated). */
type OursFitSchema<Ours, Schema> = Ok<Ours, Schema>
/** Fails to compile unless the schema fits our model. */
type SchemaFitsOurs<Schema, Ours> = Ok<Schema, Ours>
type Assert<T extends true> = T

// ---- /auth/me
// Known one-direction exceptions (listed in docs/contract-refresh.md): AuthMeUser is deliberately looser than the schema
// (optional/nullable user, roles, effective; draft keys), so only the scope shape is checked both ways.
export type _MeS1 = Assert<OursFitSchema<AuthMeScope, S['CurrentUserScope']>>
export type _MeS2 = Assert<SchemaFitsOurs<S['CurrentUserScope'], AuthMeScope>>
// Ours is narrower (`auth_disabled: true`, the union discriminant); the schema says boolean.
export type _MeA1 = Assert<OursFitSchema<AuthMeAnonymous, S['CurrentAnonymousResponse']>>

// ---- admin: roles / permissions / scope options / access
export type _Roles1 = Assert<OursFitSchema<RawRolesList, S['AdminRoleListResponse']>>
export type _Roles2 = Assert<SchemaFitsOurs<S['AdminRoleListResponse'], RawRolesList>>
export type _Role1 = Assert<OursFitSchema<RawRole, S['AdminRoleResponse']>>
export type _Role2 = Assert<SchemaFitsOurs<S['AdminRoleResponse'], RawRole>>
export type _Perms1 = Assert<OursFitSchema<RawPermissionsList, S['AdminPermissionListResponse']>>
export type _Perms2 = Assert<SchemaFitsOurs<S['AdminPermissionListResponse'], RawPermissionsList>>
export type _Scope1 = Assert<OursFitSchema<RawScopeOptions, S['AdminScopeOptionsResponse']>>
export type _Scope2 = Assert<SchemaFitsOurs<S['AdminScopeOptionsResponse'], RawScopeOptions>>
export type _Acc1 = Assert<OursFitSchema<RawUserAccess, S['AdminUserAccessResponse']>>
export type _Acc2 = Assert<SchemaFitsOurs<S['AdminUserAccessResponse'], RawUserAccess>>

// ---- admin: users (list, get, patch, disable, enable all return AdminUserResponse)
export type _Users1 = Assert<OursFitSchema<RawUsersList, S['AdminUserListResponse']>>
export type _Users2 = Assert<SchemaFitsOurs<S['AdminUserListResponse'], RawUsersList>>
export type _User1 = Assert<OursFitSchema<RawUser, S['AdminUserResponse']>>
export type _User2 = Assert<SchemaFitsOurs<S['AdminUserResponse'], RawUser>>
export type _Del1 = Assert<OursFitSchema<RawDeleteUserResult, S['AdminUserDeletedResponse']>>
// (reverse not checked: ours has `status: 'deleted'`, the schema has string)
// (ours->schema not checked: invite_url is optional in ours because the normalizer drops it; the schema requires it)
export type _Inv2 = Assert<SchemaFitsOurs<S['AdminInvitationCreatedResponse'], RawInvitationResult>>

// ---- admin: audit
export type _Audit1 = Assert<OursFitSchema<RawAuditList, S['AdminAuditListResponse']>>
export type _Audit2 = Assert<SchemaFitsOurs<S['AdminAuditListResponse'], RawAuditList>>

// ---- dashboard builder (layout GET/PUT/restore-default share DashboardLayoutResponse; layout/default has no `source`)
// (ours->schema not checked: ours has optional `source` and optional/nullable widget `config`, the schema requires both)
export type _Lay2 = Assert<SchemaFitsOurs<S['DashboardLayoutResponse'], RawLayoutResponse>>
export type _LayD = Assert<SchemaFitsOurs<S['DashboardDefaultLayoutResponse'], RawLayoutResponse>>
export type _Wid1 = Assert<OursFitSchema<RawWidgetCatalog, S['DashboardWidgetsResponse']>>
export type _Wid2 = Assert<SchemaFitsOurs<S['DashboardWidgetsResponse'], RawWidgetCatalog>>

// ---- request bodies (admin)
export type _BInv = Assert<OursFitSchema<RawInvitationBody, Body<'/admin/users/invitations', 'post'>>>
export type _BAcc = Assert<OursFitSchema<RawAccessBody, Body<'/admin/users/{user_id}/access', 'put'>>>
export type _BPatch = Assert<OursFitSchema<RawUserPatch, Body<'/admin/users/{user_id}', 'patch'>>>

// ---- public auth
export type _BLogin = Assert<OursFitSchema<{ email: string; password: string }, Body<'/auth/login', 'post'>>>

// ---- incidents
// @ts-expect-error type: quicktype model types first_ts/last_ts as Date and severity/status/building as string-literal enums; wire is string
export type _Inc1 = Assert<OursFitSchema<IncidentsList, Resp<'/incidents', 'get'>>>
// @ts-expect-error enum narrowing + Date: ours narrower than the schema (string)
export type _Inc2 = Assert<SchemaFitsOurs<Resp<'/incidents', 'get'>, IncidentsList>>
// @ts-expect-error type: inherits Incident (Date timestamps, enum literals)
export type _IncD1 = Assert<OursFitSchema<RawIncidentDetail, Resp<'/incidents/{incident_id}', 'get'>>>
// @ts-expect-error enum narrowing + Date, inherited from Incident
export type _IncD2 = Assert<SchemaFitsOurs<Resp<'/incidents/{incident_id}', 'get'>, RawIncidentDetail>>
export type _IncE1 = Assert<OursFitSchema<RawIncidentEvidence, Resp<'/incidents/{incident_id}/evidence', 'get'>>>
// @ts-expect-error missing field: schema events/facts are open objects, ours require the AlertEvent keys
export type _IncE2 = Assert<SchemaFitsOurs<Resp<'/incidents/{incident_id}/evidence', 'get'>, RawIncidentEvidence>>
// @ts-expect-error type: Incident (Date, enums) and no recommended_actions; the endpoint returns IncidentDetailResponse
export type _IncS1 = Assert<OursFitSchema<RawIncidentStatusResponse, Resp<'/incidents/{incident_id}/status', 'post'>>>
// @ts-expect-error missing field: recommended_actions + enum narrowing
export type _IncS2 = Assert<SchemaFitsOurs<Resp<'/incidents/{incident_id}/status', 'post'>, RawIncidentStatusResponse>>
export type _BIncS = Assert<OursFitSchema<{ status: string }, Body<'/incidents/{incident_id}/status', 'post'>>>

// ---- alerts
// @ts-expect-error type: Date timestamps, string-literal enums for severity/status/zone/system_type
export type _Al1 = Assert<OursFitSchema<AlertsList, Resp<'/alerts', 'get'>>>
// @ts-expect-error enum narrowing + Date
export type _Al2 = Assert<SchemaFitsOurs<Resp<'/alerts', 'get'>, AlertsList>>
export type _AlD1 = Assert<OursFitSchema<RawAlertDetail, Resp<'/alerts/{alert_id}', 'get'>>>
// @ts-expect-error enum narrowing (detection_method, zone, system_type); evidence is an open object in the schema, ours requires keys
export type _AlD2 = Assert<SchemaFitsOurs<Resp<'/alerts/{alert_id}', 'get'>, RawAlertDetail>>

// ---- dashboard legacy view routes
export type _DF1 = Assert<OursFitSchema<DashboardFiltersResponse, Resp<'/dashboard/filters', 'get'>>>
// @ts-expect-error nullability: schema systems[].assets is nullable
export type _DF2 = Assert<SchemaFitsOurs<Resp<'/dashboard/filters', 'get'>, DashboardFiltersResponse>>
// @ts-expect-error type: window from/to/as_of typed Date, wire is string
export type _DO1 = Assert<OursFitSchema<DashboardOverview, Resp<'/dashboard/overview', 'get'>>>
// @ts-expect-error type: Date vs string in window
export type _DO2 = Assert<SchemaFitsOurs<Resp<'/dashboard/overview', 'get'>, DashboardOverview>>
// @ts-expect-error type: Date in window/buckets; access_granted typed null[] and events_by_system fixed keys
export type _DT1 = Assert<OursFitSchema<DashboardTrends, Resp<'/dashboard/trends', 'get'>>>
// @ts-expect-error type + missing field: events_by_system is an open object; nullable series values; Date
export type _DT2 = Assert<SchemaFitsOurs<Resp<'/dashboard/trends', 'get'>, DashboardTrends>>
// @ts-expect-error type: Date in window/last_seen; enum literals for building/status/reason
export type _DE1 = Assert<OursFitSchema<EquipmentHealth, Resp<'/dashboard/equipment-health', 'get'>>>
// @ts-expect-error nullability (reason, last_seen) + enum narrowing + Date
export type _DE2 = Assert<SchemaFitsOurs<Resp<'/dashboard/equipment-health', 'get'>, EquipmentHealth>>

// ---- freshness / liveness / data gaps
export type _Fr1 = Assert<OursFitSchema<RawFreshness, Resp<'/api/v1/freshness', 'get'>>>
// @ts-expect-error enum narrowing (freshness, record_kind) + nullability (building_code, last_observed_at, age_seconds, intervals); fix would ripple into normalize.ts
export type _Fr2 = Assert<SchemaFitsOurs<Resp<'/api/v1/freshness', 'get'>, RawFreshness>>
// Liveness: our items are unknown[] (open), so only the envelope is compared.
type LivenessEnv = 'evaluated_at' | 'evaluation_age_seconds' | 'snapshot_stale' | 'limit' | 'offset' | 'total' | 'next_offset'
export type _Lv1 = Assert<OursFitSchema<Pick<RawLiveness, LivenessEnv>, Pick<Resp<'/api/v1/sources/liveness', 'get'>, LivenessEnv>>>
// @ts-expect-error nullability: evaluated_at/evaluation_age_seconds are nullable in the schema; fix would ripple
export type _Lv2 = Assert<SchemaFitsOurs<Pick<Resp<'/api/v1/sources/liveness', 'get'>, LivenessEnv>, Pick<RawLiveness, LivenessEnv>>>
export type _Dg1 = Assert<OursFitSchema<RawDataGaps, Resp<'/api/v1/data-gaps', 'get'>>>
// @ts-expect-error enum narrowing (record_kind) + nullability (intervals, cause_updated_at, last_evaluated_at); fix would ripple
export type _Dg2 = Assert<SchemaFitsOurs<Resp<'/api/v1/data-gaps', 'get'>, RawDataGaps>>

// ---- chat
export type _Cq1 = Assert<OursFitSchema<RawChatQuestions, Resp<'/chat/questions', 'get'>>>
// @ts-expect-error type: schema extra is an open array (any[]); ours string[]
export type _Cq2 = Assert<SchemaFitsOurs<Resp<'/chat/questions', 'get'>, RawChatQuestions>>
// @ts-expect-error type: window is unknown in ours, schema has {hours} | null
export type _Cr1 = Assert<OursFitSchema<RawChatReply, Resp<'/chat', 'post'>>>
// @ts-expect-error optionality: schema count is optional and window/session_state are typed differently
export type _Cr2 = Assert<SchemaFitsOurs<Resp<'/chat', 'post'>, RawChatReply>>
export type _BChat = Assert<OursFitSchema<RawChatRequest, Body<'/chat', 'post'>>>

// ---- analytics
// @ts-expect-error type: rows are Record<string, unknown> in ours; schema rows are typed with required keys
export type _An1 = Assert<OursFitSchema<RawAnalyticsResult, Resp<'/api/v1/analytics/execute', 'post'>>>
// @ts-expect-error missing field: schema has required keys we do not model (canonical_*, source_ids, limitation_codes ...)
export type _An2 = Assert<SchemaFitsOurs<Resp<'/api/v1/analytics/execute', 'post'>, RawAnalyticsResult>>
// @ts-expect-error optionality: generator marks after_local required (it has a server default 20:00:00); ours optional is correct
export type _BAn = Assert<OursFitSchema<RawAnalyticsRequest, Body<'/api/v1/analytics/execute', 'post'>>>
