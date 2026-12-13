/** Icons: the codicon font's glyphs by name, and the app's own drawings used as masks. */

import type { CSSProperties } from 'react'

import { cn } from './cn'
import { PixelIcon, pixelForCodicon, useIconShell } from './pixel-icon'

/**
 * A codicon font glyph, or under the portal shell its Pixelarticons twin (same classes, 1em box).
 * `size` is the glyph's font size (a CSS length), which the pixel twin's 1em box follows.
 */
export const Codicon = ({
  name,
  className,
  size,
}: {
  readonly name: string
  readonly className?: string | undefined
  readonly size?: string
}) => {
  const shell = useIconShell()
  const classes = cn('codicon', `codicon-${name}`, className)
  const style: CSSProperties | undefined = size === undefined ? undefined : { fontSize: size }
  const pixel = shell === 'portal' ? pixelForCodicon(name) : null
  if (pixel !== null) {
    return <PixelIcon className={classes} height="1em" name={pixel} style={style} width="1em" />
  }
  return <span aria-hidden className={classes} style={style} />
}

/** A single-colour drawing painted in `currentColor` through a CSS mask. */
export const MaskIcon = ({ src, className }: { readonly src: string; readonly className: string }) => {
  const style: CSSProperties = { maskImage: `url("${src}")`, WebkitMaskImage: `url("${src}")` }
  return <span aria-hidden className={className} style={style} />
}

/** A titlebar-cluster glyph (main `shell/titlebar-icon.tsx`), sized by `--titlebar-icon-size`. */
export const TitlebarIcon = ({
  name,
  className,
  size = 'var(--titlebar-icon-size)',
}: {
  readonly name: string
  readonly className?: string
  readonly size?: string
}) => <Codicon className={cn('leading-none', className)} name={name} size={size} />
