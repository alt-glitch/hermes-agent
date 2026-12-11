/**
 * Advanced: the power-user config rows, with a search over them. The portal's first sub-page
 * also holds config export/import/reset and links to the pages that moved out of Advanced.
 */

import { IconSearch } from '@tabler/icons-react'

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
import type { PageViewProps } from './views'

/** Main's own English copy for the links (not in the catalog). */
const MORE = {
  description: 'Additional workspace-wide tools and plugin configuration.',
  backup: 'Back up or transfer your Hermes setup and agents',
  keys: 'Tool credentials, provider keys, and custom environment variables',
  plugins: 'Configure installed desktop and agent plugins',
} as const

const Search = ({ shell }: { readonly shell: 'portal' | 'classic' }) => {
  const { t } = useServices()
  const placeholder = t.t('settings.search.advancedPlaceholder')
  return (
    <label className="s-search-box">
      {shell === 'portal' ? <IconSearch aria-hidden size={16} /> : <IconSearch size={16} />}
      <input aria-label={placeholder} placeholder={placeholder} type="text" />
    </label>
  )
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
  const def = tabDef('config:advanced')
  const current = subpageOf(def, page)?.id ?? 'desktop'
  const rows = CONFIG_ROWS['config:advanced']?.[current] ?? []
  if (shell === 'classic')
    return (
      <>
        <AppliesTo />
        <Search shell="classic" />
        <div className="sc-rows">
          <Rows rows={rows} />
        </div>
      </>
    )
  return (
    <>
      <AppliesTo />
      <PortalTabs def={def} page={page} title={t.t('settings.sections.advanced')} />
      <div className="s-stack">
        <div className="s-search-wrap">
          <Search shell="portal" />
        </div>
        {current === 'desktop' ? (
          <PortalDesktopExtras rows={rows} />
        ) : (
          <Card>
            <Rows rows={rows} />
          </Card>
        )}
      </div>
    </>
  )
}
