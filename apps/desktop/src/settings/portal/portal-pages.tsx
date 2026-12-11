/** The portal's page bodies: a config tab's sub-pages as tabs over one card of rows, or a page of its own. */

import type { ReactNode } from 'react'

import { subpageOf, type TabDef } from '../catalog'
import { Rows } from '../fields'
import { CONFIG_ROWS } from '../pages/config-rows'
import { PAGE_VIEWS, PORTAL_VIEWS } from '../pages/views'
import { AppliesTo } from '../scope'
import { PortalTabs } from './portal-tabs'

export const Card = ({ children }: { readonly children: ReactNode }) => (
  <div className="sp-rows">{children}</div>
)

/** Where main ends a page's first card: the rows that explain a page stand apart from its settings. */
const SPLITS: Partial<Record<string, Readonly<Record<string, number>>>> = {
  'config:voice': { conversation: 2 },
  'config:memory': { persistent: 1 },
}

export const PortalPageBody = ({
  def,
  page,
  title,
}: {
  readonly def: TabDef
  readonly page: string | null
  readonly title: string
}) => {
  const View = PORTAL_VIEWS[def.tab] ?? PAGE_VIEWS[def.tab]
  if (View !== undefined) return <View page={page} shell="portal" />
  const rows = CONFIG_ROWS[def.tab]
  if (rows === undefined) return null
  const current = subpageOf(def, page)?.id ?? ''
  const all = rows[current] ?? []
  const split = SPLITS[def.tab]?.[current] ?? all.length
  return (
    <>
      <AppliesTo />
      <PortalTabs def={def} page={page} title={title} />
      <div className="sp-stack">
        <Card>
          <Rows rows={all.slice(0, split)} />
        </Card>
        {split < all.length && (
          <div className="sp-rows sp-rows-next">
            <Rows rows={all.slice(split)} />
          </div>
        )}
      </div>
    </>
  )
}
