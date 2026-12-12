import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { backendEnv, LaunchError, parseLaunch } from '../../src/launch'

test('the session receives the iteration policy, including zero and negative overrides', () => {
  fc.assert(
    fc.property(fc.integer(), turns => {
      const launch = parseLaunch({ HERMES_TUI_MAX_TURNS: String(turns) }, [], '/work', '1')
      expect(launch.creation.max_turns).toBe(turns)
    }),
  )
  expect(parseLaunch({}, [], '/work', '1').creation).toEqual({})
  expect(() => parseLaunch({ HERMES_TUI_MAX_TURNS: '2.5' }, [], '/work', '1')).toThrow(LaunchError)
})

test('tool selection and approval flags remain scoped to new sessions in this UI', () => {
  const env = {
    HERMES_TUI_YOLO: '1',
    HERMES_TUI_IGNORE_RULES: '1',
    HERMES_TUI_CHECKPOINTS: '1',
    HERMES_TUI_ACCEPT_HOOKS: '1',
    HERMES_TUI_PASS_SESSION_ID: '1',
    HERMES_TUI_MAX_TURNS: '0',
    HERMES_TUI_TOOLSETS: 'web, file',
    HERMES_TUI_SKILLS: 'one,two,one',
  }
  const launch = parseLaunch(env, [], '/work', '1')
  expect(launch.creation).toEqual({
    yolo: true,
    ignore_rules: true,
    checkpoints: true,
    accept_hooks: true,
    pass_session_id: true,
    max_turns: 0,
    toolsets: ['web', 'file'],
    skills: ['one', 'two'],
  })
  expect(backendEnv(env, launch)).toEqual({ HERMES_HOME: launch.home })
})

test('a launch model or provider seeds new chats without becoming backend preferences', () => {
  for (const [model, provider] of [
    ['vendor/model:beta', 'custom:one'],
    ['other', ''],
    ['', 'custom:one'],
  ] as const) {
    const env = { HERMES_MODEL: model, HERMES_TUI_PROVIDER: provider, HERMES_INFERENCE_MODEL: model }
    const launch = parseLaunch(env, [], '/work', '1')
    expect(launch.creation).toEqual({ model: { model, provider } })
    expect(backendEnv(env, launch)).toEqual({ HERMES_HOME: launch.home })
  }
  expect(parseLaunch({ HERMES_INFERENCE_MODEL: 'fallback' }, [], '/work', '1').creation.model).toEqual({
    model: 'fallback',
    provider: '',
  })
  expect(parseLaunch({ HERMES_INFERENCE_PROVIDER: 'unrelated' }, [], '/work', '1').creation).toEqual({})
})
