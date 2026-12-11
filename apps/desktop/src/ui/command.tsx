/**
 * A searchable list on cmdk (`main`'s `components/ui/command.tsx`). `default` is the palette look
 * (the command palette, the session and model pickers); `menu` is a picker list inside a menu
 * popover, whose parts read as dropdown and select rows so a combobox looks like every other menu.
 */

import { IconSearch } from '@tabler/icons-react'
import { Command as CommandPrimitive } from 'cmdk'
import { createContext, useContext, type ComponentProps, type ReactNode } from 'react'

import { cn } from './cn'
import { usePointerQuiet } from './keyboard-first'
import { menuItemClass } from './menu'
import { PixelIcon, useIconShell } from './pixel-icon'

export type CommandVariant = 'default' | 'menu'

const Variant = createContext<CommandVariant>('default')

export const Command = ({
  className,
  variant = 'default',
  ...props
}: ComponentProps<typeof CommandPrimitive> & { readonly variant?: CommandVariant }) => (
  <Variant value={variant}>
    <CommandPrimitive
      className={cn(
        'flex h-full w-full flex-col overflow-hidden text-popover-foreground',
        variant === 'menu' ? 'bg-transparent' : 'rounded-md bg-popover',
        className,
      )}
      data-slot="command"
      {...props}
    />
  </Variant>
)

/** The search glyph: the classic shell's Tabler drawing, the portal's pixel twin (decorative there). */
const SearchGlyph = () =>
  useIconShell() === 'portal' ? (
    <PixelIcon className="size-4 shrink-0 text-muted-foreground" height={24} name="search" width={24} />
  ) : (
    <IconSearch className="size-4 shrink-0 text-muted-foreground" />
  )

export const CommandInput = ({
  className,
  right,
  ...props
}: ComponentProps<typeof CommandPrimitive.Input> & {
  /** A trailing slot on the search row. */
  readonly right?: ReactNode
}) => {
  if (useContext(Variant) === 'menu') {
    // The dropdown search row and its hairline: no glyph, no box.
    return (
      <div
        className="mb-1 flex items-center gap-2 border-b border-(--ui-stroke-tertiary) px-2 py-1.5 has-[>input:focus]:border-ring"
        data-slot="command-input-wrapper"
      >
        <CommandPrimitive.Input
          className={cn(
            'h-4 w-full bg-transparent text-xs leading-none text-foreground focus:outline-hidden forced-colors:focus:-outline-offset-2 placeholder:text-(--ui-text-tertiary) disabled:cursor-not-allowed disabled:opacity-50',
            className,
          )}
          data-slot="command-input"
          spellCheck={false}
          {...props}
        />
        {right}
      </div>
    )
  }
  return (
    <div
      className="flex h-11 items-center gap-2 border-b border-border px-3 has-[>input:focus]:border-ring"
      data-slot="command-input-wrapper"
    >
      <SearchGlyph />
      <CommandPrimitive.Input
        className={cn(
          'flex h-10 w-full rounded-md bg-transparent py-3 text-sm focus:outline-hidden forced-colors:focus:-outline-offset-2 placeholder:text-muted-foreground disabled:cursor-not-allowed disabled:opacity-50',
          className,
        )}
        data-slot="command-input"
        {...props}
      />
      {right}
    </div>
  )
}

/** The rows. cmdk selects on pointer movement, so the list stays inert until the pointer moves. */
export const CommandList = ({ className, ...props }: ComponentProps<typeof CommandPrimitive.List>) => {
  const variant = useContext(Variant)
  const pointerQuiet = usePointerQuiet()
  return (
    <CommandPrimitive.List
      className={cn(
        'overflow-y-auto overflow-x-hidden',
        variant === 'menu' ? 'dt-portal-scrollbar max-h-72' : 'max-h-100',
        pointerQuiet && 'pointer-events-none',
        className,
      )}
      data-slot="command-list"
      {...props}
    />
  )
}

/** cmdk's own empty state: it shows only when cmdk filters (`shouldFilter` left on). */
export const CommandEmpty = ({ className, ...props }: ComponentProps<typeof CommandPrimitive.Empty>) => (
  <CommandPrimitive.Empty
    className={cn(
      useContext(Variant) === 'menu'
        ? 'px-2 py-3 text-center text-xs text-(--ui-text-tertiary)'
        : 'py-6 text-center text-sm text-muted-foreground',
      className,
    )}
    data-slot="command-empty"
    {...props}
  />
)

export const CommandGroup = ({ className, ...props }: ComponentProps<typeof CommandPrimitive.Group>) => (
  <CommandPrimitive.Group
    className={cn(
      'overflow-hidden text-foreground **:[[cmdk-group-heading]]:sticky **:[[cmdk-group-heading]]:top-0 **:[[cmdk-group-heading]]:z-10',
      useContext(Variant) === 'menu'
        ? 'p-0 **:[[cmdk-group-heading]]:bg-(--ui-bg-elevated) **:[[cmdk-group-heading]]:px-2 **:[[cmdk-group-heading]]:py-1 **:[[cmdk-group-heading]]:text-xs **:[[cmdk-group-heading]]:font-medium **:[[cmdk-group-heading]]:text-(--ui-text-tertiary)'
        : 'p-1 **:[[cmdk-group-heading]]:bg-popover **:[[cmdk-group-heading]]:px-2 **:[[cmdk-group-heading]]:py-1.5 **:[[cmdk-group-heading]]:text-xs **:[[cmdk-group-heading]]:font-medium **:[[cmdk-group-heading]]:text-muted-foreground',
      className,
    )}
    data-slot="command-group"
    {...props}
  />
)

export const CommandSeparator = ({
  className,
  ...props
}: ComponentProps<typeof CommandPrimitive.Separator>) => (
  <CommandPrimitive.Separator
    className={cn(
      '-mx-1 h-px',
      useContext(Variant) === 'menu' ? 'my-1 bg-(--ui-stroke-tertiary)' : 'bg-border',
      className,
    )}
    data-slot="command-separator"
    {...props}
  />
)

export const CommandItem = ({ className, ...props }: ComponentProps<typeof CommandPrimitive.Item>) => (
  <CommandPrimitive.Item
    className={cn(
      useContext(Variant) === 'menu'
        ? cn(
            menuItemClass,
            'cursor-pointer data-[selected=true]:bg-(--ui-control-active-background) data-[selected=true]:text-foreground',
          )
        : 'relative flex cursor-default select-none items-center gap-2 rounded-sm px-2 py-1.5 text-sm outline-none data-[selected=true]:bg-accent data-[selected=true]:text-accent-foreground',
      'data-[selected=true]:outline-hidden forced-colors:data-[selected=true]:-outline-offset-2 data-[disabled=true]:pointer-events-none data-[disabled=true]:opacity-50',
      className,
    )}
    data-slot="command-item"
    {...props}
  />
)

export const CommandShortcut = ({ className, ...props }: ComponentProps<'span'>) => (
  <span
    className={cn('ml-auto text-xs tracking-widest text-muted-foreground', className)}
    data-slot="command-shortcut"
    {...props}
  />
)
