/**
 * Advanced: the power-user config rows, with a search over them. The portal's first sub-page
 * also holds config export/import/reset and links to the pages that moved out of Advanced.
 */

import { useState } from 'react'

import { useServices } from '../../app/services'
import { Button, Card, LinkRow, Section } from '../blocks'
import { say, subpageOf, tabDef } from '../catalog'
import { Rows, type RowDef } from '../fields'
import { PortalTabs } from '../portal/portal-tabs'
import { RowSearch, SearchBox, SettingRow } from '../row'
import { AppliesTo } from '../scope'
import { settingsRoute } from '../tabs'
import { CONFIG_ROWS } from './config-rows'
import { ResetConfirm, useConfigTransfer } from '../transfer'
import type { PageViewProps } from './views'

/** Main's own English copy for the links (not in the catalog). */
const MORE = {
  description: 'Additional workspace-wide tools and plugin configuration.',
  backup: 'Back up or transfer your Hermes setup and agents',
  keys: 'Tool credentials, provider keys, and custom environment variables',
  plugins: 'Configure installed desktop and agent plugins',
} as const

const PortalDesktopExtras = ({ rows }: { readonly rows: readonly RowDef[] }) => {
  const { t, navigate } = useServices()
  const transfer = useConfigTransfer()
  const [desktop, ...rest] = rows
  return (
    <>
      <Card>
        <Rows rows={desktop === undefined ? [] : [desktop]} />
      </Card>
      <Section title={t.t('features.settingsPages.configuration.title')}>
        <Card>
          <SettingRow
            control={
              <Button onClick={() => void transfer.exportConfig().catch(() => undefined)}>
                {t.t('features.settingsPages.configuration.export')}
              </Button>
            }
            description={t.t('features.settingsPages.configuration.exportDesc')}
            label={t.t('settings.exportConfig')}
          />
          <SettingRow
            control={
              <Button onClick={() => void transfer.importConfig().catch(() => undefined)}>
                {t.t('features.settingsPages.configuration.import')}
              </Button>
            }
            description={t.t('features.settingsPages.configuration.importDesc')}
            label={t.t('settings.importConfig')}
          />
          <SettingRow
            control={
              <Button onClick={transfer.askReset}>{t.t('features.settingsPages.configuration.reset')}</Button>
            }
            description={t.t('features.settingsPages.configuration.resetDesc')}
            label={t.t('settings.resetToDefaults')}
          />
        </Card>
      </Section>
      <Section description={MORE.description} title={t.t('features.agentOverview.moreSettings')}>
        <Card>
          <LinkRow
            description={MORE.backup}
            label={t.t('settings.nav.backup')}
            onClick={() => navigate(settingsRoute('backup'))}
          />
          <LinkRow
            description={MORE.keys}
            label={t.t('settings.nav.apiKeys')}
            onClick={() => navigate(settingsRoute('keys'))}
          />
          <LinkRow
            description={MORE.plugins}
            label={t.t('settings.nav.plugins')}
            onClick={() => navigate(settingsRoute('plugins'))}
          />
        </Card>
      </Section>
      <Card>
        <Rows rows={rest} />
      </Card>
      <ResetConfirm transfer={transfer} />
    </>
  )
}

export const AdvancedPage = ({ page }: PageViewProps) => {
  const { t } = useServices()
  const [query, setQuery] = useState('')
  const needle = query.trim().toLocaleLowerCase()
  const def = tabDef('config:advanced')
  const current = subpageOf(def, page)?.id ?? 'desktop'
  const sections = CONFIG_ROWS['config:advanced'] ?? {}
  return (
    <>
      <AppliesTo />
      <PortalTabs def={def} page={page} title={t.t('settings.sections.advanced')} />
      <div className="s-stack s-advanced" data-searching={!!needle}>
        <div className="s-search-wrap">
          <SearchBox
            placeholder={t.t('settings.search.advancedPlaceholder')}
            value={query}
            onChange={setQuery}
          />
        </div>
        <RowSearch value={needle}>
          {def.subpages.map(({ id, label }) => {
            if (!needle && current !== id) return null
            const rows = sections[id] ?? []
            const content =
              id === 'desktop' ? (
                <PortalDesktopExtras key={id} rows={rows} />
              ) : (
                <Card key={id}>
                  <Rows rows={rows} />
                </Card>
              )
            return needle ? (
              <Section key={id} title={say(t, label)}>
                {content}
              </Section>
            ) : (
              content
            )
          })}
        </RowSearch>
        {needle && <p className="s-advanced-empty s-note">{t.t('settings.search.noResults', { query })}</p>}
      </div>
    </>
  )
}
