/**
 * Profile archives (Import profile… in the profile rail and the palette): the main process runs the
 * CLI of the `hermes` this app runs, `hermes profile import <archive> [--name <name>]`, the same
 * command and the same refusals a person meets in a terminal (an archive without exactly one top-level
 * directory, a name already taken, `default`). The CLI owns the profile store; this answers what it
 * said: the new profile's name, or its error line.
 */

import * as s from '../schema.ts'
import { invoke, out, path } from '../define.ts'

export type ProfileImport =
  | { readonly ok: true; readonly profile: string }
  | { readonly ok: false; readonly message: string }

export const profileChannels = {
  'profiles.importArchive': invoke(
    s.object({ archive: path, name: s.optional(s.string({ min: 1, max: 64 })) }),
    out<ProfileImport>(),
  ),
} as const
