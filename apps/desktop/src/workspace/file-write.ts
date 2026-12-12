import { isProfileId, type Bridge } from '@hermes/desktop-ipc'
import type { Edit } from './edits'
import { unwrap } from './watch'

/** Save and Save all both check the bytes originally opened. Only a deliberate
 * Overwrite inside the editor may acknowledge a newer version. */
export async function writeEdit(bridge: Bridge, profile: string, path: string, current: Edit, force = false) {
  const response = await bridge.invoke('fs.writeText', {
    path,
    ...(isProfileId(profile) ? { profile } : {}),
    text: current.text,
    expected: force ? (current.observed ?? current.original) : current.original,
  })
  if (!response.ok && response.error.kind === 'changed') {
    const latest = unwrap(await bridge.invoke('fs.readText', { path }))
    if (latest.binary || latest.truncated || latest.text.includes('\uFFFD'))
      throw new Error(response.error.message)
    return latest.text
  }
  unwrap(response)
  return null
}
