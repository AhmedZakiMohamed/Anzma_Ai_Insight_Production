import { LayoutDashboard } from 'lucide-react'
import { DisabledReason } from '@/components/admin/DisabledReason'
import { usePermissions } from '@/api/hooks/usePermissions'
import { Button } from '@/components/ui/button'
import { t } from '@/lib/i18n'

/** Entry to customize mode. Disabled without dashboard.customize; a 403 on save stays the safety net. */
export function CustomizeButton({ onClick, disabledReason: extra }: { onClick: () => void; disabledReason?: string }) {
  const disabledReason = usePermissions().denyReason('dashboard.customize') ?? extra
  return (
    <DisabledReason reason={disabledReason}>
      <Button variant="outline" size="sm" disabled={!!disabledReason} onClick={onClick}>
        <LayoutDashboard aria-hidden />
        {t('builder.customize')}
      </Button>
    </DisabledReason>
  )
}
