/**
 * The redesign's page sections and cards (main `redesign/page-section.tsx`): a section header (a
 * title, an optional description, a quiet count or an action at the end) over its content, and the
 * card that groups rows on a page. Styles: page-section.css.
 */

import type { ComponentProps, ReactNode } from 'react'

import { cn } from '../cn'

export const PageSectionHeader = ({
  action,
  className,
  description,
  heading = 'h2',
  headingId,
  meta,
  title,
}: {
  readonly title: ReactNode
  readonly heading?: 'h2' | 'h3'
  readonly headingId?: string | undefined
  readonly description?: ReactNode
  /** Quiet trailing count or note aligned to the right text edge. */
  readonly meta?: ReactNode
  /** Trailing action control aligned to the right text edge. */
  readonly action?: ReactNode
  readonly className?: string | undefined
}) => {
  const Heading = heading
  return (
    <div className={cn('portal-section-head', className)} data-slot="portal-section-head">
      <Heading id={headingId}>{title}</Heading>
      {(meta !== undefined || action !== undefined) && (
        <div className="portal-section-trailing">
          {meta !== undefined && <span className="portal-section-meta">{meta}</span>}
          {action}
        </div>
      )}
      {description && <p className="portal-section-description">{description}</p>}
    </div>
  )
}

interface PageSectionProps extends Omit<ComponentProps<'section'>, 'title'> {
  readonly title?: ReactNode
  readonly heading?: 'h2' | 'h3'
  readonly headingId?: string | undefined
  readonly description?: ReactNode
  readonly meta?: ReactNode
  readonly action?: ReactNode
  readonly headerClassName?: string
}

export const PageSection = ({
  action,
  children,
  className,
  description,
  headerClassName,
  heading = 'h2',
  headingId,
  meta,
  title,
  ...props
}: PageSectionProps) => (
  <section className={cn('portal-section', className)} data-slot="portal-section" {...props}>
    {title !== undefined && (
      <PageSectionHeader
        action={action}
        className={headerClassName}
        description={description}
        heading={heading}
        headingId={headingId}
        meta={meta}
        title={title}
      />
    )}
    {children}
  </section>
)

/** The page card; `bleed={false}` keeps its rows inside the card's own inset. */
export const PageCard = ({
  bleed,
  className,
  ...props
}: ComponentProps<'div'> & { readonly bleed?: boolean }) => (
  <div
    className={cn('portal-card', className)}
    data-bleed={bleed === false ? 'false' : undefined}
    data-slot="portal-card"
    {...props}
  />
)
