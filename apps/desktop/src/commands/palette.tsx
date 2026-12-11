/**
 * The command palette: a dialog holding a search field and the ranked rows under it. The field
 * keeps the keyboard; the highlighted row is the listbox's active descendant (the shape main's
 * palette gives assistive tech: dialog > combobox + listbox > group > option). Arrows move the
 * highlight (wrapping), Enter or a click runs the row, Escape steps back from the settings page
 * or closes.
 */

import { IconChevronLeft, IconChevronRight, IconSearch } from '@tabler/icons-react'
import { Dialog } from 'radix-ui'
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react'

import type { Shell, Translator } from '../i18n/load'
import { showChord, type Chord } from '../settings/keymap'
import { Codicon } from '../ui/icon'
import { rank } from './rank'
import { runnable, type Glyph, type PaletteGroup, type PalettePage, type PaletteRow } from './table'
import './palette.css'

export const RowGlyph = ({ glyph, shell }: { readonly glyph: Glyph; readonly shell: Shell }) => {
  if (glyph.kind === 'codicon') return <Codicon className="palette-glyph" name={glyph.name} />
  const Drawn = glyph.icon
  // Classic draws Tabler glyphs as images, as main does; the portal's own set is hidden.
  return shell === 'classic' || glyph.kept === true ? (
    <Drawn className="palette-glyph" size={14} stroke={2} />
  ) : (
    <Drawn aria-hidden className="palette-glyph" size={14} stroke={2} />
  )
}

/** A key drawn as a square cap rather than a padded one. */
const COMPACT = /^[\p{L}\p{N}⌘⌥⇧⌃↵⇥⌫↑↓←→@/?]$/u

const Keys = ({ chord, platform }: { readonly chord: Chord; readonly platform: string }) => {
  const keys = showChord(chord, platform)
  return (
    <span aria-label={keys.join(' ')} className="palette-keys">
      {keys.map((key, index) => (
        // A chord may name one key twice only by mistake; the index keeps React's keys apart.
        // oxlint-disable-next-line no-array-index-key
        <kbd data-compact={COMPACT.test(key)} key={`${key}-${index}`}>
          {key}
        </kbd>
      ))}
    </span>
  )
}

export interface PaletteProps {
  readonly t: Translator
  readonly shell: Shell
  readonly platform: string
  readonly open: boolean
  readonly page: PalettePage
  /** The rows for a query (the caller adds typed-only rows). */
  readonly groups: (query: string) => readonly PaletteGroup[]
  readonly chordOf: (action: string) => Chord | undefined
  readonly onRun: (row: PaletteRow) => void
  readonly onClose: () => void
  readonly onBack: () => void
}

export const Palette = (props: PaletteProps) => (
  <Dialog.Root onOpenChange={open => !open && props.onClose()} open={props.open}>
    {props.open && <PaletteBody {...props} />}
  </Dialog.Root>
)

const PaletteBody = ({ t, shell, platform, page, groups, chordOf, onRun, onBack }: PaletteProps) => {
  const [query, setQuery] = useState('')
  const [active, setActive] = useState<string | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const ids = useId()
  const shown = useMemo(() => rank(groups(query), query), [groups, query])
  const rows = useMemo(() => shown.flatMap(group => group.items), [shown])
  const current = rows.find(row => row.id === active) ?? rows[0] ?? null
  const optionId = (row: PaletteRow) => `${ids}-o-${row.id}`
  // Landing on a page leaves the field typeable, even after the back button took a click.
  useEffect(() => input.current?.focus(), [page])
  useEffect(() => {
    if (current === null) return
    globalThis.document.getElementById(optionId(current))?.scrollIntoView?.({ block: 'nearest' })
    // optionId only reads `ids`, which never changes.
    // oxlint-disable-next-line exhaustive-deps
  }, [current])

  const move = (step: number | 'first' | 'last') => {
    if (rows.length === 0) return
    const at = current === null ? -1 : rows.indexOf(current)
    const next =
      step === 'first' ? 0 : step === 'last' ? rows.length - 1 : (at + step + rows.length) % rows.length
    setActive(rows[next]?.id ?? null)
  }

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.nativeEvent.isComposing) return
    const key = event.key
    if (key === 'ArrowDown' || key === 'ArrowUp' || key === 'Home' || key === 'End') {
      event.preventDefault()
      move(key === 'ArrowDown' ? 1 : key === 'ArrowUp' ? -1 : key === 'Home' ? 'first' : 'last')
    } else if (key === 'Enter') {
      event.preventDefault()
      if (current !== null) onRun(current)
    } else if (page !== 'root' && (key === 'Escape' || (key === 'Backspace' && query === ''))) {
      event.preventDefault()
      event.stopPropagation()
      setQuery('')
      onBack()
    }
  }

  return (
    <Dialog.Portal>
      <Dialog.Overlay className="palette-overlay" />
      <Dialog.Content
        aria-describedby={undefined}
        className="palette"
        data-shell={shell}
        onOpenAutoFocus={event => {
          event.preventDefault()
          input.current?.focus()
        }}
      >
        <Dialog.Title className="sr-only">{t.t('commandCenter.paletteTitle')}</Dialog.Title>
        <label className="sr-only" htmlFor={`${ids}-input`} id={`${ids}-label`} />
        {page === 'settings' && (
          <button
            className="palette-back"
            onClick={() => {
              setQuery('')
              onBack()
            }}
            type="button"
          >
            <RowGlyph glyph={{ kind: 'glyph', icon: IconChevronLeft }} shell={shell} />
            <span>{t.t('commandCenter.back')}</span>
            <span className="palette-back-slash">/</span>
            <span className="palette-back-page">{t.t('commandCenter.nav.settings.title')}</span>
          </button>
        )}
        <div className="palette-field">
          {shell === 'classic' ? (
            <IconSearch className="palette-search" size={16} />
          ) : (
            <IconSearch aria-hidden className="palette-search" size={16} />
          )}
          <input
            aria-activedescendant={current === null ? undefined : optionId(current)}
            aria-autocomplete="list"
            aria-controls={`${ids}-list`}
            aria-expanded
            aria-labelledby={`${ids}-label`}
            autoComplete="off"
            className="palette-input"
            id={`${ids}-input`}
            onChange={event => {
              setQuery(event.target.value)
              setActive(null)
            }}
            onKeyDown={onKeyDown}
            placeholder={
              page === 'settings'
                ? t.t('settings.search.placeholder')
                : t.t('commandCenter.searchPlaceholder')
            }
            ref={input}
            role="combobox"
            spellCheck={false}
            type="text"
            value={query}
          />
        </div>
        <div
          aria-activedescendant={current === null ? undefined : optionId(current)}
          aria-label="Suggestions"
          className="palette-list"
          id={`${ids}-list`}
          role="listbox"
          tabIndex={-1}
        >
          {shown.length === 0 && <div className="palette-empty">{t.t('commandCenter.noResults')}</div>}
          {shown.map(group => (
            <div className="palette-group" key={group.id} role="presentation">
              <div aria-hidden className="palette-heading" id={`${ids}-g-${group.id}`}>
                {group.heading}
              </div>
              <div aria-labelledby={`${ids}-g-${group.id}`} role="group">
                {group.items.map(row => {
                  const chord = row.action === undefined ? undefined : chordOf(row.action)
                  const selected = row === current
                  return (
                    // The field keeps the keyboard; an option is reached through aria-activedescendant.
                    // oxlint-disable-next-line click-events-have-key-events
                    <div
                      aria-disabled={runnable(row) ? undefined : true}
                      aria-selected={selected}
                      className="palette-row"
                      data-disabled={runnable(row) ? undefined : ''}
                      data-selected={selected}
                      id={optionId(row)}
                      key={row.id}
                      onClick={() => onRun(row)}
                      onPointerMove={() => active !== row.id && setActive(row.id)}
                      role="option"
                    >
                      <RowGlyph glyph={row.glyph} shell={shell} />
                      <span className="palette-label">{row.label}</span>
                      {row.detail !== undefined && (
                        <span className="palette-detail" data-tone={row.detailTone}>
                          {row.detail}
                        </span>
                      )}
                      {chord !== undefined && <Keys chord={chord} platform={platform} />}
                      {row.more === true &&
                        (shell === 'classic' ? (
                          <IconChevronRight className="palette-more" size={14} />
                        ) : (
                          <IconChevronRight aria-hidden className="palette-more" size={14} />
                        ))}
                    </div>
                  )
                })}
              </div>
            </div>
          ))}
        </div>
      </Dialog.Content>
    </Dialog.Portal>
  )
}
