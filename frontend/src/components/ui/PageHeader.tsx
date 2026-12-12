import type { ReactNode } from 'react'
import { AsOfStamp } from '@/components/ui/AsOfStamp'
import { MockBadge } from '@/components/ui/MockBadge'
import type { MockModule } from '@/mocks/mode'

/** Shared screen header: title, mock marker, data-window subtitle and the single "as of" stamp. */
export function PageHeader({ title, titleAddon, subtitle, asOf, subtitleHidden, actions, mockModule }: {
  title: string
  /** Small markers next to the title (e.g. the layout source). */
  titleAddon?: ReactNode
  subtitle?: string
  asOf?: string
  /** Hide the subtitle from screen readers when a live region already announces it. */
  subtitleHidden?: boolean
  /** Primary screen actions (e.g. Invite user), shown at the end. */
  actions?: ReactNode
  /** Module whose mock switch decides the "Mock data" badge (default: the global VITE_USE_MOCKS). */
  mockModule?: MockModule
}) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-2">
      <div>
        <div className="flex items-center gap-2">
          <h1 className="text-xl font-semibold">{title}</h1>
          <MockBadge module={mockModule} />
          {titleAddon}
        </div>
        {subtitle && <p className="text-sm text-muted" aria-hidden={subtitleHidden || undefined}>{subtitle}</p>}
      </div>
      {asOf && <AsOfStamp iso={asOf} />}
      {actions}
    </div>
  )
}
