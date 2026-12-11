/**
 * A modal dialog on Radix (`main`'s `components/ui/dialog.tsx`, its plain shell). The shell carries
 * position, size and skin and never clips: it is the portal container for the selects and
 * popovers opened inside it, which a clipping ancestor would crop. The body inside owns layout and
 * scroll. Main's banner variant and its page-opener focus return (an app concern) are not carried.
 */

import { IconX } from '@tabler/icons-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { useContext, useState, type ComponentProps, type ComponentType, type ReactNode } from 'react'

import { Button } from './button'
import { cn } from './cn'
import { PixelIcon, useIconShell } from './pixel-icon'
import { DialogPortalContainer } from './portal-container'

export const Dialog = (props: ComponentProps<typeof DialogPrimitive.Root>) => (
  <DialogPrimitive.Root data-slot="dialog" {...props} />
)

export const DialogTrigger = (props: ComponentProps<typeof DialogPrimitive.Trigger>) => (
  <DialogPrimitive.Trigger data-slot="dialog-trigger" {...props} />
)

export const DialogClose = (props: ComponentProps<typeof DialogPrimitive.Close>) => (
  <DialogPrimitive.Close data-slot="dialog-close" {...props} />
)

export const DialogOverlay = ({
  className,
  blur = true,
  ...props
}: ComponentProps<typeof DialogPrimitive.Overlay> & { readonly blur?: boolean }) => (
  <DialogPrimitive.Overlay
    className={cn(
      'fixed inset-0 z-(--z-modal-backdrop) pointer-events-auto bg-black/22 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:animate-in data-[state=open]:fade-in-0',
      blur && 'backdrop-blur-[0.125rem]',
      className,
    )}
    data-slot="dialog-overlay"
    {...props}
  />
)

/** Radix focuses the first focusable on open; a dialog with no field would focus (and tip) its X. */
export const preventCloseButtonAutoFocus = (event: Event): void => event.preventDefault()

const CloseGlyph = () =>
  useIconShell() === 'portal' ? (
    <PixelIcon className="size-4" height={24} name="close" width={24} />
  ) : (
    <IconX className="size-4" />
  )

/** The top-right X; it closes through the dialog's `onOpenChange`, as Escape does. */
export const DialogCloseButton = ({ label }: { readonly label: string }) => (
  <DialogPrimitive.Close asChild data-slot="dialog-close-button">
    <Button
      aria-label={label}
      className="absolute right-2.5 top-2.5 z-20 text-(--ui-text-tertiary) hover:bg-(--chrome-action-hover) hover:text-foreground"
      size="icon-xs"
      variant="ghost"
    >
      <CloseGlyph />
      <span className="sr-only">{label}</span>
    </Button>
  </DialogPrimitive.Close>
)

type DialogContentProps = ComponentProps<typeof DialogPrimitive.Content> & {
  /** The X's accessible label, or null for a dialog without one (a confirm closes by its buttons). */
  readonly closeLabel: string | null
  /** The body box's layout and scroll classes; `className` styles the shell. */
  readonly bodyClassName?: string
  /** The backdrop's skin, e.g. a heavier scrim for media. */
  readonly overlayClassName?: string
  /** Controls pinned to the shell rather than the scrolling body (pagers); they may sit past its edges. */
  readonly chrome?: ReactNode
  /** Keep the task underneath readable (no backdrop blur) for context-sensitive prompts. */
  readonly blurBackdrop?: boolean
  /** Size to the content, capped at the viewport, instead of `max-w-lg`. */
  readonly fitContent?: boolean
}

export const DialogContent = ({
  className,
  bodyClassName,
  children,
  closeLabel,
  fitContent = false,
  blurBackdrop = true,
  chrome,
  overlayClassName,
  ...props
}: DialogContentProps) => {
  // State, not a ref: the popovers inside re-render once the node exists.
  const [contentNode, setContentNode] = useState<HTMLElement | null>(null)
  // Opened from inside another dialog: both layers step above the parent so its scrim covers it.
  const nested = useContext(DialogPortalContainer) !== null
  return (
    <DialogPrimitive.Portal data-slot="dialog-portal">
      <DialogOverlay
        blur={blurBackdrop}
        className={cn(nested && 'z-[calc(var(--z-modal)+1)]', overlayClassName)}
      />
      <DialogPrimitive.Content
        className={cn(
          'fixed left-1/2 top-1/2 z-(--z-modal) pointer-events-auto flex max-h-[var(--dialog-max-h,85vh)] -translate-x-1/2 -translate-y-1/2 flex-col rounded-xl border border-(--stroke-nous) bg-(--ui-chat-bubble-background) text-[length:var(--conversation-text-font-size)] text-foreground shadow-nous duration-200 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-95 data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95',
          fitContent ? 'w-auto max-w-[92vw]' : 'w-full max-w-lg',
          nested && 'z-[calc(var(--z-modal)+2)]',
          className,
        )}
        data-slot="dialog-content"
        ref={setContentNode}
        {...props}
      >
        <DialogPortalContainer value={contentNode}>
          {/* `min-h-0` lets the body shrink inside the shell's max height and scroll; the
              `minmax(0,1fr)` column keeps unbreakable content from widening the track. */}
          <div
            className={cn(
              'grid min-h-0 grid-cols-[minmax(0,1fr)] gap-[var(--dialog-body-gap,0.75rem)] overflow-y-auto rounded-[inherit] p-[var(--dialog-body-padding,1rem)]',
              bodyClassName,
            )}
          >
            {children}
          </div>
          {chrome}
          {closeLabel !== null && <DialogCloseButton label={closeLabel} />}
        </DialogPortalContainer>
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  )
}

export const DialogHeader = ({ className, ...props }: ComponentProps<'div'>) => (
  <div
    className={cn('flex flex-col gap-1 text-center sm:text-left', className)}
    data-slot="dialog-header"
    {...props}
  />
)

export const DialogFooter = ({ className, ...props }: ComponentProps<'div'>) => (
  <div
    className={cn('flex flex-col-reverse gap-2 sm:flex-row sm:justify-end', className)}
    data-slot="dialog-footer"
    {...props}
  />
)

/** The title; an icon draws as the one dialog-header glyph, primary-tinted and inline. */
export const DialogTitle = ({
  className,
  icon: Icon,
  children,
  ...props
}: ComponentProps<typeof DialogPrimitive.Title> & {
  readonly icon?: ComponentType<{ className?: string }>
}) => (
  <DialogPrimitive.Title
    className={cn(
      'text-[0.9375rem] font-semibold tracking-tight text-foreground',
      Icon !== undefined && 'flex items-center gap-2',
      className,
    )}
    data-slot="dialog-title"
    {...props}
  >
    {Icon !== undefined && <Icon className="size-4 shrink-0 text-primary" />}
    {children}
  </DialogPrimitive.Title>
)

export const DialogDescription = ({
  className,
  ...props
}: ComponentProps<typeof DialogPrimitive.Description>) => (
  <DialogPrimitive.Description
    className={cn(
      'text-[length:var(--conversation-caption-font-size)] leading-(--conversation-caption-line-height) text-(--ui-text-tertiary)',
      className,
    )}
    data-slot="dialog-description"
    {...props}
  />
)
