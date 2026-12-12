/** A page's sub-pages as tabs under the portal title; choosing one changes the route's `page`. */

import { useOpenSettings } from '../scope'
import { useServices } from '../../app/services'
import { say, subpageOf, type TabDef } from '../catalog'

/** Main names the Browser tab list by the section id, not its title. */
const TABLIST_NAMES: Partial<Record<string, string>> = { 'config:browser': 'browser' }

export const PortalTabs = ({
  def,
  page,
  title,
}: {
  readonly def: TabDef
  readonly page: string | null
  readonly title: string
}) => {
  const { t } = useServices()
  const openSettings = useOpenSettings()
  const current = subpageOf(def, page)
  return (
    <div aria-label={TABLIST_NAMES[def.tab] ?? title} className="sp-tabs" role="tablist">
      {def.subpages.map(subpage => (
        <button
          aria-selected={subpage.id === current?.id}
          className="sp-tab"
          key={subpage.id}
          onClick={() => openSettings(def.tab, subpage.id)}
          role="tab"
          type="button"
        >
          {say(t, subpage.label)}
        </button>
      ))}
    </div>
  )
}
