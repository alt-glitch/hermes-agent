/**
 * A Hermes Market card and its controls on main's markup (main `catalog/catalog-card.tsx`,
 * `catalog-switch.tsx`, `catalog-metadata.tsx` CatalogHeaderMeta): the whole card opens the entry, the
 * title button being its one focus stop; the switch names its state (On/Off), never the action.
 */

import { useId, type ComponentProps, type CSSProperties, type ReactNode } from 'react'

import { useServices } from '../../app/services'
import { Badge } from '../../ui/badge'
import { cn } from '../../ui/cn'
import { Switch } from '../../ui/switch'
import type { DesktopPlugin } from '../../plugins/runtime'
import { catalogAuthor, catalogLabel, type CardVariant, type CatalogEntry } from './entries'

const CARD_ACCENTS = [
  '[--catalog-accent:var(--ui-blue)]',
  '[--catalog-accent:var(--ui-orange)]',
  '[--catalog-accent:var(--ui-purple)]',
  '[--catalog-accent:var(--ui-green)]',
  '[--catalog-accent:var(--ui-red)]',
  '[--catalog-accent:var(--ui-cyan)]',
  '[--catalog-accent:var(--ui-yellow)]',
]

/** Trust tiers read at a glance; the rest stay muted. */
const SOURCE_TONE: Readonly<Record<string, 'default' | 'success'>> = {
  official: 'default',
  verified: 'success',
}

/** Source and version, leading the card footer. */
export const CatalogHeaderMeta = ({ entry }: { readonly entry: CatalogEntry }) => (
  <span className="flex min-w-0 items-center justify-start gap-1">
    {entry.source && (
      <Badge className="max-w-full" size="xs" variant={SOURCE_TONE[entry.source] ?? 'muted'}>
        <span className="truncate">{catalogLabel(entry.source)}</span>
      </Badge>
    )}
    {entry.version && (
      <Badge size="xs" variant="muted">
        v{entry.version}
      </Badge>
    )}
  </span>
)

/** Both captions share one grid cell so the control never shifts. */
export const CatalogSwitch = (props: ComponentProps<typeof Switch>) => {
  const id = useId()
  const { t } = useServices()
  return (
    <label
      className="catalog-switch relative inline-flex shrink-0 items-center gap-2 text-xs text-(--ui-text-secondary)"
      htmlFor={id}
    >
      <span className="grid justify-items-end [&>*]:col-start-1 [&>*]:row-start-1">
        <span className={props.checked ? undefined : 'invisible'}>{t.t('common.on')}</span>
        <span className={props.checked ? 'invisible' : undefined}>{t.t('common.off')}</span>
      </span>
      <Switch size="xs" {...props} id={id} />
    </label>
  )
}

interface CatalogCardProps {
  readonly entry: CatalogEntry
  readonly action: ReactNode
  /** Said under the description instead of an action: why this version cannot install it. */
  readonly note?: string | undefined
  readonly accentIndex: number
  readonly variant?: CardVariant
  readonly onOpen: (entry: CatalogEntry) => void
  readonly style?: CSSProperties
  /** A desktop plugin's card also says its state and any load problem (its detail holds the actions). */
  readonly desktop?: DesktopPlugin
}

export const CatalogCard = ({
  entry,
  action,
  note,
  accentIndex,
  onOpen,
  style,
  desktop,
  variant = 'default',
}: CatalogCardProps) => {
  const author = catalogAuthor(entry)
  return (
    <article
      className={cn(
        'group relative flex min-w-0 flex-col overflow-hidden rounded-lg border',
        CARD_ACCENTS[accentIndex % CARD_ACCENTS.length],
      )}
      data-catalog-card
      data-catalog-variant={variant}
      data-entry-id={entry.id}
      data-desktop-plugin={desktop?.id}
      style={style}
    >
      {variant !== 'default' && (
        <div className="catalog-card-topline">
          <span className="min-w-0 truncate" title={author || undefined}>
            {author}
          </span>
          {/* z-10: the title button's card-wide ::after would otherwise swallow the click. */}
          {variant !== 'hero' && <span className="relative z-10 shrink-0">{action}</span>}
        </div>
      )}
      <div className="catalog-card-copy flex min-h-0 w-full flex-col gap-2 p-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <button
            aria-haspopup="dialog"
            aria-label={entry.name}
            className="min-w-0 flex-1 cursor-pointer text-left font-semibold leading-snug after:absolute after:inset-0 after:rounded-[inherit] focus-visible:outline-none focus-visible:after:outline-2 focus-visible:after:outline-primary focus-visible:after:-outline-offset-2"
            onClick={() => onOpen(entry)}
            type="button"
          >
            <span className="catalog-card-title line-clamp-2 min-w-0 break-words text-lg">
              {variant === 'default' ? entry.name : catalogLabel(entry.name)}
            </span>
          </button>
          {variant === 'default' && action && (
            <span className="relative shrink-0 opacity-[.66] transition-opacity group-focus-within:opacity-100 group-hover:opacity-100">
              {action}
            </span>
          )}
        </div>
        <div className="flex min-h-0 min-w-0 flex-col gap-2">
          {variant === 'default' && (
            <span className="flex w-full items-center gap-2 text-[length:var(--conversation-caption-font-size)] text-(--ui-text-tertiary)">
              <span className="min-w-0 flex-1 truncate">{author}</span>
              <CatalogHeaderMeta entry={entry} />
            </span>
          )}
          <span className="catalog-card-description line-clamp-4 min-h-0 text-[length:var(--conversation-caption-font-size)] leading-relaxed text-(--ui-text-secondary)">
            {entry.description}
          </span>
          {desktop && (
            <span className="text-[length:var(--conversation-caption-font-size)] text-(--ui-text-tertiary)">
              Desktop plugin · {desktop.state}
              {desktop.state === 'changed' && ' · The file changed. Review the new version to enable it.'}
              {desktop.problem && <span className="cap-error block">{desktop.problem}</span>}
            </span>
          )}
          {note && (
            <span
              className="text-[length:var(--conversation-caption-font-size)] text-(--ui-text-tertiary)"
              data-unavailable
            >
              {note}
            </span>
          )}
        </div>
      </div>
      {variant !== 'default' && (
        <div className="catalog-card-footer">
          <CatalogHeaderMeta entry={entry} />
          <span className="flex shrink-0 items-center gap-3">
            {variant === 'hero' && (
              <span className="catalog-hero-action relative z-10 shrink-0">{action}</span>
            )}
          </span>
        </div>
      )}
    </article>
  )
}
