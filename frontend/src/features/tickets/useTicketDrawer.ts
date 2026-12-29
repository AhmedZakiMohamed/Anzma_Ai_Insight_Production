import { useRef } from 'react'
import { useDrawerParam } from '../admin/useDrawerParam'

/** The open ticket (?ticket=ID) and focus return to its row, shared by both ticket screens. */
export function useTicketDrawer() {
  const [ticketId, openTicket] = useDrawerParam('ticket')
  const lastOpened = useRef<number | undefined>(undefined)
  return {
    ticketId,
    open: (id: number) => { lastOpened.current = id; openTicket(id) },
    close: () => openTicket(null),
    restoreFocus: () => {
      const el = document.querySelector<HTMLElement>(`tr[data-row-key="${lastOpened.current}"] button`)
      el?.focus()
      return !!el
    },
  }
}
