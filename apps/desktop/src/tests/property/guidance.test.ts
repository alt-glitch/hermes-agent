import { expect, test } from 'bun:test'
import {
  lifetimeChange,
  LIFETIME_KEY,
  SHOWN_KEY,
  guidanceChoice,
  explicitGuidance,
} from '../../settings/guidance'

test('a fresh install starts the timer without overriding either agent setting', () => {
  expect(lifetimeChange({}, 100)).toEqual({ [LIFETIME_KEY]: '{"startedAt":100,"autoDisabled":false}' })
  expect(explicitGuidance()).toEqual({})
  expect(explicitGuidance('bad', 'false')).toEqual({ 'display.in_app_tours': false })
  expect(explicitGuidance('true', 'false')).toEqual({
    'display.in_app_tips': true,
    'display.in_app_tours': false,
  })
})

test('the oldest valid tip sets a single 30-day cutoff even across a manual re-enable', () => {
  const at = 50 + 30 * 86_400_000
  const older = { [SHOWN_KEY]: '{"bad":-4,"later":100,"first":50}' }
  const started = lifetimeChange(older, at - 1)
  expect(started).toEqual({ [LIFETIME_KEY]: '{"startedAt":50,"autoDisabled":false}' })
  expect(lifetimeChange({ ...started }, at - 1)).toBeUndefined()
  const expired = lifetimeChange({ ...started }, at)
  expect(expired).toEqual({
    ...guidanceChoice(false),
    [LIFETIME_KEY]: '{"startedAt":50,"autoDisabled":true}',
  })
  expect(lifetimeChange({ ...expired, ...guidanceChoice(true) }, at * 2)).toBeUndefined()
})
