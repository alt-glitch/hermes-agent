/** Icons: the codicon font's glyphs by name, and the app's own drawings used as masks. */

import '@vscode/codicons/dist/codicon.css'

import type { CSSProperties } from 'react'

export const Codicon = ({ name, className }: { readonly name: string; readonly className?: string }) => (
  <span aria-hidden className={`codicon codicon-${name}${className === undefined ? '' : ` ${className}`}`} />
)

/** A single-colour drawing painted in `currentColor` through a CSS mask. */
export const MaskIcon = ({ src, className }: { readonly src: string; readonly className: string }) => {
  const style: CSSProperties = { maskImage: `url("${src}")`, WebkitMaskImage: `url("${src}")` }
  return <span aria-hidden className={className} style={style} />
}
