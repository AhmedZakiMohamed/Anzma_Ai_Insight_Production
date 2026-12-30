import { CircleCheck, CircleDashed } from 'lucide-react'
import { Link, useNavigate } from 'react-router'
import { useSetupStatus } from '@/api/hooks/useTeams'
import { systemLabel } from '@/components/admin/scopeText'
import { ErrorState, LoadingSkeleton } from '@/components/states'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/PageHeader'
import { t, tf } from '@/lib/i18n'
import { skipSetup } from './setupSkip'

const STEPS = [
  { id: 'roles', to: '/admin/roles', title: 'setup.roles.title', body: 'setup.roles.body', open: 'nav.roles' },
  { id: 'people', to: '/admin/users', title: 'setup.people.title', body: 'setup.people.body', open: 'nav.users' },
  { id: 'teams', to: '/admin/teams', title: 'setup.teams.title', body: 'setup.teams.body', open: 'nav.teams' },
  { id: 'coverage', to: '/admin/teams', title: 'setup.coverage.title', body: 'setup.coverage.body', open: 'nav.teams' },
] as const

export function SetupPage() {
  const q = useSetupStatus()
  const navigate = useNavigate()
  const data = q.data

  return (
    <div className="max-w-2xl space-y-4">
      <PageHeader title={t('page.setup.title')} mockModule="teams" />
      <p className="text-muted">{t('setup.intro')}</p>
      {q.isPending && <LoadingSkeleton />}
      {q.error && !data && <ErrorState error={q.error} onRetry={() => void q.refetch()} />}
      {data && (
        <ol className="space-y-3">
          {STEPS.map((s, i) => {
            const done = data.steps[s.id]
            const Icon = done ? CircleCheck : CircleDashed
            return (
              <li key={s.id} className="space-y-2 rounded-md border border-border bg-surface p-4">
                <div className="flex items-center gap-2">
                  <Icon aria-hidden className={done ? 'size-5 text-primary' : 'size-5 text-muted'} />
                  <h2 className="font-semibold">{`${i + 1}. ${t(s.title)}`}</h2>
                  <span className="ms-auto text-xs text-muted">{t(done ? 'setup.done' : 'setup.todo')}</span>
                </div>
                <p className="text-muted">{t(s.body)}</p>
                {s.id === 'coverage' && data.gaps.length > 0 && (
                  <ul className="space-y-1">
                    {data.gaps.map((g) => (
                      <li key={`${g.building_code} ${g.system_type_code}`}>
                        {tf(g.team_name ? 'setup.gap.team' : 'setup.gap.none', {
                          building: g.building_code, system: systemLabel(g.system_type_code), team: g.team_name ?? '',
                        })}
                      </li>
                    ))}
                  </ul>
                )}
                <Button asChild variant="outline"><Link to={s.to}>{tf('setup.open', { page: t(s.open) })}</Link></Button>
              </li>
            )
          })}
        </ol>
      )}
      {data && !data.has_team && (
        <Button variant="ghost" onClick={() => { skipSetup(); navigate('/') }}>{t('setup.skip')}</Button>
      )}
    </div>
  )
}
