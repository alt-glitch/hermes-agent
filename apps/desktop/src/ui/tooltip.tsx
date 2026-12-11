/**
 * Tooltips on Radix, the leaves of `main`'s `components/ui/tooltip.tsx`: its bubble's markup, class
 * list, arrow, delays and placements, `Tip`, `OverflowTip` and the hint label. What main's file reaches
 * into the app for is designed away:
 * - the i18n catalog and the keybind store (`TipKeybindLabel`): the caller passes the words and the
 *   shortcut's text (`TipHintLabel`); the kit knows no action ids;
 * - main's module-level input-modality tracker (`lib/input-modality.ts`): `TipRoot`, mounted once at
 *   the window's root, owns the listeners for its own life and hands the last input device down by
 *   context. Without it a focus never opens a tip (a mouse pick's focus restore must not), hover does.
 * Main's pane-clipping lookup (`[data-tree-group]`) is not carried: this app has no pane tree yet; the
 * viewport bounds the bubble.
 */

import { Tooltip as TooltipPrimitive } from 'radix-ui'
import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  type ComponentProps,
  type FocusEvent,
  type ReactNode,
} from 'react'

import { cn } from './cn'
import { usePortalContainer } from './portal-container'
import './tooltip.css'

/** Hover-open delay: below 150 ms a passing cursor opens the tip, above 250 ms a hover feels broken. */
const TIP_DELAY_MS = 200
/** After a tip closes the page stays warm this long: the next trigger opens at once. */
const TIP_SKIP_DELAY_MS = 300
/** A row's own content (not a control) tips only on a lingering hover. */
const OVERFLOW_TIP_DELAY_MS = 350
/** Sub-pixel rounding can report a 1 px overflow on a title that fits. */
const OVERFLOW_EPSILON = 2

export type InputModality = 'keyboard' | 'pointer'

export type TooltipPlacement = 'control' | 'row' | 'toolbar' | 'left-rail' | 'right-rail'

/** Preferred sides express intent; Radix still flips and shifts for the space there is. */
const PLACEMENTS = {
  control: { side: 'top', align: 'center' },
  row: { side: 'right', align: 'center' },
  toolbar: { side: 'bottom', align: 'center' },
  'left-rail': { side: 'right', align: 'center' },
  'right-rail': { side: 'left', align: 'center' },
} as const satisfies Record<TooltipPlacement, { side: string; align: string }>

/** The device behind the last real interaction; read when a trigger takes focus. */
const Modality = createContext<() => InputModality>(() => 'pointer')
const HasRoot = createContext(false)

/**
 * The window's tooltip root: Radix's provider (shared delays) and the input-modality listeners, which
 * live exactly as long as this element. Mount it once, around everything that draws tips.
 */
export const TipRoot = ({ children }: { readonly children: ReactNode }) => {
  const last = useRef<InputModality>('pointer')
  useEffect(() => {
    const keyboard = (event: KeyboardEvent): void => {
      // A modifier alone (Cmd held to click) is not keyboard navigation.
      if (!['Shift', 'Control', 'Alt', 'Meta'].includes(event.key)) last.current = 'keyboard'
    }
    const pointer = (): void => {
      last.current = 'pointer'
    }
    window.addEventListener('keydown', keyboard, true)
    window.addEventListener('pointerdown', pointer, true)
    return () => {
      window.removeEventListener('keydown', keyboard, true)
      window.removeEventListener('pointerdown', pointer, true)
    }
  }, [])
  return (
    <HasRoot value>
      <Modality value={() => last.current}>
        <TooltipProvider>{children}</TooltipProvider>
      </Modality>
    </HasRoot>
  )
}

export const TooltipProvider = ({
  delayDuration = 0,
  skipDelayDuration = TIP_SKIP_DELAY_MS,
  // Tips are labels, not surfaces: hoverable content leaves tips stuck open over drag regions.
  disableHoverableContent = true,
  ...props
}: ComponentProps<typeof TooltipPrimitive.Provider>) => (
  <TooltipPrimitive.Provider
    data-slot="tooltip-provider"
    delayDuration={delayDuration}
    disableHoverableContent={disableHoverableContent}
    skipDelayDuration={skipDelayDuration}
    {...props}
  />
)

/**
 * Focus opens a tip only when it came from the keyboard: menus and dialogs give focus back to their
 * trigger on close, and a tip popping over a fresh mouse pick is noise. `:focus-visible` alone is not
 * the gate (a menu's keyboard navigation leaves Chromium in keyboard modality after a mouse pick).
 */
export const keyboardFocusVisible = (
  element: { matches(selector: string): boolean },
  modality: InputModality,
): boolean => {
  if (modality !== 'keyboard') return false
  try {
    return element.matches(':focus-visible')
  } catch {
    return true
  }
}

const useFocusGate = (): ((event: FocusEvent<HTMLElement>) => void) => {
  const modality = useContext(Modality)
  return event => {
    if (!keyboardFocusVisible(event.currentTarget, modality())) event.preventDefault()
  }
}

export const Tooltip = (props: ComponentProps<typeof TooltipPrimitive.Root>) => (
  <TooltipPrimitive.Root data-slot="tooltip" {...props} />
)

export const TooltipTrigger = ({ onFocus, ...props }: ComponentProps<typeof TooltipPrimitive.Trigger>) => {
  const gate = useFocusGate()
  return (
    <TooltipPrimitive.Trigger
      data-slot="tooltip-trigger"
      onFocus={event => {
        onFocus?.(event)
        gate(event)
      }}
      {...props}
    />
  )
}

type TooltipContentProps = ComponentProps<typeof TooltipPrimitive.Content> & {
  readonly placement?: TooltipPlacement
}

export const TooltipContent = ({
  align,
  arrowPadding = 6,
  children,
  className,
  collisionPadding = 12,
  hideWhenDetached,
  placement = 'control',
  side,
  sideOffset = 5,
  ...props
}: TooltipContentProps) => {
  const preferred = PLACEMENTS[placement]
  return (
    <TooltipPrimitive.Portal container={usePortalContainer()}>
      <TooltipPrimitive.Content
        align={align ?? preferred.align}
        arrowPadding={arrowPadding}
        className={cn(
          'tooltip-bubble pointer-events-none z-(--z-over-modal) w-fit select-none bg-foreground px-2 py-1 text-[0.6875rem] font-medium leading-[1.4] text-background',
          className,
        )}
        collisionPadding={collisionPadding}
        data-slot="tooltip-content"
        hideWhenDetached={hideWhenDetached ?? (placement !== 'left-rail' && placement !== 'right-rail')}
        side={side ?? preferred.side}
        sideOffset={sideOffset}
        {...props}
      >
        <div className="tooltip-bubble-label" data-slot="tooltip-label">
          {children}
        </div>
        <TooltipPrimitive.Arrow asChild height={5} width={10}>
          <svg aria-hidden data-slot="tooltip-arrow" viewBox="0 0 10 5">
            <path d="M0 0h10L5.7 4.3a1 1 0 0 1-1.4 0Z" />
          </svg>
        </TooltipPrimitive.Arrow>
      </TooltipPrimitive.Content>
    </TooltipPrimitive.Portal>
  )
}

type TipProps = Omit<TooltipContentProps, 'content'> & {
  readonly label: ReactNode
  readonly children: ReactNode
  readonly delayDuration?: number
  /** Keep the trigger mounted but never open. */
  readonly disabled?: boolean
  /** WCAG 1.4.13: the pointer may move onto the tip without dismissing it. */
  readonly hoverable?: boolean
  readonly open?: boolean
  readonly onOpenChange?: (open: boolean) => void
}

/** Wrap `tip` in a provider unless a `TipRoot` above already gives one. */
const Provided = ({
  children,
  delayDuration,
  hoverable,
}: {
  readonly children: ReactNode
  readonly delayDuration: number
  readonly hoverable: boolean
}) =>
  useContext(HasRoot) ? (
    children
  ) : (
    <TooltipProvider delayDuration={delayDuration} disableHoverableContent={!hoverable}>
      {children}
    </TooltipProvider>
  )

/** A control's tip: `label` on hover after a short delay, or on keyboard focus. */
export const Tip = ({
  disabled,
  label,
  children,
  delayDuration = TIP_DELAY_MS,
  hoverable = false,
  open,
  onOpenChange,
  ...props
}: TipProps) => {
  if (label === null || label === undefined || label === '' || label === false) return children
  return (
    <Provided delayDuration={delayDuration} hoverable={hoverable}>
      <Tooltip
        delayDuration={delayDuration}
        disableHoverableContent={!hoverable}
        {...(onOpenChange === undefined ? {} : { onOpenChange })}
        {...(disabled === true ? { open: false } : open === undefined ? {} : { open })}
      >
        <TooltipTrigger asChild>{children}</TooltipTrigger>
        <TooltipContent {...props} className={cn(props.className, hoverable && 'pointer-events-auto')}>
          {label}
        </TooltipContent>
      </Tooltip>
    </Provided>
  )
}

const truncated = (element: HTMLElement): boolean =>
  element.scrollWidth - element.clientWidth > OVERFLOW_EPSILON ||
  element.scrollHeight - element.clientHeight > OVERFLOW_EPSILON

/**
 * A tip that opens only when its child's text is cut off (a title with an ellipsis): a tip repeating
 * a label that is fully shown is noise. It owns `open`: hover arms a timer after measuring; keyboard
 * focus opens at once; leaving, pressing or blurring closes. Wrap the element that clips.
 */
export const OverflowTip = ({
  label,
  children,
  delayDuration = OVERFLOW_TIP_DELAY_MS,
  hoverable = true,
  ...props
}: TipProps) => {
  const modality = useContext(Modality)
  const [open, setOpen] = useState(false)
  const timer = useRef<number | undefined>(undefined)
  const cancel = (): void => {
    if (timer.current !== undefined) window.clearTimeout(timer.current)
    timer.current = undefined
  }
  const close = (): void => {
    cancel()
    setOpen(false)
  }
  useEffect(() => () => window.clearTimeout(timer.current), [])
  if (label === null || label === undefined || label === '' || label === false) return children
  return (
    <Provided delayDuration={delayDuration} hoverable={hoverable}>
      <Tooltip disableHoverableContent={!hoverable} onOpenChange={next => !next && close()} open={open}>
        <TooltipPrimitive.Trigger
          asChild
          data-slot="tooltip-trigger"
          onBlur={close}
          onFocus={event => {
            if (keyboardFocusVisible(event.currentTarget, modality()) && truncated(event.currentTarget)) {
              cancel()
              setOpen(true)
            } else event.preventDefault()
          }}
          onPointerDown={close}
          onPointerEnter={event => {
            cancel()
            if (truncated(event.currentTarget))
              timer.current = window.setTimeout(() => setOpen(true), delayDuration)
          }}
          onPointerLeave={close}
        >
          {children}
        </TooltipPrimitive.Trigger>
        <TooltipContent {...props} className={cn(props.className, hoverable && 'pointer-events-auto')}>
          {label}
        </TooltipContent>
      </Tooltip>
    </Provided>
  )
}

/** A tip's words with an optional trailing shortcut hint (the caller formats the keys). */
export const TipHintLabel = ({ text, hint }: { readonly text: string; readonly hint?: string | null }) =>
  hint === undefined || hint === null || hint === '' ? (
    text
  ) : (
    <>
      {text}
      <span className="ms-2 opacity-55">{hint}</span>
    </>
  )
