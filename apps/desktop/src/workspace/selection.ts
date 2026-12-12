/** Add a user-selected passage to the active draft as a single removable chip.
 * A split still has exactly one active composer. Never create a draft behind
 * an overlay or in the wrong tab while that editor is unmounted. */
import type { Services } from '../app/services'
import { draftLength, insertChip, insertText, type Draft } from '../composer/draft'

export const appendSelection = (
  draft: Draft,
  text: string,
  label: string,
  kind: 'paste' | 'ref' = 'paste',
): Draft => {
  if (!text.trim()) return draft
  const at = draftLength(draft)
  const last = draft.segments.at(-1)
  const separate = last && (last.kind === 'chip' || !/\s$/.test(last.text))
  const before = separate ? insertText(draft, at, ' ') : draft
  const chip = insertChip(before, draftLength(before), {
    id: crypto.randomUUID(),
    kind,
    status: 'ready',
    text,
    label,
    href: null,
  })
  return insertText(chip, draftLength(chip), ' ')
}

export const focusWithSelection = (
  services: Pick<Services, 'route' | 'workspace'>,
  text = '',
  label = '',
): boolean => {
  if (services.route.get().kind === 'page' || document.querySelector('[role="dialog"]')) return false
  const editor = document.querySelector<HTMLElement>('[data-pane-active="true"] [data-composer-input]')
  if (!editor) return false
  const { buffer } = services.workspace.tabs.active.get()
  const { draft } = buffer.state.get()
  const next = appendSelection(draft, text, label)
  editor.focus()
  if (next !== draft) buffer.edit(next)
  return true
}

export const focusFromWorkspace = (services: Services): boolean => {
  if (document.activeElement?.closest('.workspace-xterm')) return false
  const selected = document.getSelection()
  if (selected && selected.rangeCount && !selected.isCollapsed) {
    const root = selected.getRangeAt(0).commonAncestorContainer
    const element = root instanceof Element ? root : root.parentElement
    const terminal = element?.closest('.workspace-job-output')
    if (terminal || element?.closest('.workspace-preview')) {
      const label = terminal ? services.t.t('rightSidebar.terminal') : services.t.t('rightSidebar.files')
      return focusWithSelection(services, selected.toString(), label)
    }
  }
  return focusWithSelection(services)
}
