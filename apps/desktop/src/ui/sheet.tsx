/**
 * A side drawer on Radix (`main`'s `components/ui/sheet.tsx`, right side): a dimmed scrim over the whole
 * window, the panel fixed to the right edge, the drawer's own close (main's two-stroke ×). The content is
 * the portal container for the menus opened inside it. main's choreographed enter/exit motion
 * (sheet-motion.ts) is not carried: the panel uses the plain slide the dialog kit already has.
 */

import './sheet.css'

import { Dialog as SheetPrimitive } from 'radix-ui'
import { useState, type ComponentProps } from 'react'

import { cn } from './cn'
import { DialogPortalContainer } from './portal-container'

export const Sheet = (props: ComponentProps<typeof SheetPrimitive.Root>) => (
  <SheetPrimitive.Root data-slot="sheet" {...props} />
)

export const SheetTitle = ({ className, ...props }: ComponentProps<typeof SheetPrimitive.Title>) => (
  <SheetPrimitive.Title
    className={cn('text-[0.9375rem] font-semibold text-foreground', className)}
    data-slot="sheet-title"
    {...props}
  />
)

/** main's SheetCloseButton: the × drawn as two strokes. */
export const SheetCloseButton = ({ className, ...props }: ComponentProps<'button'>) => (
  <button
    className={cn('sheet-close-button', className)}
    data-slot="sheet-close-button"
    type="button"
    {...props}
  >
    <svg aria-hidden="true" className="sheet-close-icon" data-slot="sheet-close-icon" viewBox="0 0 16 16">
      <line x1="3" x2="13" y1="3" y2="13" />
      <line x1="13" x2="3" y1="3" y2="13" />
    </svg>
  </button>
)

export const SheetContent = ({
  className,
  children,
  ...props
}: ComponentProps<typeof SheetPrimitive.Content>) => {
  const [node, setNode] = useState<HTMLDivElement | null>(null)
  return (
    <SheetPrimitive.Portal data-slot="sheet-portal">
      <SheetPrimitive.Overlay
        className="fixed inset-0 z-50 bg-black/22 backdrop-blur-[0.125rem] data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:animate-in data-[state=open]:fade-in-0"
        data-slot="sheet-overlay"
      />
      <SheetPrimitive.Content
        className={cn(
          'fixed inset-y-0 right-0 z-50 flex h-full w-3/4 flex-col gap-3 border-l border-(--ui-stroke-secondary) bg-(--ui-sidebar-surface-background) text-[length:var(--conversation-text-font-size)] shadow-md [contain:layout] data-[state=closed]:animate-out data-[state=closed]:slide-out-to-right data-[state=open]:animate-in data-[state=open]:slide-in-from-right sm:max-w-sm',
          className,
        )}
        data-sheet-side="right"
        data-slot="sheet-content"
        ref={setNode}
        {...props}
      >
        <DialogPortalContainer.Provider value={node}>{children}</DialogPortalContainer.Provider>
      </SheetPrimitive.Content>
    </SheetPrimitive.Portal>
  )
}
