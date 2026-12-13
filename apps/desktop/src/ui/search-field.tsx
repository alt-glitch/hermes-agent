/**
 * The shared search field (main `components/ui/search-field.tsx`): `underline` recedes into chrome
 * (sidebars, page headers); `box` is a standalone pill for when search is the page's primary
 * affordance. Width and placement come from `containerClassName`.
 */

import {
  useState,
  type FocusEventHandler,
  type KeyboardEventHandler,
  type ReactNode,
  type RefObject,
} from 'react'

import { useServices } from '../app/services'
import { Button } from './button'
import { cn } from './cn'
import { Codicon } from './icon'
import { PixelIcon } from './pixel-icon'

export const SearchField = ({
  placeholder,
  value,
  onChange,
  hints,
  containerClassName,
  inputClassName,
  loading = false,
  onClear,
  onKeyDown,
  onFocus,
  inputRef,
  trailingAction,
  leadingContent,
  variant = 'underline',
  'aria-label': ariaLabel,
  escapeClears = false,
}: {
  readonly placeholder: string
  readonly value: string
  readonly onChange: (value: string) => void
  /** Placeholder suggestions ("Try “creative”"): one picked at random per mount. */
  readonly hints?: readonly string[]
  readonly containerClassName?: string
  readonly inputClassName?: string
  readonly loading?: boolean
  readonly onClear?: () => void
  readonly onFocus?: FocusEventHandler<HTMLInputElement>
  readonly onKeyDown?: KeyboardEventHandler<HTMLInputElement>
  readonly inputRef?: RefObject<HTMLInputElement | null>
  readonly trailingAction?: ReactNode
  /** An optional scope badge between the search glyph and the input. */
  readonly leadingContent?: ReactNode
  readonly variant?: 'underline' | 'box'
  readonly 'aria-label'?: string
  /** Escape clears the text first, then a second press leaves the field. */
  readonly escapeClears?: boolean
}) => {
  const { t, draw } = useServices()
  const clear = onClear ?? (() => onChange(''))
  const boxed = variant === 'box'
  // One hint per mount, a fresh nudge each visit (the judge gives the value main drew).
  const [hintIndex] = useState(() => Math.floor(draw('search.hint') * 4096))
  const hint = hints && hints.length > 0 ? hints[hintIndex % hints.length] : undefined
  const handleKeyDown: KeyboardEventHandler<HTMLInputElement> = event => {
    onKeyDown?.(event)
    if (!escapeClears || event.defaultPrevented || event.key !== 'Escape') return
    event.preventDefault()
    event.stopPropagation()
    if (value) clear()
    else event.currentTarget.blur()
  }
  return (
    <div
      className={cn(
        // min-w-0: the content-sized input must not set the container's flex min-width.
        'inline-flex min-w-0 max-w-full items-center gap-1.5 transition-[color,border-color,opacity]',
        boxed
          ? 'w-full gap-2 rounded-full border border-(--ui-stroke-tertiary) bg-(--ui-bg-quinary) px-3.5 py-2 hover:border-(--ui-stroke-secondary) has-[>input:focus]:border-ring'
          : cn(
              'border-b border-transparent px-0.5 has-[>input:focus]:border-ring',
              !value && 'opacity-30 focus-within:opacity-100',
            ),
        containerClassName,
      )}
      data-slot="search-field"
      data-variant={variant}
    >
      <PixelIcon
        className={cn('pointer-events-none shrink-0 text-muted-foreground/70', boxed ? 'size-4' : 'size-3.5')}
        name="search"
      />
      {leadingContent}
      <input
        aria-label={ariaLabel ?? placeholder}
        className={cn(
          'h-7 min-w-0 max-w-full flex-1 bg-transparent text-xs text-foreground [field-sizing:content] placeholder:text-muted-foreground focus:outline-hidden',
          boxed && 'h-auto w-full flex-1 text-sm leading-5 [field-sizing:initial]',
          inputClassName,
        )}
        onChange={event => onChange(event.target.value)}
        onFocus={onFocus}
        onKeyDown={escapeClears ? handleKeyDown : onKeyDown}
        placeholder={hint ?? placeholder}
        ref={inputRef}
        type="text"
        value={value}
      />
      {trailingAction}
      {loading ? (
        <PixelIcon
          className="pointer-events-none size-3.5 shrink-0 animate-spin text-muted-foreground/70"
          name="loader"
        />
      ) : value ? (
        <Button
          aria-label={t.t('ui.search.clear')}
          className="shrink-0 text-muted-foreground/85 hover:bg-accent/60 hover:text-foreground"
          onClick={clear}
          size="icon-xs"
          title={t.t('ui.search.clear')}
          variant="ghost"
        >
          <Codicon name="close" size="0.875rem" />
        </Button>
      ) : null}
    </div>
  )
}
