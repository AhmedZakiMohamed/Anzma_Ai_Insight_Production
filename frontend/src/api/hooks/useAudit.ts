import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { USE_MOCKS } from '@/mocks'
import { mockAudit } from '@/mocks/admin'
import type { RawAuditList } from '../models/admin'
import { request } from '../client'
import { keys } from '../keys'
import { auditFiltersToQuery, auditRangeInvalid, normalizeAuditEntry, type AuditFilters } from '../normalize'

/** GET /admin/audit (audit.view). DRAFT shape. Newest first, server paging. Not sent while the date range is inverted. */
export function useAudit(filters: AuditFilters) {
  return useQuery({
    queryKey: keys.admin.audit(filters),
    enabled: !auditRangeInvalid(filters),
    queryFn: async () => {
      const res = USE_MOCKS ? await mockAudit(filters) : await request<RawAuditList>('/admin/audit', { query: auditFiltersToQuery(filters) })
      return { items: res.items.map(normalizeAuditEntry), total: res.total, nextOffset: res.next_offset }
    },
    placeholderData: keepPreviousData,
  })
}
