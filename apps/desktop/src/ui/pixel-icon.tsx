/**
 * The portal's icon set (main `pixel-icon.tsx`, `lib/pixel-icons.ts`): under the portal shell every
 * codicon and Tabler glyph main maps is drawn as its Pixelarticons twin; the classic shell keeps
 * its glyphs. The mapping is main's, carried as data (`pixel-icons.json`).
 */

import * as Pixel from 'pixelarticons/react'
import { createContext, useContext, type SVGProps } from 'react'

import mapping from './pixel-icons.json'
import './pixel-icon.css'

type Glyph = (props: SVGProps<SVGSVGElement>) => React.JSX.Element

const GLYPHS: Readonly<Record<string, Glyph | undefined>> = Pixel
const MIRRORED: ReadonlySet<string> = new Set(mapping.mirrored)
const CODICON: Readonly<Record<string, string | undefined>> = mapping.codicon
const TABLER: Readonly<Record<string, string | undefined>> = mapping.tabler

/** The shell the window draws: the root provides it from the window's look. */
export const IconShell = createContext<'portal' | 'classic'>('classic')

export const useIconShell = (): 'portal' | 'classic' => useContext(IconShell)

const componentName = (name: string): string =>
  name
    .split('-')
    .map(part => part.charAt(0).toUpperCase() + part.slice(1))
    .join('')

/** main's own glyphs on the set's 24x24 2px grid, for shapes Pixelarticons does not ship
 * (main `lib/pixel-icon-registry.ts`, path data carried as content). */
const DRAWN: Readonly<Record<string, string>> = {
  'sidebar-right': 'M2 3h20v2H2zm0 16h20v2H2zM2 5h2v14H2zm18 0h2v14h-2zm-6 0h2v14h-2z',
  'message-plus': 'M20 2H4v2h16zm0 14H6v2h14zm2-12h-2v12h2zM4 4H2v18h2zm2 14H4v2h2zM16 8H8v2h8zM13 5h-2v8h2z',
  'bookmark-filled': 'M6 2h12v2H6zM4 4h16v14H4zM4 18h6v2H4zM14 18h6v2H14zM4 20h4v2H4zM16 20h4v2H16z',
  'zap-filled':
    'M12 1h2v2h-2zM10 3h4v2h-4zM8 5h6v2h-6zM6 7h8v2h-8zM4 9h18v2H4zM2 11h20v2H2zM2 13h18v2H2zM10 15h8v2h-8zM10 17h6v2h-6zM10 19h4v2h-4zM10 21h2v2h-2z',
  'star-filled':
    'M11 1h2v2h-2ZM9 3h6v4H9ZM1 7h22v4H1ZM3 11h18v2H3ZM5 13h14v3H5ZM3 16h18v2H3ZM3 18h7v2H3ZM14 18h7v2h-7ZM3 20h5v2H3ZM16 20h5v2h-5Z',
  'stop-solid': 'M4 2h16v2H4zM2 4h20v2H2zM2 6h20v12H2zM2 18h20v2H2zM4 20h16v2H4z',
}

const drawn =
  (path: string): Glyph =>
  props => (
    <svg
      fill="currentColor"
      height={24}
      viewBox="0 0 24 24"
      width={24}
      xmlns="http://www.w3.org/2000/svg"
      {...props}
    >
      <path d={path} />
    </svg>
  )

const DRAWN_GLYPHS: Readonly<Record<string, Glyph>> = Object.fromEntries(
  Object.entries(DRAWN).map(([name, path]) => [name, drawn(path)]),
)

const glyphOf = (pixel: string | undefined): Glyph | null =>
  pixel === undefined || pixel === 'classic'
    ? null
    : (DRAWN_GLYPHS[pixel] ?? GLYPHS[componentName(pixel)] ?? null)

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
