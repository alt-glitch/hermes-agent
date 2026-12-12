/** Public, renderer-only plugin API. This module runs inside the plugin frame. */
import { useSyncExternalStore, type ComponentType, type ReactNode } from 'react'
import { createStore, type ReadStore } from '../core/store'

export const ROUTES_AREA = 'routes'
export const PALETTE_AREA = 'palette'
export const STATUSBAR_AREAS = { left: 'statusBar.left', right: 'statusBar.right' } as const

export interface SettingsPage {
  readonly id: string
  readonly title: string
  readonly render: ComponentType
  readonly children?: readonly SettingsPage[]
}

export type Contribution =
  | { id: string; area: 'routes'; data: { path: string; label?: string }; render: ComponentType }
  | { id: string; area: 'statusBar.left' | 'statusBar.right'; render: ComponentType }
  | { id: string; area: 'palette'; data: { label: string; run(): void | Promise<void> } }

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
}

export interface HermesPlugin {
  readonly id: string
  readonly name: string
  readonly description?: string
  register(context: PluginContext): void | Promise<void>
}

export const atom = createStore
export const gateway = atom<'open' | 'closed'>('open')
export const host = { state: { gateway } }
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
