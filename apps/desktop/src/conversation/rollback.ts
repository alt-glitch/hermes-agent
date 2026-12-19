/**
 * `/rollback` in a chat, as main's desktop runs it (slash-desktop-commands.ts): the window asks the
 * conversation's server for its checkpoints (`rollback.list`), a diff against one (`rollback.diff`)
 * or a restore (`rollback.restore`), and prints the answer under the command in main's words. The
 * server's `commands.run` has no `/rollback` for the desktop; main's terminal UI and desktop both
 * draw it from these three calls. A restore that takes the newest turn back arrives on the stream
 * (`history.rewound`), so the thread updates itself.
 */

import type { RollbackDiff, RollbackList, RollbackRestored, SessionId, WireClient } from '@hermes/wire'

import type { Translator } from '../i18n/load'

export type RollbackRequest =
  | { readonly method: 'rollback.list' }
  | { readonly method: 'rollback.diff'; readonly hash: string }
  | {
      readonly method: 'rollback.restore'
      readonly hash: string
      readonly file_path?: string
      readonly all?: true
    }

/** `/rollback` argument words -> the call (main's rollbackRequest); null for a usage error. */
export const rollbackRequest = (arg: string): RollbackRequest | null => {
  const words = arg.trim().split(/\s+/).filter(Boolean)
  const all = words.includes('--all')
  const rest = words.filter(word => word !== '--all')
  const first = rest[0]?.toLowerCase() ?? ''
  if (first === '' || first === 'list' || first === 'ls')
    return rest.length <= 1 && !all ? { method: 'rollback.list' } : null
  if (first === 'diff') {
    const hash = rest[1]
    return rest.length === 2 && !all && hash !== undefined ? { method: 'rollback.diff', hash } : null
  }
  const hash = rest[0] ?? ''
  const file = rest.slice(1).join(' ')
  return {
    method: 'rollback.restore',
    hash,
    ...(file !== '' && { file_path: file }),
    ...(all && { all: true as const }),
  }
}

const KEY = 'promptNotices.desktopCommands'

export const checkpointsText = (t: Translator, list: RollbackList): string => {
  if (!list.enabled) return t.t(`${KEY}.checkpointsDisabled`)
  if (list.checkpoints.length === 0) return t.t(`${KEY}.checkpointsEmpty`)
  return [
    t.t(`${KEY}.checkpointsHeader`),
    ...list.checkpoints.map((row, index) =>
      `${index + 1}. ${row.hash.slice(0, 8)}  ${row.timestamp}  ${row.message}`.trimEnd(),
    ),
    '',
    t.t(`${KEY}.checkpointsHint`),
  ].join('\n')
}

export const diffText = (t: Translator, diff: RollbackDiff): string =>
  [diff.stat, diff.diff].filter(Boolean).join('\n') || t.t(`${KEY}.noDiff`)

export const restoreText = (t: Translator, result: RollbackRestored): string => {
  if (!result.success)
    return t.t(`${KEY}.rollbackFailed`, { error: result.error || t.t(`${KEY}.unknownError`) })
  const lines = [t.t(`${KEY}.restored`, { hash: result.restored_to })]
  if (result.reason) lines.push(result.reason)
  if (result.history_removed) lines.push(t.t(`${KEY}.rewound`, { count: result.history_removed }))
  return lines.join('\n')
}

export const usageText = (t: Translator): string => t.t(`${KEY}.rollbackUsage`)

/** The text `/rollback <arg>` answers with in this chat; an error's message when a call fails. */
export const rollbackAnswer = async (
  client: WireClient,
  session: SessionId,
  t: Translator,
  arg: string,
): Promise<{ readonly text: string; readonly failed: boolean }> => {
  const request = rollbackRequest(arg)
  if (request === null) return { text: usageText(t), failed: true }
  try {
    switch (request.method) {
      case 'rollback.list':
        return { text: checkpointsText(t, await client.call('rollback.list', { session })), failed: false }
      case 'rollback.diff':
        return {
          text: diffText(t, await client.call('rollback.diff', { session, hash: request.hash })),
          failed: false,
        }
      case 'rollback.restore': {
        const { method: _method, ...params } = request
        const restored = await client.call('rollback.restore', { session, ...params })
        return { text: restoreText(t, restored), failed: !restored.success }
      }
    }
  } catch (error) {
    return {
      text: t.t(`${KEY}.error`, { message: error instanceof Error ? error.message : String(error) }),
      failed: true,
    }
  }
}
