// From docs/frontend-contract.md section 4 (Realtime). Items are raw alerts, oldest first.
import type { RawAlert } from './alert_detail'

export interface AlertStreamLatest {
  latest_event_id: number
}

export interface AlertStreamPage {
  items: RawAlert[]
  after_id: number
  next_after_id: number
  has_more: boolean
}
