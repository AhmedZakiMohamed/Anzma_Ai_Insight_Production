import { TriangleAlert } from 'lucide-react'
import type { Team, TeamPerson } from '@/api/models/teams'
import { buildingLabel, systemLabel } from '@/components/admin/scopeText'
import type { Column } from '@/components/data/DataTable'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { personName } from './teamLogic'

const truncated = (text: string) => <span className="block truncate" title={text}>{text}</span>
const person = (p: TeamPerson | null | undefined) => (p ? truncated(personName(p)) : <span className="text-muted">{t('teams.nobody')}</span>)

/** Columns hidden on narrow screens are all in the drawer. */
export const teamColumns = (buildingNames: Map<string, string>): Column<Team>[] => [
  {
    key: 'name',
    primary: true,
    header: t('teams.field.name'),
    className: 'min-w-40',
    cell: (r) => (
      <span className="flex items-center gap-2">
        <span className="truncate font-medium" title={r.name}>{r.name}</span>
        {r.is_default && <span className="shrink-0 rounded-sm border border-border-strong px-1 text-xs text-muted">{t('teams.default')}</span>}
      </span>
    ),
  },
  { key: 'role', header: t('teams.field.role'), hideBelow: 'md', cell: (r) => r.role_name },
  { key: 'members', header: t('teams.field.members'), className: 'text-end', cell: (r) => formatNumber(r.members.length) },
  { key: 'duty', header: t('teams.field.onDuty'), className: 'max-w-40', cell: (r) => person(r.members.find((m) => m.user_id === r.on_duty_user_id)) },
  { key: 'leader', header: t('teams.field.leader'), hideBelow: 'lg', className: 'max-w-40', cell: (r) => person(r.leader) },
  {
    key: 'gets',
    header: t('teams.section.gets'),
    hideBelow: 'lg',
    className: 'w-full max-w-0 min-w-48',
    cell: (r) => truncated(
      r.rules.map((x) => `${tf('scope.pair', { building: buildingLabel(x.building_code, buildingNames), system: systemLabel(x.system_type_code) })} (${t(`teams.severity.${x.min_severity}`)}${x.when === 'always' ? '' : `, ${t(`teams.when.${x.when}`)}`})`).join('; ')
      || t('teams.gets.none'),
    ),
  },
  { key: 'time', header: t('teams.col.time'), hideBelow: 'lg', cell: (r) => tf('teams.col.time.value', { urgent: r.urgent_hours, normal: r.normal_hours, low: r.low_hours }) },
  {
    key: 'warnings',
    header: t('teams.col.warnings'),
    cell: (r) => r.warnings.length === 0 ? <span className="text-muted">{t('common.dash')}</span> : (
      <span className="inline-flex items-center gap-1 text-warning" title={r.warnings.map((w) => w.message).join(' ')}>
        <TriangleAlert className="size-3.5" aria-hidden />
        {formatNumber(r.warnings.length)}
        <span className="sr-only">: {r.warnings.map((w) => w.message).join(' ')}</span>
      </span>
    ),
  },
]
