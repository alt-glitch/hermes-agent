import { IconTrash } from '@tabler/icons-react'
import { useState } from 'react'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { ConfirmDialog } from '../../menus/dialogs'
import { useColorMode } from '../../panes/visibility'
import { removeSkin, resolveSkin, skinChanges, skinChoices } from '../../profiles/appearance'
import { builtin, paletteFor } from '../../profiles/skins'
import { useThemeGallery } from '../../profiles/theme-gallery'
import { Card, Note } from '../blocks'
import { Choice } from '../controls'
import { SearchBox, SettingRow, useRowMatches } from '../row'
import './theme-gallery.css'

export const ThemeGallery = ({ compact = false }: { readonly compact?: boolean }) => {
  const services = useServices()
  const { t } = services
  const { saved, owner, query, busy, write, choose, choices, installed, status, selected, search } =
    useThemeGallery(false)
  const [confirm, remove] = useState<{ label: string; discard: () => Promise<void> } | null>(null)
  const [mode, setMode] = useColorMode()
  const brightness = useStore(services.look, look => look.theme)
  const multiple = useStore(services.profiles.state, state => (state.value?.profiles.length ?? 0) > 1)
  const title = t.t('settings.appearance.themeTitle')
  const description = t.t('settings.appearance.themeDesc')
  const placeholder = t.t('settings.appearance.themeSearchPlaceholder')
  if (!useRowMatches(title, description, placeholder)) return null
  const needle = query.trim().toLowerCase()
  const skins = skinChoices(saved)
    .filter(item => (item.name + ' ' + item.label).toLowerCase().includes(needle))
    .toSorted((a, b) => Number(b.name === selected) - Number(a.name === selected))
  const pick = (name: string) =>
    void write(skinChanges(saved, owner, name)).catch((error: unknown) => {
      services.toasts.show({ kind: 'error', message: error instanceof Error ? error.message : String(error) })
    })
  const removeLabel = t.t('settings.appearance.removeTheme')
  return (
    <Card>
      <SettingRow
        label={title}
        description={description}
        control={
          <Choice
            label={t.t('settings.appearance.colorMode')}
            value={mode}
            onChange={setMode}
            options={(['system', 'light', 'dark'] as const).map(value => ({
              value,
              label: t.t(`settings.modeOptions.${value}.label`),
            }))}
          />
        }
      />
      <div className="s-theme-gallery">
        <SearchBox placeholder={placeholder} value={query} onChange={search} />
        <div className="s-theme-options dt-portal-scrollbar" data-compact={compact}>
          <div className="s-theme-cards">
            {skins.map(item => {
              const skin = resolveSkin(saved, item.name)
              const palette = skin ? paletteFor(skin, brightness).palette : undefined
              return (
                <div key={item.name} className="s-theme-item">
                  <button
                    type="button"
                    aria-pressed={selected === item.name}
                    disabled={!!busy}
                    onClick={() => pick(item.name)}
                    className="s-theme-pick"
                  >
                    <span
                      aria-hidden
                      className="s-theme-preview"
                      style={{ background: palette?.[0], color: palette?.[1] }}
                    >
                      <span style={{ background: palette?.[5] }} />
                      <span style={{ background: palette?.[2] }} />
                    </span>
                    <span>{item.label}</span>
                    {item.name === 'portal' && (
                      <small>{t.t('features.appearanceOverview.defaultBadge')}</small>
                    )}
                  </button>
                  {!builtin(item.name) && (
                    <button
                      type="button"
                      className="s-theme-remove"
                      aria-label={removeLabel + ' ' + item.label}
                      disabled={!!busy}
                      onClick={() =>
                        remove({ label: item.label, discard: () => write(removeSkin(saved, item.name)) })
                      }
                    >
                      <IconTrash size={14} />
                    </button>
                  )}
                </div>
              )
            })}
          </div>
          {needle && (
            <section aria-label="VS Code Marketplace">
              <h4>VS Code Marketplace</h4>
              {status && <Note>{status}</Note>}
              {choices.map(item => (
                <button
                  className="s-theme-result"
                  key={item.id}
                  type="button"
                  disabled={!!busy}
                  onClick={() => void choose(item.id)}
                >
                  <span>
                    {item.label}
                    <small>{item.id}</small>
                  </span>
                  <span>
                    {busy === item.id
                      ? t.t('commandCenter.installTheme.installing')
                      : installed.has(item.id.toLowerCase())
                        ? t.t('commandCenter.installTheme.installed')
                        : t.t('commandCenter.installTheme.install')}
                  </span>
                </button>
              ))}
            </section>
          )}
        </div>
        {multiple && <Note>{t.t('settings.appearance.themeProfileNote', { profile: owner })}</Note>}
      </div>
      {confirm && (
        <ConfirmDialog
          open
          title={removeLabel}
          description={confirm.label}
          confirmLabel={removeLabel}
          busyLabel={removeLabel}
          failedLabel="The theme changed or could not be removed. Review it and try again."
          onOpenChange={open => {
            if (!open) remove(null)
          }}
          onConfirm={confirm.discard}
        />
      )}
    </Card>
  )
}
