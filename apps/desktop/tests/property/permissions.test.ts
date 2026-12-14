/**
 * What the app's own pages may use, as `main` decides it (media-capture-permission.ts and its
 * tests). Bug classes from main's history: video capture denied before the OS was asked
 * (47cb4ea1fe); the native fullscreen button of a <video> dead because the request handler denied
 * `fullscreen` and the check handler `automatic-fullscreen` (360c1ee836, dae4cacbcb); voice input
 * denied on Windows, whose requests carry no media types (51c68d4ab1).
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { pagePermission } from '../../main/permissions.ts'

test('capture: microphone and camera, and a request that does not say which', () => {
  expect(pagePermission('media', ['audio'])).toBe(true)
  expect(pagePermission('media', ['video'])).toBe(true)
  expect(pagePermission('media', ['audio', 'video'])).toBe(true)
  expect(pagePermission('media', [])).toBe(true)
  expect(pagePermission('media')).toBe(true)
  expect(pagePermission('audioCapture')).toBe(true)
  expect(pagePermission('videoCapture')).toBe(true)
})

test('fullscreen through both handlers', () => {
  expect(pagePermission('fullscreen')).toBe(true)
  expect(pagePermission('automatic-fullscreen')).toBe(true)
})

test('nothing else: a media request for anything but audio or video, and every other permission', () => {
  const granted = new Set([
    'media',
    'notifications',
    'clipboard-read',
    'clipboard-sanitized-write',
    'fullscreen',
    'automatic-fullscreen',
    'audioCapture',
    'videoCapture',
  ])
  fc.assert(
    fc.property(fc.string(), permission => {
      expect(pagePermission(permission, ['audio'])).toBe(granted.has(permission))
    }),
    { numRuns: 1000 },
  )
  for (const permission of [
    'geolocation',
    'midi',
    'midiSysex',
    'pointerLock',
    'openExternal',
    'hid',
    'serial',
    'usb',
  ])
    expect(pagePermission(permission)).toBe(false)
  fc.assert(
    fc.property(
      fc.array(
        fc.string().filter(t => t !== 'audio' && t !== 'video'),
        { minLength: 1 },
      ),
      types => {
        expect(pagePermission('media', types)).toBe(false)
      },
    ),
  )
})
