/**
 * WSL detection at startup (main's `isWslEnvironment` in bootstrap-platform.ts): Linux with
 * `WSL_DISTRO_NAME` or `WSL_INTEROP`, or a Microsoft kernel; never another platform.
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'

import { readStartup } from '../../main/startup.ts'

const plain = '6.8.0-49-generic'
const wslKernel = fc.constantFrom('6.6.87.2-microsoft-standard-WSL2', '5.15.0-WSL2', '4.4.0-19041-Microsoft')

const wsl = (env: NodeJS.ProcessEnv, platform: NodeJS.Platform, release: string): boolean =>
  readStartup(['electron'], env, platform, false, '/home/u', () => release).wsl

test('WSL is Linux with a WSL variable or a Microsoft kernel', () => {
  fc.assert(
    fc.property(
      fc.constantFrom<NodeJS.Platform>('linux', 'darwin', 'win32'),
      fc.record({
        WSL_DISTRO_NAME: fc.option(fc.constant('Ubuntu'), { nil: undefined }),
        WSL_INTEROP: fc.option(fc.constant('/run/WSL/1_interop'), { nil: undefined }),
      }),
      fc.boolean(),
      wslKernel,
      (platform, vars, microsoft, kernel) => {
        const env = Object.fromEntries(Object.entries(vars).filter(([, v]) => v !== undefined))
        const expected = platform === 'linux' && (Object.keys(env).length > 0 || microsoft)
        expect(wsl(env, platform, microsoft ? kernel : plain)).toBe(expected)
      },
    ),
  )
})

test('an unreadable kernel release is not WSL', () => {
  expect(wsl({}, 'linux', '')).toBe(false)
})
