/** Icons: the codicon font's glyphs by name, and the app's own drawings used as masks. */

import type { CSSProperties } from 'react'

import { cn } from './cn'
import { PixelIcon, pixelForCodicon } from './pixel-icon'

/**
 * A codicon glyph as its Pixelarticons twin where main maps one (same classes, 1em box), else the font glyph.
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
  const classes = cn('codicon', `codicon-${name}`, className)
  const style: CSSProperties | undefined = size === undefined ? undefined : { fontSize: size }
  const pixel = pixelForCodicon(name)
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
