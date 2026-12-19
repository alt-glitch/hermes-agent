/**
 * The saved settings of "Execution on this computer" (main/user-device/settings.ts) in `main`'s own
 * file, `user-device.json`, and the computer's facts (main/user-device/descriptor.ts) from a stand-in
 * host for each platform, as main's settings.ts and descriptor.test.ts read them.
 */

import { afterAll, expect, test } from 'bun:test'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, win32 } from 'node:path'
import { channels, userDeviceAgentKey, userDeviceDeclaration } from '@hermes/desktop-ipc'

import { type DescriptorHost, detectDeviceFacts, shellPath } from '../../main/user-device/descriptor.ts'
import { findOnPath, UserDevices } from '../../main/user-device/index.ts'
import { USER_DEVICE_SETTINGS_FILE, UserDeviceStore } from '../../main/user-device/settings.ts'

const root = mkdtempSync(join(process.env['DESKTOP_TEST_TMP'] ?? tmpdir(), 'user-device-'))
afterAll(() => rmSync(root, { recursive: true, force: true }))
let n = 0
const userData = (content?: string): string => {
  const dir = join(root, `u${(n += 1)}`)
  if (content !== undefined) {
    mkdirSync(dir, { recursive: true })
    writeFileSync(join(dir, USER_DEVICE_SETTINGS_FILE), content)
  }
  return dir
}
const saved = (dir: string): Record<string, unknown> =>
  JSON.parse(readFileSync(join(dir, USER_DEVICE_SETTINGS_FILE), 'utf8')) as Record<string, unknown>

test("main's file is read as main wrote it; Ask rows, bad keys and bad modes are not settings", async () => {
  const dir = join(root, 'main-file')
  const file = join(dir, USER_DEVICE_SETTINGS_FILE)
  await Bun.write(
    file,
    JSON.stringify({
      agents: {
        '["local","work"]': 'off',
        '["box","default"]': 'always',
        '["local","ask"]': 'ask',
        'not-a-key': 'off',
        '["local"]': 'off',
        '["local","bad"]': 'sometimes',
      },
      deviceId: '4b0c7f9e-2d1a-4c51-9a3e-0f6d2b8e7a11',
      mode: 'off',
    }),
  )
  expect(await new UserDeviceStore(dir).read()).toEqual({
    agents: { '["local","work"]': 'off', '["box","default"]': 'always' },
    deviceId: '4b0c7f9e-2d1a-4c51-9a3e-0f6d2b8e7a11',
  })
  // The key format is main's userDeviceAgentKey.
  expect(userDeviceAgentKey({ connection: null, profile: 'work' })).toBe('["local","work"]')
  expect(userDeviceAgentKey({ connection: 'box', profile: '' })).toBe('["box","default"]')
})

test('a missing or broken file is a fresh install: a device id is minted once and saved', async () => {
  for (const dir of [userData(), userData('{not json'), userData('{"deviceId":"UPPER-not-allowed"}')]) {
    const store = new UserDeviceStore(dir)
    const first = await store.read()
    expect(first.agents).toEqual({})
    expect(first.deviceId).toMatch(/^[a-z0-9-]{8,64}$/)
    expect((await store.read()).deviceId).toBe(first.deviceId)
    expect((await new UserDeviceStore(dir).read()).deviceId).toBe(first.deviceId)
    expect(saved(dir)['deviceId']).toBe(first.deviceId)
  }
})

test("saving the agents keeps the device id and the keys this build does not know (main's old `mode`)", async () => {
  const dir = userData(JSON.stringify({ deviceId: 'abcdef12-3456', mode: 'off', later: { x: 1 } }))
  const store = new UserDeviceStore(dir)
  await store.read()
  await store.saveAgents({ '["local","work"]': 'off' })
  expect(saved(dir)).toEqual({
    agents: { '["local","work"]': 'off' },
    deviceId: 'abcdef12-3456',
    mode: 'off',
    later: { x: 1 },
  })
})

const host = (more: Partial<DescriptorHost>): DescriptorHost => ({
  platform: 'linux',
  arch: 'x64',
  hostname: 'box',
  username: 'me',
  home: '/home/me',
  tmpdir: '/tmp',
  release: '6.6.0',
  version: '#1 SMP',
  env: {},
  appVersion: '1.0.0',
  toolsDirs: [],
  isFile: () => false,
  readdir: () => [],
  readText: () => {
    throw new Error('no file')
  },
  run: () => {
    throw new Error('no program')
  },
  findOnPath: () => null,
  ...more,
})

test('Linux: os-release names the system; bash is required, never sh', () => {
  const facts = detectDeviceFacts(
    host({
      isFile: file => file === '/usr/bin/bash',
      readText: () => 'NAME="Ubuntu"\nPRETTY_NAME="Ubuntu 24.04.1 LTS"\n',
    }),
    'dev-1',
  )
  expect(facts.shell).toBe('/usr/bin/bash')
  expect(facts.descriptor).toMatchObject({
    os: 'linux',
    os_version: 'Ubuntu 24.04.1 LTS',
    shell: '/usr/bin/bash',
    shell_available: true,
    cwd: '/home/me',
    temp_dir: '/tmp',
    computer_use: false,
    device_id: 'dev-1',
  })
  const bare = detectDeviceFacts(host({}), 'dev-1')
  expect(bare.shell).toBeNull()
  expect(bare.descriptor).toMatchObject({
    shell: 'bash (not installed)',
    shell_available: false,
    os_version: 'Linux 6.6.0',
  })
})

test('macOS: sw_vers names the version, Darwin when it cannot be run', () => {
  const named = detectDeviceFacts(host({ platform: 'darwin', run: () => '15.2\n' }), 'd')
  expect(named.descriptor.os_version).toBe('macOS 15.2')
  expect(detectDeviceFacts(host({ platform: 'darwin', release: '24.2.0' }), 'd').descriptor.os_version).toBe(
    'macOS (Darwin 24.2.0)',
  )
})

test("Windows: build 22000 and later is 11; Git Bash beside Git, never System32's bash; paths in Git Bash form", () => {
  const programFilesBash = win32.join('C:\\Program Files', 'Git', 'bin', 'bash.exe')
  const facts = detectDeviceFacts(
    host({
      platform: 'win32',
      release: '10.0.22631',
      version: 'Windows 10 Pro',
      home: 'C:\\Users\\me',
      tmpdir: 'C:\\Users\\me\\AppData\\Local\\Temp',
      env: { LOCALAPPDATA: 'C:\\Users\\me\\AppData\\Local' },
      isFile: file => file === programFilesBash || file === 'C:\\Windows\\System32\\bash.exe',
      findOnPath: command => (command === 'bash' ? 'C:\\Windows\\System32\\bash.exe' : null),
    }),
    'd',
  )
  expect(facts.shell).toBe(programFilesBash)
  expect(facts.descriptor).toMatchObject({
    os: 'windows',
    os_version: 'Windows 11 Pro (build 10.0.22631)',
    cwd: '/c/Users/me',
    temp_dir: '/c/Users/me/AppData/Local/Temp',
  })
  const none = detectDeviceFacts(
    host({ platform: 'win32', release: '10.0.19045', version: 'Windows 10 Home' }),
    'd',
  )
  expect(none.descriptor).toMatchObject({
    shell: 'Git Bash (not installed)',
    shell_available: false,
    os_version: 'Windows 10 Home (build 10.0.19045)',
  })
  expect(shellPath('D:\\', 'win32')).toBe('/d')
  expect(shellPath('\\\\server\\share', 'win32')).toBe('//server/share')
})

test('the newest Hermes-installed cua-driver wins over one on PATH', () => {
  const facts = detectDeviceFacts(
    host({
      toolsDirs: ['/h/tools'],
      readdir: () => ['cua-driver-0.9.2', 'cua-driver-0.10.0', 'git-2.4'],
      isFile: file => file.endsWith('/cua-driver') || file === '/bin/bash',
      findOnPath: command => (command === 'cua-driver' ? '/usr/local/bin/cua-driver' : null),
    }),
    'd',
  )
  expect(facts.cuaDriver).toBe('/h/tools/cua-driver-0.10.0/cua-driver')
  expect(facts.descriptor.computer_use).toBe(true)
})

test('a declaration names the Off agents of that connection only; findOnPath honours PATHEXT', () => {
  const state = {
    agents: { '["box","b"]': 'off', '["box","a"]': 'off', '["local","c"]': 'off', '["box","z"]': 'always' },
    descriptor: detectDeviceFacts(host({}), 'd').descriptor,
  } as const
  expect(userDeviceDeclaration(state, 'box')).toMatchObject({
    mode: 'ask',
    off_profiles: ['a', 'b'],
    connection_id: 'box',
  })
  expect(userDeviceDeclaration(state, null)).toMatchObject({ off_profiles: ['c'], connection_id: 'local' })
  const dir = join(root, 'bin')
  expect(findOnPath('tool', { Path: `${dir};C:\\x` }, true, file => file === join(dir, 'tool.CMD'))).toBe(
    join(dir, 'tool.CMD'),
  )
})

test("a removed connection's agents lose their settings, saved, and every window hears it", async () => {
  const dir = userData()
  const pushed: unknown[] = []
  const devices = await UserDevices.open({
    userData: dir,
    hermesHome: join(dir, 'home'),
    appVersion: '1.0.0',
    platform: 'linux',
    env: {},
    broadcast: state => pushed.push(state.agents),
    log: {
      debug: () => undefined,
      info: () => undefined,
      warn: () => undefined,
      error: () => undefined,
      flush: () => undefined,
    },
    host: toolsDirs => host({ toolsDirs, isFile: file => file === '/bin/bash' }),
  })
  await devices.setMode({ connection: 'box', profile: 'work' }, 'off')
  await devices.setMode({ connection: null, profile: 'work' }, 'always')
  await devices.forgetConnection('box')
  expect(devices.state().agents).toEqual({ '["local","work"]': 'always' })
  expect(saved(dir)['agents']).toEqual({ '["local","work"]': 'always' })
  expect(pushed.at(-1)).toEqual({ '["local","work"]': 'always' })
  // Nothing saved for a connection with no settings: no write, no push.
  const pushes = pushed.length
  await devices.forgetConnection('never-saved')
  expect(pushed.length).toBe(pushes)
})

test('a command or its stdin is not held to the consent card cap: a large file write passes the channel', () => {
  const big = 'x'.repeat(3_000_000)
  const params = {
    device_id: 'dev-1',
    exec_id: 'e',
    command: `cat > f <<'EOF'\n${big}\nEOF`,
    grant: 'g',
    stdin: big,
  }
  expect(channels['userDevice.exec'].params.parse({ connection: null, session: 's', params }).ok).toBe(true)
})
