// Hand-written from app/api/bms_connections_api.py (response models). Secrets are never part of these shapes: `secrets` only says which exist.
export type FieldKind = 'text' | 'number' | 'password' | 'boolean'
export type FieldGroup = 'connection' | 'authentication' | 'security' | 'advanced'

export interface ProfileField {
  name: string
  label: string
  kind: FieldKind
  group: FieldGroup
  required: boolean
  default: string | number | boolean | null
  help: string
  secret: boolean
  min: number | null
  max: number | null
  placeholder: string
  show_when: { field: string; equals: string | number | boolean } | null
}

export interface ConnectionProfile {
  profile_id: string
  adapter_id: string
  title: string
  protocol: string
  vendor: string | null
  product: string | null
  /** "vendor-specific" = a connector written for that vendor's product; "protocol-only" = a standard protocol, no vendor claim. */
  vendor_support: 'vendor-specific' | 'protocol-only'
  summary: string
  authentication: string[]
  limitations: string[]
  fixed: Record<string, string>
  fields: ProfileField[]
}

export interface ProfilesResponse { items: ConnectionProfile[]; runtime_configured: boolean; secret_storage_configured: boolean }

export type StageId = 'configuration' | 'destination' | 'dns' | 'tcp' | 'tls' | 'authentication' | 'protocol' | 'read_service'
export type StageStatus = 'passed' | 'warning' | 'failed' | 'not_applicable' | 'not_run'
export type ConnectionStatus = 'untested' | 'connected' | 'connected_with_warnings' | 'connection_failed' | 'authentication_failed' | 'configuration_invalid' | 'connection_lost'

export interface TestStage {
  id: string
  status: string
  message: string
  category: string | null
  code: string | null
  hint: string | null
  details: Record<string, unknown>
  started_at: string | null
  duration_ms: number | null
}

export interface ConnectionTest {
  test_id: number
  tested_at: string | null
  duration_ms: number
  status: ConnectionStatus
  ok: boolean
  category: string | null
  code: string | null
  failed_stage: string | null
  warnings: string[]
  stages: TestStage[]
  config_version: number
}

export interface BmsConnection {
  connection_id: string
  name: string
  profile_id: string
  adapter_id: string
  protocol: string
  vendor: string | null
  product_model: string | null
  building_code: string | null
  values: Record<string, string | number | boolean>
  secrets: Record<string, boolean>
  status: ConnectionStatus
  last_tested_at: string | null
  last_success_at: string | null
  config_version: number
  can_test: boolean
  test_blocked: { code: string; retry_after_seconds: number | null; message: string } | null
  last_test: ConnectionTest | null
  history?: ConnectionTest[] | null
  created_at: string | null
  updated_at: string | null
}

export interface ConnectionInput {
  name: string
  profile_id?: string
  vendor: string | null
  product_model: string | null
  building_code: string | null
  values: Record<string, string | number | boolean>
  config_version?: number
}
