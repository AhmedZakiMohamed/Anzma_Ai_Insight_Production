import { systemLabel, type Alert } from '@/api/normalize'
import type { Column } from '@/components/data/DataTable'
import { DetectionLabel } from '@/components/ui/DetectionLabel'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { SeverityBadge } from '@/components/ui/SeverityBadge'
import { StatusPill } from '@/components/ui/StatusPill'
import { t } from '@/lib/i18n'

export const alertColumns: Column<Alert>[] = [
  { key: 'severity', header: t('alerts.col.severity'), cell: (a) => <SeverityBadge severity={a.severity} /> },
  {
    key: 'title',
    primary: true,
    header: t('alerts.col.title'),
    className: 'w-full max-w-0 min-w-64',
    cell: (a) => <span className="block truncate font-medium" title={a.title}>{a.title}</span>,
  },
  { key: 'asset', header: t('alerts.col.asset'), hideBelow: 'lg', cell: (a) => a.assetName || t('common.na') },
  { key: 'system', header: t('alerts.col.system'), cell: (a) => systemLabel(a.systemType) },
  { key: 'detection', header: t('alerts.col.detection'), hideBelow: 'lg', cell: (a) => <DetectionLabel method={a.detectionMethod} icon={false} /> },
  { key: 'status', header: t('alerts.col.status'), cell: (a) => <StatusPill status={a.status} /> },
  { key: 'detected', header: t('alerts.col.detected'), cell: (a) => <RelativeTime iso={a.detectedTs} /> },
]
