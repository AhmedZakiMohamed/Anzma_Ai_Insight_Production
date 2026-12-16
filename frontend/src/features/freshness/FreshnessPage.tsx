import { useDashboardParams } from '@/components/filters/useDashboardParams'
import { panelId, tabId, TabList } from '@/components/ui/TabList'
import { PageHeader } from '@/components/ui/PageHeader'
import { t } from '@/lib/i18n'
import { FreshnessTab } from './FreshnessTab'
import { GapsTab } from './GapsTab'
import { LivenessTab } from './LivenessTab'
import { TABS, useFreshnessParams } from './useFreshnessParams'

const TAB_VIEWS = { freshness: FreshnessTab, liveness: LivenessTab, gaps: GapsTab }

export function FreshnessPage() {
  const p = useFreshnessParams()
  const global = useDashboardParams()
  const View = TAB_VIEWS[p.tab]
  return (
    <div className="space-y-4">
      <PageHeader title={t('page.freshness.title')} subtitle={t('freshness.subtitle')} mockModule="freshness" />
      <TabList
        label={t('freshness.tabs.label')}
        tabs={TABS.map((v) => ({ value: v, label: t(`freshness.tab.${v}`) }))}
        value={p.tab}
        onChange={(tab) => p.update({ tab })}
      />
      <div role="tabpanel" id={panelId(p.tab)} aria-labelledby={tabId(p.tab)} className="space-y-4">
        <View key={p.tab} p={p} global={global} />
      </div>
    </div>
  )
}
