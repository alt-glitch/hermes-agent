/**
 * The setup card's chevrons as each shell draws them: Pixelarticons glyphs in the portal (MIT,
 * (c) Gerrit Halfmann; the two paths are the set's `chevron-right` and `chevron-down`), Tabler's
 * in classic, where they stay in the accessibility tree as unnamed images, as in main.
 */

import { IconChevronDown, IconChevronRight } from '@tabler/icons-react'

import type { Shell } from '../i18n/load'

const PIXEL = {
  right:
    'M16 13v-2h-2v2h2Zm-2-2V9h-2v2h2Zm0 4v-2h-2v2h2Zm-2-6V7h-2v2h2Zm0 8v-2h-2v2h2ZM10 7V5H8v2h2Zm0 12v-2H8v2h2Z',
  down: 'M13 16h-2v-2h2v2Zm-2-2H9v-2h2v2Zm4 0h-2v-2h2v2Zm-6-2H7v-2h2v2Zm8 0h-2v-2h2v2ZM7 10H5V8h2v2Zm12 0h-2V8h2v2Z',
} as const

export const Chevron = ({
  shell,
  direction,
  className,
}: {
  readonly shell: Shell
  readonly direction: 'right' | 'down'
  readonly className?: string
}) => {
  if (shell === 'classic') {
    const Icon = direction === 'right' ? IconChevronRight : IconChevronDown
    return <Icon className={className} />
  }
  return (
    <svg aria-hidden="true" className={className} fill="currentColor" focusable="false" viewBox="0 0 24 24">
      <path d={PIXEL[direction]} />
    </svg>
  )
}
