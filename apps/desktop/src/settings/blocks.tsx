/**
 * Building blocks pages share: a titled section, a card of rows, a row that opens another page,
 * buttons. Each shell's stylesheet draws them; the elements are the same, so a page is written
 * once for both shells wherever main shows the same content.
 */

import type { ReactNode } from 'react'

export const Section = ({
  title,
  aside,
  description,
  children,
  region,
}: {
  readonly title?: string | undefined
  /** Text at the right of the title (a count, "Saved on this computer"). */
  readonly aside?: ReactNode
  readonly description?: string | undefined
  readonly children?: ReactNode
  /** Draw the section as a named region (main does for some). */
  readonly region?: boolean
}) => {
  const head =
    title === undefined ? null : (
      <div className="s-section-head">
        <h3>{title}</h3>
        {aside !== undefined && <div className="s-section-aside">{aside}</div>}
        {description !== undefined && <p>{description}</p>}
      </div>
    )
  return region === true ? (
    <section aria-label={title} className="s-section">
      {head}
      {children}
    </section>
  ) : (
    <section className="s-section">
      {head}
      {children}
    </section>
  )
}

export const Card = ({ children }: { readonly children: ReactNode }) => (
  <div className="s-card">{children}</div>
)

/** A row that leads to another page: its name, a line about it, and its current value. */
export const LinkRow = ({
  label,
  description,
  value,
  icon,
  onClick,
}: {
  readonly label: string
  readonly description: string
  readonly value?: string
  readonly icon?: ReactNode
  readonly onClick: () => void
}) => (
  <button className="s-link-row" onClick={onClick} type="button">
    {icon}
    <span className="s-link-copy">
      <span className="s-link-label">{label}</span>
      <span className="s-link-desc">{description}</span>
    </span>
    {value !== undefined && <span className="s-link-value">{value}</span>}
  </button>
)

export const Button = ({
  children,
  onClick,
  tone = 'default',
  disabled,
  label,
  size,
}: {
  readonly children: ReactNode
  readonly onClick?: () => void
  readonly tone?: 'default' | 'primary' | 'ghost'
  readonly size?: 'sm'
  readonly disabled?: boolean
  readonly label?: string
}) => (
  <button
    aria-label={label}
    className="s-button"
    data-size={size}
    data-tone={tone}
    disabled={disabled}
    onClick={onClick}
    type="button"
  >
    {children}
  </button>
)

/** A line of muted text (an empty state, a note). */
export const Note = ({ children, as = 'p' }: { readonly children: ReactNode; readonly as?: 'p' | 'div' }) => {
  const Tag = as
  return <Tag className="s-note">{children}</Tag>
}
