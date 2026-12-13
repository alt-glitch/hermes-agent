/**
 * The settings blocks the Local Models page is drawn with, in main's Portal markup and classes
 * (`app/settings/primitives.tsx` `ListRow`, `Pill`, `SettingsContent`; `settings-card.tsx`
 * `SettingsGroup` over `SettingsCard`; `local-model-download-progress.tsx` `ProgressBar`).
 */

import { Tooltip } from 'radix-ui'
import type { ComponentProps, ReactElement, ReactNode } from 'react'

import { Badge, type BadgeVariant } from '../../ui/badge'
import { cn } from '../../ui/cn'
import { usePortalContainer } from '../../ui/portal-container'
import { Skeleton } from '../../ui/skeleton'

const LIST_ROW_COLUMNS = '@2xl:grid-cols-[minmax(0,1fr)_minmax(15rem,22rem)]'

export type PillTone = 'muted' | 'primary' | 'success' | 'warn' | 'destructive'

const PILL_VARIANT: Readonly<Record<PillTone, BadgeVariant>> = {
  muted: 'muted',
  primary: 'default',
  success: 'success',
  warn: 'warn',
  destructive: 'destructive',
}

/** Rest props reach the badge's node, so a `Tip` wrapping a pill still gets its hover handlers. */
export const Pill = ({
  tone = 'muted',
  children,
  ...props
}: { readonly tone?: PillTone; readonly children: ReactNode } & Omit<
  ComponentProps<typeof Badge>,
  'variant'
>) => (
  <Badge variant={PILL_VARIANT[tone]} {...props}>
    {children}
  </Badge>
)

export const Tip = ({
  label,
  children,
}: {
  readonly label: string | undefined
  readonly children: ReactElement
}) => {
  const container = usePortalContainer()
  if (!label) return children
  return (
    <Tooltip.Provider delayDuration={240}>
      <Tooltip.Root>
        <Tooltip.Trigger asChild>{children}</Tooltip.Trigger>
        <Tooltip.Portal container={container}>
          <Tooltip.Content
            className="tooltip-bubble pointer-events-none z-(--z-over-modal) w-fit select-none bg-foreground px-2 py-1 text-[0.6875rem] font-medium leading-[1.4] text-background"
            data-slot="tooltip-content"
            side="top"
            sideOffset={5}
          >
            {label}
          </Tooltip.Content>
        </Tooltip.Portal>
      </Tooltip.Root>
    </Tooltip.Provider>
  )
}

/** The page body. The settings frame around it scrolls and insets it (main's `SettingsContent` did both). */
export const SettingsContent = ({ children }: { readonly children: ReactNode }) => (
  <div className="local-models pb-20" data-slot="settings-content">
    {children}
  </div>
)

/** The one settings row: the label and its description, the control beside it (under it when narrow). */
export const ListRow = ({
  title,
  description,
  action,
  below,
}: {
  readonly title: ReactNode
  readonly description?: ReactNode
  readonly action?: ReactNode
  readonly below?: ReactNode
}) => (
  <div className="@container" data-setting="" data-slot="settings-row">
    <div className={cn('grid gap-3 py-3', LIST_ROW_COLUMNS, '@2xl:items-center')}>
      <div className="min-w-0">
        <div className="flex items-center justify-between gap-3 text-[length:var(--conversation-text-font-size)] font-medium text-foreground">
          <span className="min-w-0">{title}</span>
        </div>
        {description && (
          <div className="mt-1 text-[length:var(--conversation-caption-font-size)] leading-(--conversation-caption-line-height) text-(--ui-text-tertiary)">
            {description}
          </div>
        )}
        {below}
      </div>
      {action && (
        <div className="flex min-w-0 flex-wrap items-center gap-2 @2xl:justify-self-end @2xl:justify-end">
          {action}
        </div>
      )}
    </div>
  </div>
)

/** Local Models' titled block: a Portal section heading over one card. */
export const SectionFrame = ({
  aside,
  children,
  meta,
  title,
  id,
}: {
  readonly aside?: ReactNode
  readonly children: ReactNode
  readonly meta?: string | undefined
  readonly title: string
  readonly id?: string
}) => {
  const trailing = aside ? (
    <span className="inline-flex items-center gap-2">
      {meta}
      {aside}
    </span>
  ) : (
    meta
  )
  return (
    <section
      className="portal-section global-settings-section mt-6 flex min-w-0 flex-col gap-3 first:mt-0"
      data-slot="portal-section"
      id={id}
    >
      {/* main's page-section.css lays the head out like this; the classes keep it so here. */}
      <div
        className="portal-section-head global-settings-section-head flex min-w-0 flex-wrap items-baseline justify-between gap-x-4 gap-y-1"
        data-slot="portal-section-head"
      >
        <h3 className="m-0 min-w-0 text-[length:var(--conversation-text-font-size)] font-semibold">
          {title}
        </h3>
        {trailing !== undefined && (
          <div className="portal-section-trailing ms-auto inline-flex shrink-0 items-center gap-3">
            <span className="portal-section-meta text-xs text-muted-foreground tabular-nums">{trailing}</span>
          </div>
        )}
      </div>
      <div className="portal-card global-settings-card" data-slot="portal-card">
        {children}
      </div>
    </section>
  )
}

export const ProgressBar = ({
  percent,
  paused = false,
}: {
  readonly percent: number | null
  readonly paused?: boolean
}) => (
  <div
    aria-valuemax={100}
    aria-valuemin={0}
    {...(percent === null ? {} : { 'aria-valuenow': percent })}
    className="h-1.5 w-full overflow-hidden rounded-full bg-(--ui-bg-tertiary)"
    role="progressbar"
  >
    <div
      className={cn(
        'h-full rounded-full',
        paused ? 'bg-muted-foreground/60' : 'bg-primary transition-[width] duration-300',
      )}
      style={{ width: `${Math.max(0, Math.min(100, percent ?? 0))}%` }}
    />
  </div>
)

/** The page in its loading shape: two sections of rows. */
export const LocalModelsSkeleton = () => (
  <SettingsContent>
    {[2, 4].map((rows, i) => (
      <section className={cn(i > 0 && 'mt-6')} key={rows}>
        <div className="grid gap-1">
          {Array.from({ length: rows }, (_, r) => (
            <div className="@container" key={r}>
              <div className={cn('grid gap-3 py-3', LIST_ROW_COLUMNS, '@2xl:items-center')}>
                <div className="min-w-0 space-y-1.5">
                  <Skeleton className="h-3.5 w-40 max-w-full" />
                  <Skeleton className="h-3 w-64 max-w-full" />
                </div>
                <Skeleton className="h-8 w-full @2xl:w-72 @2xl:justify-self-end" />
              </div>
            </div>
          ))}
        </div>
      </section>
    ))}
  </SettingsContent>
)
