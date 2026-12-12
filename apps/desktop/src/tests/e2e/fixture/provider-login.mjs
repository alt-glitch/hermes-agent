// The provider lives on loopback and the sign-in page never leaves this test.
import { shell } from 'electron'
import { appendFileSync } from 'node:fs'
import { join } from 'node:path'

shell.openExternal = async url => {
  if (new URL(url).origin !== process.env['HERMES_PORTAL_BASE_URL'])
    throw new Error('Unexpected sign-in page')
  appendFileSync(join(process.env['HERMES_HOME'], 'opened'), url + '\n')
}
await import('../../../../dist/main.js')
