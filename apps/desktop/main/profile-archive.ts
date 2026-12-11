/**
 * `profiles.importArchive` (`ipc/features/profiles.ts`): `hermes profile import <archive> [--name N]`
 * through the CLI of the `hermes` this app runs, a short-lived child in the registry (a quit stops it).
 * The CLI prints `✓ Imported profile '<name>' at <path>` on success and `Error: <why>` on a refusal;
 * the answer carries the name or that line.
 */

import type { HandlersOf, ProfileImport } from '@hermes/desktop-ipc'
import type { profileChannels } from '../ipc/features/profiles.ts'
import { lastLine, runCaptured } from './backend.ts'
import type { ChildRegistry } from './children.ts'
import type { Located } from './locate.ts'

export interface ProfileArchiveDeps {
  readonly children: ChildRegistry
  readonly locate: () => Located | null
  readonly env: NodeJS.ProcessEnv
}

/** Unpacking a large archive (skills, memories, sessions) can take a while; never forever. */
const IMPORT_TIMEOUT_MS = 120_000

const IMPORTED = /Imported profile '([^']+)'/

export const importProfileArchive = async (
  deps: ProfileArchiveDeps,
  archive: string,
  name: string | undefined,
): Promise<ProfileImport> => {
  const located = deps.locate()
  if (located === null) return { ok: false, message: 'Hermes is not installed on this computer' }
  const args = ['profile', 'import', archive, ...(name === undefined ? [] : ['--name', name])]
  const run = await runCaptured(deps.children, 'hermes profile import', located.command, args, {
    env: deps.env,
    timeoutMs: IMPORT_TIMEOUT_MS,
  })
  if (run.kind === 'refused') return { ok: false, message: run.message }
  if (run.kind === 'timeout') return { ok: false, message: 'hermes profile import timed out' }
  const imported = IMPORTED.exec(run.stdout)?.[1]
  if (run.code === 0 && imported !== undefined) return { ok: true, profile: imported }
  const why = lastLine(run.stderr) ?? lastLine(run.stdout)
  return { ok: false, message: why ?? `hermes profile import failed (exit ${run.code ?? 'by signal'})` }
}

export const profileArchiveHandlers = (deps: ProfileArchiveDeps): HandlersOf<typeof profileChannels> => ({
  'profiles.importArchive': ({ archive, name }) => importProfileArchive(deps, archive, name),
})
