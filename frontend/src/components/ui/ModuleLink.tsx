import type { ComponentProps } from 'react'
import { Link } from 'react-router'
import { useModules } from '@/api/hooks/useModules'
import { routeModule } from '@/lib/widgetModules'

/** A link to another screen. If that screen's module is disabled it renders its children as plain text (with `plainClassName`), never a dead link. */
export function ModuleLink({ to, plainClassName, children, ...rest }: ComponentProps<typeof Link> & { to: string; plainClassName?: string }) {
  const { isModuleEnabled } = useModules()
  if (!isModuleEnabled(routeModule(to))) return <span className={plainClassName}>{children}</span>
  return <Link to={to} {...rest}>{children}</Link>
}
