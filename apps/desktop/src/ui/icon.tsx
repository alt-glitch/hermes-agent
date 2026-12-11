/** Icons: the codicon font's glyphs by name, and the app's own drawings used as masks. */

import '@vscode/codicons/dist/codicon.css'

import type { CSSProperties } from 'react'

import { PixelIcon, pixelForCodicon, useIconShell } from './pixel-icon'

/** A codicon font glyph, or under the portal shell its Pixelarticons twin (same classes, 1em box). */
export const Codicon = ({ name, className }: { readonly name: string; readonly className?: string }) => {
  const shell = useIconShell()
  const classes = `codicon codicon-${name}${className === undefined ? '' : ` ${className}`}`
  const pixel = shell === 'portal' ? pixelForCodicon(name) : null
  if (pixel !== null) return <PixelIcon className={classes} height="1em" name={pixel} width="1em" />
  return <span aria-hidden className={classes} />
}

/** A single-colour drawing painted in `currentColor` through a CSS mask. */
export const MaskIcon = ({ src, className }: { readonly src: string; readonly className: string }) => {
  const style: CSSProperties = { maskImage: `url("${src}")`, WebkitMaskImage: `url("${src}")` }
  return <span aria-hidden className={className} style={style} />
}
