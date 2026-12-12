import type { Incident } from '@/api/normalize'
import type { Column } from '@/components/data/DataTable'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { SeverityBadge } from '@/components/ui/SeverityBadge'
import { StatusPill } from '@/components/ui/StatusPill'
import { formatNumber } from '@/lib/format'
import { t, tDynamic } from '@/lib/i18n'

export const ruleLabel = (rule: string) => tDynamic(`incident.rule.${rule}`, 'incident.rule.other')

/** Rows keep the API order (already ranked); `rank` is not shown. Hidden columns are all in the drawer. */
export const incidentColumns: Column<Incident>[] = [
  { key: 'severity', header: t('incidents.col.severity'), cell: (i) => <SeverityBadge severity={i.severity} /> },
  {
    key: 'title',
    primary: true,
    header: t('incidents.col.title'),
    className: 'w-full max-w-0 min-w-64',
    cell: (i) => <span className="block truncate font-medium" title={i.title}>{i.title}</span>,
  },
  { key: 'status', header: t('incidents.col.status'), cell: (i) => <StatusPill status={i.status} /> },
  { key: 'location', header: t('incidents.col.location'), hideBelow: 'md', cell: (i) => `${i.building} · ${i.zone}` },
  { key: 'alerts', header: t('incidents.col.alerts'), className: 'text-end', cell: (i) => formatNumber(i.alertIds.length) },
  { key: 'first', header: t('incidents.col.firstSeen'), hideBelow: 'lg', cell: (i) => <RelativeTime iso={i.firstTs} /> },
  { key: 'last', header: t('incidents.col.lastSeen'), cell: (i) => <RelativeTime iso={i.lastTs} /> },
  {
    key: 'rule',
    header: t('incidents.col.rule'),
    hideBelow: 'lg',
    cell: (i) => <span title={i.groupingRule}>{ruleLabel(i.groupingRule)}</span>,
  },
]
