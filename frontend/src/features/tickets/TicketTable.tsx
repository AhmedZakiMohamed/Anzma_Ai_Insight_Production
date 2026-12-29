import type { Ticket } from '@/api/models/tickets'
import { DataTable } from '@/components/data/DataTable'
import { ticketColumns } from './ticketColumns'

export function TicketTable({ label, rows, selected, busy, onOpen }: {
  label: string
  rows: Ticket[]
  selected: number | undefined
  busy?: boolean
  onOpen: (id: number) => void
}) {
  return <DataTable label={label} columns={ticketColumns} rows={rows} rowKey={(r) => r.id} onRowOpen={(r) => onOpen(r.id)} selectedKey={selected} busy={busy} />
}
