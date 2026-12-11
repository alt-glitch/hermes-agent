/** The portal's page bodies: a config tab's sub-pages as tabs over one card of rows, or a page of its own. */

import type { ReactNode } from 'react'

import { useServices } from '../../app/services'
import { say, subpageOf, type TabDef } from '../catalog'
import { Rows } from '../fields'
import { CONFIG_ROWS } from '../pages/config-rows'
import { PAGE_VIEWS } from '../pages/views'
import { AppliesTo } from '../scope'
import { settingsRoute } from '../tabs'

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
  const { t, navigate } = useServices()
  const current = subpageOf(def, page)
  return (
    <div aria-label={TABLIST_NAMES[def.tab] ?? title} className="sp-tabs" role="tablist">
      {def.subpages.map(subpage => (
        <button
          aria-selected={subpage.id === current?.id}
          className="sp-tab"
          key={subpage.id}
          onClick={() => navigate(settingsRoute(def.tab, subpage.id))}
          role="tab"
          type="button"
        >
          {say(t, subpage.label)}
        </button>
      ))}
    </div>
  )
}

export const Card = ({ children }: { readonly children: ReactNode }) => (
  <div className="sp-rows">{children}</div>
)

export const PortalPageBody = ({
  def,
  page,
  title,
}: {
  readonly def: TabDef
  readonly page: string | null
  readonly title: string
}) => {
  const View = PAGE_VIEWS[def.tab]
  if (View !== undefined) return <View page={page} shell="portal" />
  const rows = CONFIG_ROWS[def.tab]
  if (rows === undefined) return null
  const current = subpageOf(def, page)
  return (
    <>
      <AppliesTo />
      <PortalTabs def={def} page={page} title={title} />
      <div className="sp-stack">
        <Card>
          <Rows rows={rows[current?.id ?? ''] ?? []} />
        </Card>
      </div>
    </>
  )
}
