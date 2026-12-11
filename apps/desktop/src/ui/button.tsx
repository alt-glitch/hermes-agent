/**
 * The button (`main`'s `components/ui/button.tsx`). Text buttons are sized by padding and line
 * height, never a fixed height; icon sizes are square with a 4px radius. `data-size` and
 * `data-variant` are what the portal restyle keys on.
 */

import { IconLoader2 } from '@tabler/icons-react'
import { cva } from 'class-variance-authority'
import { Slot } from 'radix-ui'
import type { ComponentProps } from 'react'

import { cn } from './cn'

export type ButtonVariant =
  | 'default'
  | 'destructive'
  | 'destructiveOutline'
  | 'outline'
  | 'secondary'
  | 'chip'
  | 'ghost'
  | 'grip'
  | 'floating'
  | 'link'
  | 'text'
  | 'textStrong'

export type ButtonSize =
  | 'default'
  | 'xs'
  | 'sm'
  | 'lg'
  | 'touch'
  | 'inline'
  | 'micro'
  | 'icon'
  | 'icon-xs'
  | 'icon-compact'
  | 'icon-sm'
  | 'icon-lg'
  | 'grip'
  | 'icon-titlebar'

/** A text action underlines its label on hover, not its glyph. */
const TEXT_ACTION_ICON = '[&_.codicon]:no-underline [&_svg]:no-underline'

export const buttonVariants = cva(
  "inline-flex shrink-0 cursor-pointer items-center justify-center gap-1.5 rounded-[2.5px] text-xs leading-4 font-medium whitespace-nowrap shadow-none transition-all duration-100 focus-visible:outline-hidden focus-visible:border-ring focus-visible:ring-[0.1875rem] focus-visible:ring-ring/50 disabled:pointer-events-none disabled:cursor-default disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-3.5",
  {
    variants: {
      variant: {
        default: 'bg-primary text-primary-foreground hover:bg-primary/90',
        destructive:
          'bg-destructive text-white hover:bg-destructive/90 focus-visible:ring-destructive/20 dark:bg-destructive/60 dark:focus-visible:ring-destructive/40',
        destructiveOutline:
          'bg-destructive/12 text-destructive shadow-[inset_0_0_0_1px_color-mix(in_srgb,var(--dt-destructive)_30%,transparent)] hover:bg-destructive/20 focus-visible:ring-destructive/20',
        // A quiet action: a transparent fill under a 1px inset ring (no border to shift layout).
        outline:
          'bg-transparent text-(--ui-text-primary) shadow-[inset_0_0_0_1px_color-mix(in_srgb,var(--ui-stroke-secondary)_50%,transparent)] hover:bg-(--chrome-action-hover) hover:text-(--ui-text-primary)',
        // The soft fill: the default non-primary button.
        secondary:
          'bg-(--ui-bg-quaternary) text-(--ui-text-primary) hover:bg-(--chrome-action-hover) hover:text-(--ui-text-primary)',
        // A clickable tag: the soft fill, a hairline inset ring on hover.
        chip: 'bg-(--ui-bg-quaternary) text-(--ui-text-primary) hover:bg-(--chrome-action-hover) hover:shadow-[inset_0_0_0_0.5px_var(--ui-stroke-secondary)]',
        ghost: 'text-(--ui-text-secondary) hover:bg-(--chrome-action-hover) hover:text-(--ui-text-primary)',
        grip: 'bg-transparent text-(--ui-text-tertiary) transition-colors hover:text-(--ui-text-secondary) focus-visible:text-(--ui-text-primary)',
        // A control floating free of any surface: the popover fill and shadow; hover lifts the glyph only.
        floating: 'bg-popover text-(--ui-text-secondary) shadow-md hover:text-(--ui-text-primary)',
        link: `text-primary underline-offset-4 decoration-current/20 hover:underline ${TEXT_ACTION_ICON}`,
        // A boxless inline action, muted until hovered ("Cancel", "Clear").
        text: `text-muted-foreground underline-offset-4 hover:text-foreground hover:underline ${TEXT_ACTION_ICON}`,
        // The row's actionable affordance ("Change", "Open logs"): bold and always underlined.
        textStrong: `font-semibold text-muted-foreground underline underline-offset-4 hover:text-foreground ${TEXT_ACTION_ICON}`,
      } satisfies Record<ButtonVariant, string>,
      size: {
        default: 'px-3 py-1.5 has-[>svg]:px-2.5',
        xs: "gap-1 px-2 py-0.5 text-[0.6875rem] leading-4 has-[>svg]:px-1.5 [&_svg:not([class*='size-'])]:size-3",
        sm: 'px-2.5 py-1 has-[>svg]:px-2',
        lg: 'px-5 py-2 text-sm leading-5 has-[>svg]:px-4',
        touch: 'min-h-11 min-w-11 px-3 py-2 text-sm',
        // Flush inline text, for a text or link action inside a heading or a sentence.
        inline: 'h-auto gap-1 p-0 has-[>svg]:px-0',
        // 12px text actions beside a label (status headers, table footers).
        micro:
          "h-auto gap-0.5 px-1 py-0 text-xs leading-4 font-normal has-[>svg]:px-0.5 [&_svg:not([class*='size-'])]:size-3",
        icon: 'size-9 rounded-[4px]',
        'icon-xs': "size-6 rounded-[4px] [&_svg:not([class*='size-'])]:size-3",
        'icon-compact': 'size-7 rounded-[4px]',
        'icon-sm': 'size-8 rounded-[4px]',
        'icon-lg': 'size-10 rounded-[4px]',
        grip: 'h-4 w-12 rounded-full p-0',
        'icon-titlebar':
          'titlebar-icon-button h-(--titlebar-control-height) w-(--titlebar-control-size) rounded-[4px] [&_svg:not([class*="size-"])]:size-(--titlebar-icon-size)',
      } satisfies Record<ButtonSize, string>,
    },
    // A boxless link keeps its underline flush with the label whatever the size's padding.
    compoundVariants: [{ variant: 'textStrong', class: 'px-0 has-[>svg]:px-0' }],
  },
)

type ButtonProps = ComponentProps<'button'> & {
  readonly variant?: ButtonVariant
  readonly size?: ButtonSize
  /** Render the child element (a link) with the button's look instead of a `<button>`. */
  readonly asChild?: boolean
  /**
   * Working: the label stays in flow but invisible and a spinner sits over it, so the button keeps
   * its width and height (a label swapped for a glyph would reflow the row).
   */
  readonly loading?: boolean
}

export const Button = ({
  className,
  variant = 'default',
  size = 'default',
  asChild = false,
  loading = false,
  children,
  disabled,
  ...props
}: ButtonProps) => {
  const Comp = asChild ? Slot.Root : 'button'
  return (
    <Comp
      aria-busy={loading || undefined}
      className={cn(buttonVariants({ variant, size }), loading && 'relative', className)}
      data-size={size}
      data-slot="button"
      data-variant={variant}
      disabled={disabled === true || loading}
      {...props}
    >
      {loading ? (
        <>
          {/* The spinner sits in a wrapper, never a direct-child svg: the sizes' `has-[>svg]`
              would switch to icon padding and shave the width. */}
          <span aria-hidden className="invisible inline-flex items-center gap-[inherit]">
            {children}
          </span>
          <span aria-hidden className="absolute inset-0 grid place-items-center">
            <IconLoader2 className="animate-spin" />
          </span>
        </>
      ) : (
        children
      )}
    </Comp>
  )
}
