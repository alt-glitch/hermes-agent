/** Public, renderer-only plugin API. This module runs inside the plugin frame. */
import {
  createContext,
  useContext,
  useState,
  useSyncExternalStore,
  type ComponentProps,
  type ComponentType,
  type CSSProperties,
  type ReactNode,
} from 'react'
import { createStore, type ReadStore } from '../core/store'
import { toHost } from './link'

export const ROUTES_AREA = 'routes'
export const PALETTE_AREA = 'palette'
export const STATUSBAR_AREAS = { left: 'statusBar.left', right: 'statusBar.right' } as const
/** A `::name{attrs}` line in an older transcript. Accepted so an agent plugin's published desktop half (main's
 * `desktop/plugin.js`) registers; this Desktop still shows such a line as text. */
export const TRANSCRIPT_DIRECTIVE_AREA = 'transcript.directive'
// `TOOL_MEDIA_RENDERER_AREA` is not exported yet: main's plugins test for it and, without it, leave a tool's
// MEDIA file to the built-in player, which is what this Desktop does.

export interface SettingsPage {
  readonly id: string
  readonly title: string
  readonly render: ComponentType
  readonly children?: readonly SettingsPage[]
}

export interface TranscriptDirectiveProps {
  readonly attrs: Readonly<Record<string, string>>
  readonly source: string
  readonly streaming: boolean
  readonly sessionId?: string | null
}

export type Contribution =
  | { id: string; area: 'routes'; data: { path: string; label?: string }; render: ComponentType }
  | { id: string; area: 'statusBar.left' | 'statusBar.right'; render: ComponentType }
  | {
      id: string
      area: 'palette'
      data: { label: string; id?: string; keywords?: readonly string[]; run(): void | Promise<void> }
    }
  | {
      id: string
      area: 'transcript.directive'
      data: { name: string; render(props: TranscriptDirectiveProps): ReactNode }
    }

export interface HostEvent {
  readonly type: string
  readonly payload?: unknown
  readonly session_id?: string
}

export interface PluginContext {
  readonly id: string
  readonly source: string
  readonly storage: {
    get(key: string, fallback?: unknown): unknown
    set(key: string, value: unknown): void
    remove(key: string): void
  }
  register(item: Contribution): () => void
  registerMany(items: readonly Contribution[]): () => void
  registerSettingsPage(page: SettingsPage): () => void
  setTimeout(callback: () => void, ms: number): () => void
  setInterval(callback: () => void, ms: number): () => void
  addEventListener(
    ...args:
      | [type: string, callback: EventListener]
      | [
          target: EventTarget,
          type: string,
          callback: EventListenerOrEventListenerObject,
          options?: AddEventListenerOptions | boolean,
        ]
  ): () => void
  onDispose(dispose: () => void): void
  /** Hermes events of this plugin's own, from the conversations open in this window: `tool.complete` when one
   * of its tools ends (payload `{tool_id, name, args, duration_s, ok}`, `session_id` the conversation), and
   * `plugin.<id>.<event>` for an event it sent (`plugin.emit`). Released with the plugin. */
  onEvent(type: string, listener: (event: HostEvent) => void): () => void
  /** One of this plugin's own `[[rpc]]` methods on the connected Hermes (`plugin.call`): its JSON result, or a
   * rejection in Hermes' words. Rejected after `timeoutMs` (default 30 s) or when the plugin unloads. The result
   * is JSON as the plugin returned it: check its shape before use. */
  rpc(method: string, params?: object, options?: { timeoutMs?: number }): Promise<unknown>
  /** main's dashboard REST routes: not served by this Desktop (the rejection says so in words). */
  rest<T>(path: string, options?: { method?: string; body?: unknown; timeoutMs?: number }): Promise<T>
  readonly os: {
    revealPath(path: string): Promise<boolean>
    writeClipboard(text: string): Promise<boolean>
  }
}

export interface HermesPlugin {
  readonly id: string
  readonly name: string
  readonly description?: string
  register(context: PluginContext): void | Promise<void>
}

export const atom = createStore
export const gateway = atom<'open' | 'closed'>('open')
type NoticeLevel = 'error' | 'warning' | 'info' | 'success'
export const host = {
  state: { gateway },
  /** A toast in the window. Returns an id (main's signature); the host words nothing itself. */
  notify({ kind, message }: { kind: NoticeLevel; message: string }): string {
    toHost({ kind: 'notify', level: kind, message: message.slice(0, 500) || ' ' })
    return ''
  },
  /** Move the window to one of this plugin's pages or to Settings; the host refuses anything else. */
  navigate(path: string): void {
    toHost({ kind: 'navigate', path: path.slice(0, 512) })
  },
}
export const useValue = <T,>(value: ReadStore<T>) => useSyncExternalStore(value.subscribe, value.get)
export const cn = (...classes: readonly (string | false | undefined)[]) => classes.filter(Boolean).join(' ')
export const Tip = ({ label, children }: { label: string; children: ReactNode }) => (
  <span title={label}>{children}</span>
)
export const ListRow = ({
  title,
  description,
  action,
}: {
  title: string
  description?: string | undefined
  action?: ReactNode
}) => (
  <section>
    <div>
      <strong>{title}</strong>
      <p>{description}</p>
    </div>
    {action}
  </section>
)

export const ToggleRow = ({
  label,
  description,
  checked,
  onChange,
}: {
  label: string
  description?: string
  checked: boolean
  onChange(value: boolean): void
}) => (
  <ListRow
    title={label}
    description={description}
    action={
      <input
        type="checkbox"
        aria-label={label}
        checked={checked}
        onChange={event => onChange(event.currentTarget.checked)}
      />
    }
  />
)

export const SegmentedControl = ({
  value,
  options,
  onChange,
}: {
  value: string
  options: readonly { id: string; label: string }[]
  onChange(id: string): void
}) => (
  <div>
    {options.map(option => (
      <button key={option.id} aria-pressed={value === option.id} onClick={() => onChange(option.id)}>
        {option.label}
      </button>
    ))}
  </div>
)

// The UI kit main's published plugins import (frame-local, styled by the frame's own CSS).

type ButtonProps = ComponentProps<'button'> & {
  size?: 'default' | 'icon' | 'sm'
  variant?: 'default' | 'ghost' | 'outline'
}
export const Button = ({ size = 'default', variant = 'default', className, ...props }: ButtonProps) => (
  <button
    type="button"
    {...props}
    className={cn(className, 'hermes-button', 'size-' + size, 'variant-' + variant)}
  />
)

export const Codicon = ({
  name,
  size = 16,
  spinning,
  style,
}: {
  name: string
  size?: number
  spinning?: boolean
  style?: CSSProperties
}) => (
  <span
    aria-hidden="true"
    data-codicon={name}
    className={cn('codicon', 'codicon-' + name, spinning && 'codicon-modifier-spin')}
    style={{ fontSize: size, ...style }}
  />
)

interface Menu {
  readonly open: boolean
  setOpen(open: boolean): void
}
const MenuState = createContext<Menu>({ open: false, setOpen: () => undefined })

export const DropdownMenu = ({
  children,
  open,
  onOpenChange,
}: {
  children?: ReactNode
  open?: boolean
  onOpenChange?: (open: boolean) => void
}) => {
  const [own, setOwn] = useState(false)
  const shown = open ?? own
  const setOpen = (next: boolean) => {
    setOwn(next)
    onOpenChange?.(next)
  }
  return (
    <MenuState.Provider value={{ open: shown, setOpen }}>
      <span className="hermes-menu">{children}</span>
    </MenuState.Provider>
  )
}

export const DropdownMenuTrigger = ({ children }: { asChild?: boolean; children?: ReactNode }) => {
  const menu = useContext(MenuState)
  return (
    <span role="button" tabIndex={0} aria-expanded={menu.open} onClick={() => menu.setOpen(!menu.open)}>
      {children}
    </span>
  )
}

export const DropdownMenuContent = ({
  children,
  style,
}: {
  align?: 'center' | 'end' | 'start'
  children?: ReactNode
  style?: CSSProperties
}) =>
  useContext(MenuState).open ? (
    <div role="menu" style={style}>
      {children}
    </div>
  ) : null

export const DropdownMenuItem = ({
  children,
  disabled,
  onSelect,
  title,
}: {
  children?: ReactNode
  disabled?: boolean
  onSelect?: (event: Event) => void
  title?: string
}) => {
  const menu = useContext(MenuState)
  return (
    <button
      type="button"
      role="menuitem"
      disabled={disabled}
      title={title}
      onClick={event => {
        onSelect?.(event.nativeEvent)
        menu.setOpen(false)
      }}
    >
      {children}
    </button>
  )
}

export const DropdownMenuSeparator = () => <hr role="separator" />
