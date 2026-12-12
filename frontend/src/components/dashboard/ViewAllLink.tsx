import { ArrowRight } from 'lucide-react'
import { useModules } from '@/api/hooks/useModules'
import { routeModule } from '@/lib/widgetModules'
import { Link } from 'react-router'
import { t, tf } from '@/lib/i18n'

export function ViewAllLink({ to, title }: { to: string; title: string }) {
  const { isModuleEnabled } = useModules()
  if (!isModuleEnabled(routeModule(to))) return null
  return (
    <Link
      to={to}
      aria-label={tf('builder.viewAll.label', { title })}
      className="inline-flex items-center gap-1 rounded-sm text-xs font-medium text-primary hover:underline focus-visible:outline-offset-2"
    >
      {t('builder.viewAll')}
      <ArrowRight className="size-3 rtl:rotate-180" aria-hidden />
    </Link>
  )
}
