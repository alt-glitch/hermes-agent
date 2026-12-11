/** Keycaps (`main`'s `components/ui/kbd.tsx`): one key, or a chord's keys in a row. */

import { cva } from 'class-variance-authority'
import type { ComponentProps } from 'react'

import { cn } from './cn'

export type KbdVariant = 'default' | 'ghost' | 'capturing' | 'inverted'
export type KbdSize = 'sm' | 'md'

/** A key drawn as a square cap rather than a padded one: one letter, digit or symbol. */
const COMPACT_KEY = /^[\p{L}\p{N}⌘⌥⇧⌃↵⇥⌫↑↓←→@/?]$/u

const kbdSurface = [
  'border-[color-mix(in_srgb,var(--ui-stroke-secondary)_75%,transparent)]',
  'bg-[color-mix(in_srgb,var(--ui-bg-elevated)_94%,var(--dt-foreground)_6%)]',
  'text-[color-mix(in_srgb,var(--dt-foreground)_58%,transparent)]',
  'shadow-[0_1px_0_0_color-mix(in_srgb,var(--ui-stroke-tertiary)_85%,transparent),0_1px_2px_0_color-mix(in_srgb,var(--dt-foreground)_7%,transparent)]',
]

export const kbdVariants = cva(
  'inline-flex shrink-0 items-center justify-center border [font-family:var(--dt-font-kbd)] font-normal leading-none select-none',
  {
    variants: {
      variant: {
        default: kbdSurface,
        ghost: [
          ...kbdSurface,
          'text-[color-mix(in_srgb,var(--dt-foreground)_38%,transparent)]',
          'bg-[color-mix(in_srgb,var(--ui-bg-elevated)_72%,var(--dt-foreground)_3%)]',
          'border-[color-mix(in_srgb,var(--ui-stroke-tertiary)_80%,transparent)]',
        ],
        capturing: [
          'border-[color-mix(in_srgb,var(--theme-primary)_50%,var(--ui-stroke-secondary))]',
          'bg-[color-mix(in_srgb,var(--theme-primary)_10%,var(--ui-bg-elevated))]',
          'text-[color-mix(in_srgb,var(--theme-primary)_88%,transparent)]',
          'shadow-none',
        ],
        inverted: [
          'border-[color-mix(in_srgb,currentColor_22%,transparent)]',
          'bg-[color-mix(in_srgb,currentColor_12%,transparent)]',
          'text-[color-mix(in_srgb,currentColor_88%,transparent)]',
          'shadow-[0_1px_0_0_color-mix(in_srgb,currentColor_18%,transparent)]',
        ],
      } satisfies Record<KbdVariant, string[]>,
      size: {
        sm: 'rounded-[0.2rem] text-[0.625rem]',
        md: 'rounded-[0.25rem] text-[0.6875rem]',
      } satisfies Record<KbdSize, string>,
    },
  },
)

/** The cap's box: square for a compact key, padded with a minimum width otherwise. */
export const kbdShapeClass = (label: string, size: KbdSize): string => {
  const compact = COMPACT_KEY.test(label)
  if (size === 'sm') return compact ? 'size-[1.125rem] px-0' : 'h-[1.125rem] min-w-[1.125rem] px-1'
  return compact ? 'size-[1.375rem] px-0' : 'h-[1.375rem] min-w-[1.375rem] px-1.5'
}

interface Look {
  readonly variant?: KbdVariant | undefined
  readonly size?: KbdSize | undefined
}

type KbdProps = Omit<ComponentProps<'kbd'>, 'children'> & Look & { readonly children: string }

export const Kbd = ({ children, className, size = 'md', variant = 'default', ...props }: KbdProps) => (
  <kbd
    className={cn(kbdVariants({ size, variant }), kbdShapeClass(children, size), className)}
    data-slot="kbd"
    data-variant={variant}
    {...props}
  >
    {children}
  </kbd>
)

type KbdGroupProps = Omit<ComponentProps<'span'>, 'children'> & Look & { readonly keys: readonly string[] }

/** A chord's keys; assistive tech reads them as one label. */
export const KbdGroup = ({ className, keys, size, variant, ...props }: KbdGroupProps) => (
  <span
    aria-label={keys.join(' ')}
    className={cn('inline-flex shrink-0 items-center gap-1', className)}
    data-slot="kbd-group"
    {...props}
  >
    {keys.map((key, index) => (
      // A chord names one key twice only by mistake; the index keeps React's keys apart.
      // oxlint-disable-next-line no-array-index-key
      <Kbd key={`${key}-${index}`} size={size} variant={variant}>
        {key}
      </Kbd>
    ))}
  </span>
)
