import type { ReactNode } from 'react'
import { MockBadge } from '@/components/ui/MockBadge'
import { t } from '@/lib/i18n'

/** Shared frame for the public pages (login and account links): one centered card, outside the app shell. */
export function AuthLayout({ title, subtitle, children }: { title: string; subtitle?: string; children: ReactNode }) {
  return (
    <main className="flex min-h-dvh items-center justify-center p-6">
      <div className="w-full max-w-sm space-y-4 rounded-lg border border-border bg-surface p-6">
        <div className="space-y-1">
          <div className="flex items-center justify-between gap-2">
            <p className="text-sm font-medium text-muted">{t('app.name')}</p>
            <MockBadge module="auth" />
          </div>
          <h1 className="text-xl font-semibold">{title}</h1>
          {subtitle && <p className="text-muted">{subtitle}</p>}
        </div>
        {children}
      </div>
    </main>
  )
}
