/**
 * Advanced: the power-user config rows, with a search over them. The portal's first sub-page
 * also holds config export/import/reset and links to the pages that moved out of Advanced.
 */

import { useMemo } from 'react'

import { useServices } from '../../app/services'
import { Button, Card, LinkRow, Section } from '../blocks'
import { subpageOf, tabDef } from '../catalog'
import { Rows, type RowDef } from '../fields'
import { PortalTabs } from '../portal/portal-tabs'
import { SettingRow } from '../row'
import { AppliesTo } from '../scope'
import { settingsRoute } from '../tabs'
import { CONFIG_ROWS } from './config-rows'
import { ResetConfirm, useConfigTransfer } from '../transfer'
import { PageSearchField, Searchable, usePageSearch } from '../page-search'
import { ADVANCED_SEARCH, fieldEntries, searchEntries } from '../search'
import type { PageViewProps } from './views'

/** Main's own English copy for the links (not in the catalog). */
const MORE = {
  description: 'Additional workspace-wide tools and plugin configuration.',
  backup: 'Back up or transfer your Hermes setup and agents',
  keys: 'Tool credentials, provider keys, and custom environment variables',
  plugins: 'Configure installed desktop and agent plugins',
} as const

/** The page's own rows and the config fields it draws, as search hits. */
const useAdvancedSearch = (shell: 'portal' | 'classic') => {
  const { t } = useServices()
  const entries = useMemo(
    () => [
      ...fieldEntries(t, 'config:advanced', CONFIG_ROWS['config:advanced'] ?? {}),
      ...searchEntries(t, shell, 'config:advanced', ADVANCED_SEARCH),
    ],
    [shell, t],
  )
  return usePageSearch(entries)
}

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

export const AdvancedPage = ({ page, shell }: PageViewProps) => {
  const { t } = useServices()
  const search = useAdvancedSearch(shell)
  const def = tabDef('config:advanced')
  const current = subpageOf(def, page)?.id ?? 'desktop'
  const rows = CONFIG_ROWS['config:advanced']?.[current] ?? []
  const field = (
    <PageSearchField placeholder={t.t('settings.search.advancedPlaceholder')} search={search} shell={shell} />
  )
  if (shell === 'classic')
    return (
      <>
        <AppliesTo />
        {field}
        <Searchable search={search} shell="classic" tab="config:advanced">
          <div className="sc-rows">
            <Rows rows={rows} />
          </div>
        </Searchable>
      </>
    )
  return (
    <>
      <AppliesTo />
      <PortalTabs def={def} page={page} title={t.t('settings.sections.advanced')} />
      <div className="s-stack">
        {field}
        <Searchable search={search} shell="portal" tab="config:advanced">
          {current === 'desktop' ? (
            <PortalDesktopExtras rows={rows} />
          ) : (
            <Card>
              <Rows rows={rows} />
            </Card>
          )}
        </Searchable>
      </div>
    </>
  )
}
