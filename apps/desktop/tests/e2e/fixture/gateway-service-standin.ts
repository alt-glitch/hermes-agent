/**
 * The stand-in for `hermes [--profile P] gateway service-status|install|uninstall`, per main's
 * contract (the rewrite's CLI does not build these yet). `standin.ts` hands these commands here.
 *
 * The login unit is a JSON file, `<STANDIN_DIR>/gateway-service.json` ({installed, enabled,
 * choice}); every run appends its argv to `gateway-service-calls.jsonl`. Knobs:
 * - STANDIN_SERVICE=older: exit 2 with what a CLI without `service-status` prints.
 * - STANDIN_SERVICE=unbuilt: exit 69 as a rewrite build without the command does.
 * - STANDIN_SERVICE=hang: never answer.
 * - STANDIN_SERVICE=stuck: install and uninstall exit 0 and change nothing.
 * - STANDIN_SERVICE=fail: install and uninstall exit 1 with a reason on stderr.
 * - `<STANDIN_DIR>/gateway-service.line`: print this verbatim as the status instead.
 */

import { appendFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

interface Unit {
  installed: boolean
  enabled: boolean
  choice: 'install' | 'decline' | null
}

export async function serviceCommand(args: readonly string[], dir: string): Promise<number> {
  mkdirSync(dir, { recursive: true })
  appendFileSync(join(dir, 'gateway-service-calls.jsonl'), `${JSON.stringify(args)}\n`)
  const mode = process.env['STANDIN_SERVICE'] ?? ''
  if (mode === 'hang') await Bun.sleep(3_600_000)
  if (mode === 'older') {
    process.stderr.write(
      "usage: hermes gateway [-h] ...\nhermes gateway: 'service-status' is not a `hermes gateway` command.\n",
    )
    return 2
  }
  if (mode === 'unbuilt') {
    process.stderr.write('`hermes gateway service-status` is not in this build of Hermes yet.\n')
    return 69
  }
  const file = join(dir, 'gateway-service.json')
  const unit: Unit = existsSync(file)
    ? (JSON.parse(readFileSync(file, 'utf8')) as Unit)
    : { installed: false, enabled: false, choice: null }
  if (args.includes('service-status')) {
    const line = join(dir, 'gateway-service.line')
    process.stdout.write(
      existsSync(line)
        ? readFileSync(line, 'utf8')
        : `${JSON.stringify({ available: true, backend: 'systemd', ...unit, managed: false, reason: null })}\n`,
    )
    return 0
  }
  if (mode === 'fail') {
    process.stderr.write('Failed to enable hermes-gateway.service: Access denied\n')
    return 1
  }
  if (mode === 'stuck') return 0
  const next: Unit = args.includes('--decline')
    ? args.includes('uninstall')
      ? { installed: false, enabled: false, choice: 'decline' }
      : { ...unit, choice: 'decline' }
    : { installed: true, enabled: true, choice: 'install' }
  writeFileSync(file, JSON.stringify(next))
  return 0
}

if (import.meta.main) {
  const dir = process.env['STANDIN_DIR'] ?? process.env['HERMES_HOME'] ?? '/tmp'
  process.exit(await serviceCommand(process.argv.slice(2), dir))
}
