/** The few button looks the setup screens use (main's `Button` variants they share). */

import type { ButtonHTMLAttributes } from 'react'

import './button.css'

export type Variant = 'default' | 'secondary' | 'ghost' | 'text' | 'destructive'
export type Size = 'default' | 'sm' | 'xs'

export const Button = ({
  variant = 'default',
  size = 'default',
  className,
  type = 'button',
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { readonly variant?: Variant; readonly size?: Size }) => (
  <button
    {...rest}
    className={className === undefined ? 'setup-button' : `setup-button ${className}`}
    data-size={size}
    data-variant={variant}
    // oxlint-disable-next-line react/button-has-type -- the caller's type, `button` by default
    type={type}
  />
)
