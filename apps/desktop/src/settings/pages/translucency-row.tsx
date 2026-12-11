/**
 * Settings > Appearance "Window Translucency", shown only where the machine has it
 * (`boot.translucency.supported`: macOS, Windows). Every edit is made against the appearance on
 * screen and stored in the book (`appearance/translucency.ts`); the window follows the stored
 * book, so what this row shows is what the window does.
 */

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import {
  BOOK_KEY,
  edit,
  MATERIALS,
  resolve,
  SCOPES,
  setMode,
  storedBook,
  supportOf,
  type Book,
  type Values,
} from '../../appearance/translucency'
import { SettingRow } from '../row'

const Lever = ({
  label,
  value,
  onChange,
}: {
  readonly label: string
  readonly value: number
  readonly onChange: (next: number) => void
}) => (
  <div className="s-slider">
    <input
      aria-label={label}
      max={100}
      min={0}
      onChange={event => onChange(Number(event.target.value))}
      step={1}
      type="range"
      value={value}
    />
    <span className="s-slider-value">{`${value}%`}</span>
  </div>
)

export const TranslucencyRows = () => {
  const { t, bridge, prefs, look, writePrefs } = useServices()
  const support = supportOf(bridge)
  const appearance = useStore(look, value => value.theme)
  const raw = useStore(prefs, values => values[BOOK_KEY])
  if (!support.supported) return null
  const book = storedBook(raw === undefined ? {} : { [BOOK_KEY]: raw }, support.glass)
  const state = resolve(book, appearance, support)
  const save = (next: Book) => void writePrefs({ [BOOK_KEY]: JSON.stringify(next) })
  const change = (patch: Partial<Values>) => save(edit(book, appearance, patch))
  const glass = state.mode === 'glass'
  const title = t.t('settings.appearance.translucencyTitle')
  return (
    <>
      <SettingRow
        control={
          <div className="s-segments">
            {support.glass &&
              (['clear', 'glass'] as const).map(mode => (
                <button
                  aria-pressed={state.mode === mode}
                  className="s-segment"
                  key={mode}
                  onClick={() => save(setMode(book, mode, support))}
                  type="button"
                >
                  {t.t(
                    mode === 'glass'
                      ? 'settings.appearance.translucencyModeGlass'
                      : 'settings.appearance.translucencyModeClear',
                  )}
                </button>
              ))}
          </div>
        }
        description={t.t(
          glass ? 'settings.appearance.translucencyGlassDesc' : 'settings.appearance.translucencyDesc',
        )}
        label={title}
      />
      <SettingRow
        control={
          <Lever
            label={glass ? t.t('settings.appearance.translucencyTintTitle') : title}
            onChange={intensity => change({ intensity })}
            value={state.intensity}
          />
        }
        label={glass ? t.t('settings.appearance.translucencyTintTitle') : title}
      />
      {glass && (
        <>
          <SettingRow
            control={
              <Lever
                label={t.t('settings.appearance.translucencyFadeTitle')}
                onChange={fade => change({ fade })}
                value={state.fade}
              />
            }
            label={t.t('settings.appearance.translucencyFadeTitle')}
          />
          <SettingRow
            control={
              <div className="s-segments">
                {MATERIALS.map(material => (
                  <button
                    aria-pressed={state.material === material}
                    className="s-segment"
                    key={material}
                    onClick={() => change({ material })}
                    type="button"
                  >
                    {t.t(`settings.appearance.translucencyFrost.${material}`)}
                  </button>
                ))}
              </div>
            }
            label={t.t('settings.appearance.translucencyFrostTitle')}
          />
          <SettingRow
            control={
              <div className="s-segments">
                {SCOPES.map(scope => (
                  <button
                    aria-pressed={state.scope === scope}
                    className="s-segment"
                    key={scope}
                    onClick={() => change({ scope })}
                    type="button"
                  >
                    {t.t(`settings.appearance.translucencyScope.${scope}`)}
                  </button>
                ))}
              </div>
            }
            label={t.t('settings.appearance.translucencyScopeTitle')}
          />
        </>
      )}
    </>
  )
}
