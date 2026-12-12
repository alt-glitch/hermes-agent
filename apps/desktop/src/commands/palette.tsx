/**
 * The command palette: a top-centre HUD holding a search field and the ranked rows under it, on
 * the kit's cmdk list (`ui/command.tsx`) as `main`'s palette is. The field keeps the keyboard; cmdk
 * moves the highlight (arrows wrap, Home/End), Enter or a click runs the row, Escape or Backspace
 * in an empty field steps back from the settings page, Escape on the root page closes. Ranking is
 * ours (`rank.ts`), so cmdk's own filter is off.
 */

import { IconChevronLeft, IconChevronRight } from '@tabler/icons-react'
import { Dialog } from 'radix-ui'
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'

import { places, formerPlace } from '../app/places'
import type { Translator } from '../i18n/load'
import { showChord, type Chord } from '../settings/keymap'
import { cn } from '../ui/cn'
import { Command, CommandGroup, CommandInput, CommandItem, CommandList } from '../ui/command'
import {
  HUD_HEADING,
  HUD_ITEM,
  HUD_NOTE,
  HUD_NOTE_VARIANT,
  HUD_POSITION,
  HUD_SURFACE,
  HUD_TEXT,
} from '../ui/floating-hud'
import { Codicon } from '../ui/icon'
import { KbdGroup } from '../ui/kbd'
import { rank } from './rank'
import { runnable, type Glyph, type PaletteGroup, type PalettePage, type PaletteRow } from './table'

const GLYPH = 'size-3.5 shrink-0 text-muted-foreground'

export const RowGlyph = ({
  glyph,
  className = GLYPH,
}: {
  readonly glyph: Glyph
  readonly className?: string
}) => {
  if (glyph.kind === 'codicon')
    return <Codicon className={cn(className, 'text-[0.875rem]')} name={glyph.name} />
  const Drawn = glyph.icon
  return glyph.compact === true ? (
    <Drawn className={className} size={14} stroke={2} />
  ) : (
    <Drawn aria-hidden className={cn(className, 'size-4')} size={14} stroke={2} />
  )
}

export interface PaletteProps {
  readonly t: Translator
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

const PaletteBody = ({ t, platform, page, groups, chordOf, onRun, onBack }: PaletteProps) => {
  const [query, setQuery] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const shown = useMemo(() => {
    const results = rank(groups(query), query)
    const match = page === 'root' ? formerPlace(t, query) : null
    if (match) {
      const place = places(t)[match.key]
      results.unshift({
        id: 'renamed',
        heading: '',
        items: [
          {
            id: 'renamed.' + match.key,
            label: place.name,
            detail: t.t('features.discovery.formerlyLine', { classic: match.previous }),
            detailTone: 'muted',
            glyph: { kind: 'codicon', name: place.glyph },
            keywords: match.words,
            run: ({ services }) => place.open(services),
          },
        ],
      })
    }
    return results
  }, [groups, query, page, t])
  // Landing on a page leaves the field typeable, even after the back button took a click.
  useEffect(() => input.current?.focus(), [page])

  const back = () => {
    setQuery('')
    onBack()
  }

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (page === 'root' || event.nativeEvent.isComposing) return
    if (event.key === 'Escape' || (event.key === 'Backspace' && query === '')) {
      event.preventDefault()
      event.stopPropagation()
      back()
    }
  }

  return (
    <Dialog.Portal>
      {/* Transparent: keeps click-away and the focus trap, no dim or blur. */}
      <Dialog.Overlay className="fixed inset-0 z-(--z-over-modal)" />
      <Dialog.Content
        aria-describedby={undefined}
        className={cn(
          HUD_POSITION,
          HUD_SURFACE,
          'z-(--z-over-modal-content) w-[min(34rem,calc(100vw-2rem))] overflow-hidden duration-150 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-95 data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:slide-in-from-top-2 data-[state=open]:zoom-in-95',
        )}
        onOpenAutoFocus={event => {
          event.preventDefault()
          input.current?.focus()
        }}
      >
        <Dialog.Title className="sr-only">{t.t('commandCenter.paletteTitle')}</Dialog.Title>
        <Command className="bg-transparent" loop shouldFilter={false}>
          {page === 'settings' && (
            <button
              className="flex w-full items-center gap-1.5 border-b border-border px-3 py-1.5 text-left text-xs text-muted-foreground transition-colors hover:text-foreground"
              onClick={back}
              type="button"
            >
              <RowGlyph className="size-3.5" glyph={{ kind: 'glyph', icon: IconChevronLeft }} />
              <span>{t.t('commandCenter.back')}</span>
              <span className="text-muted-foreground/50">/</span>
              <span className="font-medium text-foreground">{t.t('commandCenter.nav.settings.title')}</span>
            </button>
          )}
          <CommandInput
            className={HUD_TEXT}
            onKeyDown={onKeyDown}
            onValueChange={setQuery}
            placeholder={
              page === 'settings'
                ? t.t('settings.search.placeholder')
                : t.t('commandCenter.searchPlaceholder')
            }
            ref={input}
            value={query}
          />
          <CommandList className="dt-portal-scrollbar max-h-[min(20rem,56vh)]">
            {/* Ranking happens in rank(), so cmdk's own empty state (its filter count) never fires. */}
            {shown.length === 0 && (
              <div className="py-6 text-center text-sm text-muted-foreground">
                {t.t('commandCenter.noResults')}
              </div>
            )}
            {shown.map(group => (
              <CommandGroup className={HUD_HEADING} heading={group.heading} key={group.id}>
                {group.items.map(row => (
                  <Row
                    chord={row.action === undefined ? undefined : chordOf(row.action)}
                    key={row.id}
                    onRun={onRun}
                    platform={platform}
                    row={row}
                  />
                ))}
              </CommandGroup>
            ))}
          </CommandList>
        </Command>
      </Dialog.Content>
    </Dialog.Portal>
  )
}

const Row = ({
  row,
  chord,
  platform,
  onRun,
}: {
  readonly row: PaletteRow
  readonly chord: Chord | undefined
  readonly platform: string
  readonly onRun: (row: PaletteRow) => void
}) => (
  // A row no command backs yet is listed as main lists it, not runnable.
  <CommandItem
    className={cn(HUD_ITEM, HUD_TEXT)}
    disabled={!runnable(row)}
    onSelect={() => onRun(row)}
    value={row.id}
  >
    <RowGlyph glyph={row.glyph} />
    <span className="truncate">{row.label}</span>
    {row.detail !== undefined && (
      <span
        title={row.detail}
        className={cn(HUD_NOTE, HUD_NOTE_VARIANT[row.detailTone ?? 'state'], 'max-w-[45%] truncate')}
      >
        {row.detail}
      </span>
    )}
    {chord !== undefined && (
      <KbdGroup className="ml-auto opacity-55" keys={showChord(chord, platform)} size="sm" />
    )}
    {row.more === true && (
      <RowGlyph
        className={cn('size-3.5 shrink-0 text-muted-foreground/70', chord === undefined && 'ml-auto')}
        glyph={{ kind: 'glyph', icon: IconChevronRight }}
      />
    )}
  </CommandItem>
)
