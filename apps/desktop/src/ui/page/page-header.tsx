/**
 * The redesign's one page header (main `redesign/page-header.tsx`): every routed page with a title
 * renders it, so the H1, its description, the actions and the tab bar sit at the same place on every
 * page. Geometry is token-driven (`--portal-page-*`); the page's own column rules place it.
 */

import type { ComponentProps, ReactNode } from 'react'

import { cn } from '../cn'

interface PageHeaderProps extends Omit<ComponentProps<'header'>, 'title'> {
  readonly title: ReactNode
  /** One line under the H1 (a page's description). */
  readonly description?: ReactNode
  /** The page's trail, 8px above the H1 and inside the page top band. */
  readonly breadcrumb?: ReactNode
  /** A tile before the titles (the agent avatar); it spans the title and description rows. */
  readonly leading?: ReactNode
  /** A small line above the H1. */
  readonly eyebrow?: ReactNode
  /** A chip beside the H1, outside the heading's name. */
  readonly badge?: ReactNode
  /** Controls at the end of the H1 row. */
  readonly actions?: ReactNode
  /** A tab row. With tabs the title block always reserves its full height. */
  readonly tabs?: ReactNode
}

export const PageHeader = ({
  actions,
  badge,
  breadcrumb,
  className,
  description,
  eyebrow,
  leading,
  tabs,
  title,
  ...props
}: PageHeaderProps) => {
  const heading = <h1>{title}</h1>
  return (
    <header
      className={cn('portal-page-header', className)}
      data-breadcrumb={breadcrumb ? '' : undefined}
      data-tabs={tabs ? '' : undefined}
      {...props}
    >
      <div className="portal-page-header-block">
        {breadcrumb}
        <div
          className="portal-page-header-title"
          data-eyebrow={eyebrow ? '' : undefined}
          data-leading={leading ? '' : undefined}
        >
          {leading && <div className="portal-page-header-leading">{leading}</div>}
          {eyebrow && <div className="portal-page-header-eyebrow">{eyebrow}</div>}
          {badge ? (
            <div className="portal-page-header-name">
              {heading}
              {badge}
            </div>
          ) : (
            heading
          )}
          {description && <div className="portal-page-header-description">{description}</div>}
          {actions && <div className="portal-page-header-actions">{actions}</div>}
        </div>
      </div>
      {tabs}
    </header>
  )
}
