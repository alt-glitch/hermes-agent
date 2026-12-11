/**
 * One launch, as the app's entry runs it: claim the instance for a user-data dir, then print the
 * role. The primary also prints every launch handed to it, until it has seen `expect` of them.
 * Usage: bun claim.ts <userDataDir> <id> <expect>
 */

import { claimInstance, lockAddress } from '../../../main/instance.ts'

const [userDataDir = '', id = '', expected = '0'] = process.argv.slice(2)
const claim = await claimInstance(lockAddress(userDataDir, process.platform), {
  argv: ['hermes', `--launch=${id}`],
  cwd: '/',
})
if (claim.role === 'secondary') {
  process.stdout.write(`${JSON.stringify({ id, role: 'secondary', delivered: claim.delivered })}\n`)
  process.exit(0)
}
process.stdout.write(`${JSON.stringify({ id, role: 'primary' })}\n`)
let seen = 0
claim.lock.onLaunch(launch => {
  process.stdout.write(`${JSON.stringify({ id, received: launch.argv[1] })}\n`)
  seen += 1
  if (seen >= Number(expected)) void claim.lock.release().then(() => process.exit(0))
})
if (Number(expected) === 0) await claim.lock.release().then(() => process.exit(0))
setTimeout(() => process.exit(3), 20_000)
