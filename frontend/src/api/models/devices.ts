// Shapes of /devices/* (app/api/devices_api.py).
import type { TicketStatus } from './tickets'

export interface DeviceRef {
  asset_id: number
  asset_code: string
  asset_name: string
  building_code: string
  system_code: string
  engineer: string | null
  ticket: { id: number; number: string; status: TicketStatus } | null
}

export interface DeviceProblem extends DeviceRef {
  state: 'disconnected' | 'back_online'
  down_since: string | null
  last_disconnected_at: string
  reconnected_at: string | null
  disconnections: number
  advice: 'replace' | 'repair' | null
}

export interface SilentDevice extends DeviceRef {
  last_data_at: string
}

export interface DeviceList<T> {
  items: T[]
  total: number
  buildings: string[]
  systems: string[]
}

export interface DeviceHistory {
  asset_id: number
  outages: { start: string; end: string | null }[]
  reviews: { action: 'solved' | 'removed'; reason: string; by: string | null; at: string }[]
  tickets: { id: number; number: string; title: string; status: TicketStatus; reason: string | null }[]
}
