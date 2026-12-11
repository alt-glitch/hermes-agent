/**
 * Keyboard Shortcuts: every bindable action with its chords. Rebind records the next chord
 * pressed (Escape cancels); Clear unbinds; Reset all drops the user's bindings. Bindings are a
 * machine preference (`hermes.desktop.keybinds`), stored as the user's changes over the defaults.
 */

import { IconSearch } from '@tabler/icons-react'
import { Fragment, useState, type KeyboardEvent } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import type { MessageKey } from '../../i18n/types'
import { Codicon } from '../../ui/icon'
import { Button, Card, Disclosure, Section } from '../blocks'
import { say } from '../catalog'
import {
  bindingsFrom,
  KEY_ACTIONS,
  KEY_GROUPS,
  KEYBINDS_PREF,
  showChord,
  type Chord,
  type KeyAction,
} from '../keymap'
import type { PageViewProps } from './views'

const useBindings = () => {
  const { prefs, writePrefs } = useServices()
  const raw = useStore(prefs, values => values[KEYBINDS_PREF])
  const user = bindingsFrom(raw)
  const chordsOf = (action: KeyAction): readonly Chord[] => user[action.id] ?? action.chords
  const set = (id: string, chords: readonly Chord[] | null) => {
    const next: Record<string, readonly Chord[]> = { ...user }
    if (chords === null) delete next[id]
    else next[id] = chords
    void writePrefs({ [KEYBINDS_PREF]: Object.keys(next).length === 0 ? null : JSON.stringify(next) })
  }
  return { chordsOf, set, reset: () => void writePrefs({ [KEYBINDS_PREF]: null }) }
}

const label = (t: ReturnType<typeof useServices>['t'], action: KeyAction): string =>
  action.label === undefined ? t.t(`keybinds.actions.${action.id}` as MessageKey) : say(t, action.label)

/** A key event as a chord, or null for a lone modifier. */
const chordOf = (event: KeyboardEvent): Chord | null => {
  if (['Control', 'Shift', 'Alt', 'Meta'].includes(event.key)) return null
  const keys: string[] = []
  if (event.ctrlKey || event.metaKey) keys.push('Mod')
  if (event.altKey) keys.push('Alt')
  if (event.shiftKey) keys.push('Shift')
  keys.push(event.key.length === 1 ? event.key.toUpperCase() : event.key)
  return keys
}

const Chords = ({ chords }: { readonly chords: readonly Chord[] }) => {
  const { bridge } = useServices()
  return (
    <>
      {chords.map((chord, index) => {
        const keys = showChord(chord, bridge.boot.platform)
        return (
          <Fragment key={keys.join('+')}>
            {index > 0 && (
              <span aria-hidden className="s-chord-or">
                /
              </span>
            )}
            <span aria-label={keys.join(' ')} className="s-chord">
              {keys.map(key => (
                <kbd key={key}>{key}</kbd>
              ))}
            </span>
          </Fragment>
        )
      })}
    </>
  )
}

const BindingRow = ({
  action,
  chords,
  onSet,
}: {
  readonly action: KeyAction
  readonly chords: readonly Chord[]
  readonly onSet: (chords: readonly Chord[] | null) => void
}) => {
  const { t } = useServices()
  const [recording, setRecording] = useState(false)
  const record = (event: KeyboardEvent<HTMLButtonElement>) => {
    if (!recording) return
    event.preventDefault()
    if (event.key === 'Escape') return setRecording(false)
    const chord = chordOf(event)
    if (chord === null) return
    setRecording(false)
    onSet([chord])
  }
  return (
    <div className="s-bind-row">
      <span className="s-bind-label">{label(t, action)}</span>
      <button
        aria-label={t.t('keybinds.rebind')}
        className="s-bind-keys"
        data-recording={recording}
        onBlur={() => setRecording(false)}
        onClick={() => setRecording(true)}
        onKeyDown={record}
        type="button"
      >
        {recording ? (
          t.t('keybinds.pressKey')
        ) : chords.length === 0 ? (
          t.t('keybinds.set')
        ) : (
          <Chords chords={chords} />
        )}
      </button>
      {chords.length > 0 && (
        <button aria-label={t.t('keybinds.clear')} className="s-icon" onClick={() => onSet([])} type="button">
          <Codicon name="close" />
        </button>
      )}
    </div>
  )
}

const FixedRows = ({ actions }: { readonly actions: readonly KeyAction[] }) => {
  const { t } = useServices()
  return (
    <div className="s-bind-fixed">
      {actions.map(action => (
        <div className="s-bind-row" key={action.id}>
          <span className="s-bind-label">{label(t, action)}</span>
          <span className="s-bind-keys">
            <Chords chords={action.chords} />
          </span>
        </div>
      ))}
    </div>
  )
}

const ClassicKeybinds = () => {
  const { t } = useServices()
  const { chordsOf, set, reset } = useBindings()
  const [query, setQuery] = useState('')
  const [closed, setClosed] = useState<ReadonlySet<string>>(new Set())
  const match = (action: KeyAction) =>
    action.hidden !== true && (query === '' || label(t, action).toLowerCase().includes(query.toLowerCase()))
  return (
    <div className="s-keybinds">
      <div className="s-keybinds-head">
        <p className="s-note">{t.t('keybinds.subtitle', { open: 'Ctrl+/' })}</p>
        <button className="s-text-button" onClick={reset} type="button">
          <Codicon name="discard" />
          {t.t('keybinds.resetAll')}
        </button>
      </div>
      <label className="s-search-box">
        <IconSearch size={16} />
        <input
          aria-label={t.t('keybinds.search')}
          onChange={event => setQuery(event.target.value)}
          placeholder={t.t('keybinds.search')}
          type="text"
          value={query}
        />
      </label>
      <div className="s-keybinds-list">
        {KEY_GROUPS.map(group => {
          const actions = KEY_ACTIONS.filter(action => action.group === group && match(action))
          const open = !closed.has(group)
          return (
            <section className="s-bind-group" key={group}>
              <button
                aria-label={t.t(`keybinds.categories.${group}`)}
                className="s-bind-group-head"
                onClick={() =>
                  setClosed(current => {
                    const next = new Set(current)
                    if (open) next.add(group)
                    else next.delete(group)
                    return next
                  })
                }
                type="button"
              >
                <span>{t.t(`keybinds.categories.${group}`)}</span>
                <Codicon name="chevron-down" />
              </button>
              {open && (
                <>
                  {actions
                    .filter(action => action.fixed !== true)
                    .map(action => (
                      <BindingRow
                        action={action}
                        chords={chordsOf(action)}
                        key={action.id}
                        onSet={chords => set(action.id, chords)}
                      />
                    ))}
                  <FixedRows actions={actions.filter(action => action.fixed === true)} />
                </>
              )}
            </section>
          )
        })}
      </div>
    </div>
  )
}

const PortalKeybinds = () => {
  const { t } = useServices()
  const { chordsOf, set, reset } = useBindings()
  const palette = KEY_ACTIONS.find(action => action.id === 'nav.commandPalette')
  const bindable = KEY_ACTIONS.filter(action => action.fixed !== true)
  const saved = <span className="s-muted">{t.t('features.settingsPages.savedHere.device')}</span>
  return (
    <div className="s-stack">
      <label className="s-search-box">
        <IconSearch aria-hidden size={16} />
        <input aria-label={t.t('keybinds.search')} placeholder={t.t('keybinds.search')} type="text" />
      </label>
      <Section aside={saved} title={t.t('features.settingsPages.keybinds.bindings')}>
        <Card>
          {palette !== undefined && (
            <BindingRow
              action={palette}
              chords={chordsOf(palette)}
              onSet={chords => set(palette.id, chords)}
            />
          )}
        </Card>
        <Disclosure
          count={bindable.length}
          description={t.t('features.settingsPages.keybinds.allDesc')}
          title={t.t('features.settingsPages.keybinds.all')}
        >
          {bindable.map(action => (
            <BindingRow
              action={action}
              chords={chordsOf(action)}
              key={action.id}
              onSet={chords => set(action.id, chords)}
            />
          ))}
        </Disclosure>
      </Section>
      <div>
        <Button onClick={reset}>{t.t('features.settingsPages.keybinds.reset')}</Button>
      </div>
    </div>
  )
}

export const KeybindsPage = ({ shell, page }: PageViewProps) => {
  if (shell === 'portal') return <PortalKeybinds />
  return page === null || page === 'shortcuts' ? <ClassicKeybinds /> : null
}
