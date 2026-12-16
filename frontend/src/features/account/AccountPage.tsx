import { useMe } from '@/api/hooks/useMe'
import { ChangePasswordForm } from '@/components/account/ChangePasswordForm'
import { ResetLinkRow } from '@/components/account/ResetLinkRow'
import { ErrorState, LoadingSkeleton } from '@/components/states'
import { MockBadge } from '@/components/ui/MockBadge'
import { t } from '@/lib/i18n'
import { usePageTitle } from '@/lib/usePageTitle'

function Field({ label, value, ltr }: { label: string; value: string; ltr?: boolean }) {
  return (
    <div>
      <dt className="text-sm text-muted">{label}</dt>
      <dd dir={ltr ? 'ltr' : undefined} className="text-start">{value}</dd>
    </div>
  )
}

/** /account: profile (read-only) and security. No sidebar entry; reached from the user menu. */
export function AccountPage() {
  usePageTitle(t('account.page.title'))
  const me = useMe()
  const user = me.data
  const managed = !!user?.auth_provider && user.auth_provider !== 'local'

  return (
    <div className="space-y-6">
      <div>
        <div className="flex items-center gap-2">
          <h1 id="page-title" tabIndex={-1} className="text-xl font-semibold focus-visible:outline-offset-2">{t('account.page.title')}</h1>
          <MockBadge module="auth" />
        </div>
        <p className="text-sm text-muted">{t('account.page.subtitle')}</p>
      </div>
      {me.isPending ? (
        <LoadingSkeleton rows={4} />
      ) : me.isError || !user ? (
        <ErrorState error={me.error} onRetry={() => me.refetch()} />
      ) : (
        <>
          <section aria-labelledby="profile-h" className="space-y-3 rounded-lg border border-border bg-surface p-6">
            <h2 id="profile-h" className="text-base font-semibold">{t('account.profile.title')}</h2>
            <dl className="grid gap-3 sm:grid-cols-2">
              <Field label={t('account.profile.name')} value={user.display_name || t('common.dash')} />
              <Field label={t('account.profile.email')} value={user.email || t('common.dash')} ltr />
              <Field label={t('account.profile.roles')} value={user.roles && user.roles.length > 0 ? user.roles.join(', ') : t('common.dash')} />
            </dl>
          </section>
          <section aria-labelledby="security-h" className="space-y-4 rounded-lg border border-border bg-surface p-6">
            <h2 id="security-h" className="text-base font-semibold">{t('account.security.title')}</h2>
            {user.authDisabled ? (
              <p>{t('account.authDisabled')}</p>
            ) : managed ? (
              <p>{t('account.managed')}</p>
            ) : (
              <>
                <h3 className="text-sm font-medium">{t('account.change.title')}</h3>
                <ChangePasswordForm />
                {user.email && <ResetLinkRow email={user.email} />}
              </>
            )}
          </section>
        </>
      )}
    </div>
  )
}
