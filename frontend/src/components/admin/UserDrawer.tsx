import { useCallback, useState } from 'react'
import { Link } from 'react-router'
import { useAdminUser } from '@/api/hooks/useAdminUsers'
import { isApiError, isForbidden } from '@/api/errors'
import type { AdminUser } from '@/api/normalize'
import { EmptyState, ErrorState, ForbiddenState, LoadingSkeleton } from '@/components/states'
import { Button } from '@/components/ui/button'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { panelId, tabId, TabList } from '@/components/ui/TabList'
import { t } from '@/lib/i18n'
import { usePermissions } from '@/api/hooks/usePermissions'
import { DisabledReason } from './DisabledReason'
import { DiscardChangesDialog } from './DiscardChangesDialog'
import { UserAccessEditor } from './UserAccessEditor'
import { userActions, type UserActionKind } from './userActions'
import { UserProfileForm } from './UserProfileForm'
import { UserStatusPill } from './UserStatusPill'

type Tab = 'profile' | 'access' | 'activity'

/** User drawer (?user=ID&tab=). Both forms stay mounted so switching tabs never loses edits; closing with unsaved changes asks first. */
export function UserDrawer({ id, preview, tab, onTab, meId, onAction, onClose, onCloseFocus }: {
  id: number | undefined
  preview: AdminUser | undefined
  tab: Tab
  onTab: (t: Tab) => void
  meId: number | undefined
  onAction: (k: UserActionKind, u: AdminUser) => void
  onClose: () => void
  onCloseFocus?: () => boolean
}) {
  const q = useAdminUser(id)
  const user = q.data ?? preview
  const [dirty, setDirty] = useState({ profile: false, access: false })
  const [asking, setAsking] = useState(false)
  const anyDirty = dirty.profile || dirty.access
  const onProfileDirty = useCallback((d: boolean) => setDirty((s) => (s.profile === d ? s : { ...s, profile: d })), [])
  const onAccessDirty = useCallback((d: boolean) => setDirty((s) => (s.access === d ? s : { ...s, access: d })), [])
  const reset = () => { setDirty({ profile: false, access: false }); setAsking(false); onClose() }

  const tabs = [
    { value: 'profile' as const, label: t('user.tab.profile') },
    { value: 'access' as const, label: t('user.tab.access') },
    { value: 'activity' as const, label: t('user.tab.activity') },
  ]
  const { denyReason } = usePermissions()
  const actions = user ? userActions(user, meId, denyReason('users.manage')).filter((a) => a.kind !== 'editAccess') : []
  const panel = (v: Tab) => ({ role: 'tabpanel' as const, id: panelId(v), 'aria-labelledby': tabId(v), hidden: tab !== v, tabIndex: 0 })

  return (
    <Sheet open={id !== undefined} onOpenChange={(o) => { if (o) return; if (anyDirty) setAsking(true); else reset() }}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-2xl" onCloseAutoFocus={(e) => { if (onCloseFocus?.()) e.preventDefault() }}>
        <SheetHeader>
          <SheetTitle className="text-xl">{user ? user.displayName : t('user.detail.title')}</SheetTitle>
          <SheetDescription asChild>
            <div className="flex flex-wrap items-center gap-2">
              {user && (
                <>
                  <UserStatusPill status={user.status} />
                  {user.id === meId && <span className="rounded-sm border border-border-strong px-1 text-xs">{t('users.you')}</span>}
                  <span dir="ltr">{user.email}</span>
                </>
              )}
            </div>
          </SheetDescription>
        </SheetHeader>

        {q.isPending && !preview && q.fetchStatus !== 'idle' && <div className="px-4"><LoadingSkeleton rows={6} /></div>}
        {q.isError && !user && (
          <div className="px-4">
            {isForbidden(q.error) ? <ForbiddenState message={q.error.message} /> : isApiError(q.error) && q.error.status === 404
              ? <EmptyState bare title={t('user.notFound.title')} body={t('user.notFound.body')} />
              : <ErrorState error={q.error} onRetry={() => void q.refetch()} />}
          </div>
        )}
        {user && (
          <div className="space-y-4 px-4 pb-6">
            <div role="group" aria-label={t('user.actions.label')} className="flex flex-wrap gap-2">
              {actions.map((a) => (
                <DisabledReason key={a.kind} reason={a.reason}>
                  <Button variant="outline" size="sm" disabled={!!a.reason} onClick={() => onAction(a.kind, user)}>
                    <a.icon aria-hidden />
                    {a.label}
                  </Button>
                </DisabledReason>
              ))}
            </div>
            <TabList label={t('user.tabs.label')} tabs={tabs} value={tab} onChange={onTab} />
            <div {...panel('profile')}><UserProfileForm key={user.id} user={user} onDirty={onProfileDirty} /></div>
            <div {...panel('access')}><UserAccessEditor key={user.id} user={user} onDirty={onAccessDirty} /></div>
            <div {...panel('activity')} className="space-y-3">
              <p className="text-sm text-muted">{t('user.activity.body')}</p>
              <Button variant="outline" asChild>
                <Link to={`/admin/audit?target_type=user&target_id=${user.id}`}>{t('admin.viewAudit')}</Link>
              </Button>
            </div>
          </div>
        )}
        <DiscardChangesDialog open={asking} onKeep={() => setAsking(false)} onDiscard={reset} />
      </SheetContent>
    </Sheet>
  )
}
