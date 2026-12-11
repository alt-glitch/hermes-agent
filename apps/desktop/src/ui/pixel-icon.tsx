/**
 * The portal's icon set (main `pixel-icon.tsx`, `lib/pixel-icons.ts`): under the portal shell every
 * codicon and Tabler glyph main maps is drawn as its Pixelarticons twin; the classic shell keeps
 * its glyphs. The mapping is main's, carried as data (`pixel-icons.json`).
 */

import { createContext, useContext, type ComponentType, type SVGProps } from 'react'

import { PIXEL_ICONS } from './pixel-icon-registry'
import mapping from './pixel-icons.json'
import './pixel-icon.css'

type Glyph = ComponentType<SVGProps<SVGSVGElement>>

/** One module per glyph the mapping names (main's registry), so the bundle carries those, not the set. */
const GLYPHS: Readonly<Record<string, Glyph | undefined>> = PIXEL_ICONS
const MIRRORED: ReadonlySet<string> = new Set(mapping.mirrored)
const CODICON: Readonly<Record<string, string | undefined>> = mapping.codicon
const TABLER: Readonly<Record<string, string | undefined>> = mapping.tabler

/** The shell the window draws: the root provides it from the window's look. */
export const IconShell = createContext<'portal' | 'classic'>('classic')

export const useIconShell = (): 'portal' | 'classic' => useContext(IconShell)

const glyphOf = (pixel: string | undefined): Glyph | null =>
  pixel === undefined || pixel === 'classic' ? null : (GLYPHS[pixel] ?? null)

/** The pixel twin of a codicon, or null when the classic glyph draws. */
export const pixelForCodicon = (name: string): string | null => {
  const pixel = CODICON[name]
  return pixel === undefined || pixel === 'classic' || glyphOf(pixel) === null ? null : pixel
}

/** The pixel twin of a Tabler icon (by main's alias, e.g. `ChevronDown`), or null. */
export const pixelForTabler = (alias: string): string | null => {
  const pixel = TABLER[alias]
  return pixel === undefined || pixel === 'classic' || glyphOf(pixel) === null ? null : pixel
}

export const PixelIcon = ({ name, ...props }: SVGProps<SVGSVGElement> & { readonly name: string }) => {
  const Drawn = glyphOf(name)
  if (Drawn === null) return null
  return (
    <Drawn
      aria-hidden="true"
      data-icon-set="pixel"
      data-pixel-icon={name}
      data-rtl-mirror={MIRRORED.has(name) ? '' : undefined}
      focusable="false"
      {...props}
    />
  )
}
