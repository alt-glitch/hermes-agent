import { expect, test } from 'bun:test'
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { DEFAULT_PROFILE, s, type CloudTransferStatus } from '@hermes/desktop-ipc'

import { CloudTransfer } from '../../main/connections/transfer.ts'

test('cloud transfer validates the team, resumes an interrupted upload and can undo a partial restore', async () => {
  const root = mkdtempSync(join(tmpdir(), 'hermes-private-'))
  const accountId = 'user:team'
  const machineId = 'fixture'
  const archive = 'hermes-transfer-2026-01-01-000000-0123456789abcdef.zip'
  const source = join(root, 'backups', archive)
  mkdirSync(join(root, 'backups'))
  const bytes = Buffer.alloc(8 * 1024 * 1024 + 1024, 0x43)
  writeFileSync(source, bytes)
  const posted: string[] = []
  let received = 0
  let reconnect = true
  let undo = false
  const portal = Bun.serve({
    hostname: '127.0.0.1',
    port: 0,
    async fetch(request) {
      if (request.headers.get('Authorization') !== 'Bearer machine-only')
        return new Response(null, { status: 403 })
      const path = new URL(request.url).pathname
      const value: unknown = request.method === 'POST' ? await request.json() : {}
      if (!s.isRecord(value)) return new Response(null, { status: 400 })
      posted.push(path)
      switch (path) {
        case '/api/status':
          return Response.json({ import_keep_host: 1 })
        case '/api/ops/transfer/chunk': {
          if (value['offset'] !== received) return new Response(null, { status: 400 })
          if (reconnect && received > 0) {
            reconnect = false
            received = 0
            return Response.json({ detail: { code: 'offset_gap', received } }, { status: 409 })
          }
          const part = value['data']
          if (typeof part !== 'string') return new Response(null, { status: 400 })
          const decoded = Buffer.from(part, 'base64')
          if (!decoded.equals(bytes.subarray(received, received + decoded.length)))
            return new Response(null, { status: 400 })
          received += decoded.length
          return Response.json({ received, upload_id: 'fixture-upload' })
        }
        case '/api/ops/transfer/restore':
          if (value['upload_id'] !== 'fixture-upload' || value['size'] !== bytes.length)
            return new Response(null, { status: 400 })
          return Response.json({ name: 'import' })
        case '/api/ops/import':
          if (
            value['archive'] !== 'private-undo-point' ||
            value['keep_host'] !== true ||
            value['force'] !== true
          )
            return new Response(null, { status: 400 })
          undo = true
          return Response.json({ name: 'import' })
        case '/api/actions/import/status':
          return Response.json({
            running: false,
            exit_code: undo ? 0 : 1,
            undo_archive: 'private-undo-point',
          })
        default:
          return new Response(null, { status: 404 })
      }
    },
  })
  try {
    const url = `http://127.0.0.1:${portal.port}`
    const access = {
      signal: new AbortController().signal,
      signedIn: () => true,
      discover: async () => () => ({
        ok: true as const,
        accountId,
        team: 'Team',
        machines: [{ id: machineId, name: 'test', status: 'RUNNING', sleeping: false, url }],
      }),
      bearer: async (host: string, id: string | null, account?: string | null) => {
        if (host !== url || id !== machineId || account !== accountId) throw new Error('Wrong target')
        return 'machine-only'
      },
    }
    const transfer = new CloudTransfer()
    const command = {
      kind: 'start',
      accountId,
      machineId,
      archive,
      profile: DEFAULT_PROFILE,
      confirmed: true,
    } as const
    const complete = async (id = accountId): Promise<CloudTransferStatus> => {
      const state = transfer.action(access, root, { kind: 'status', accountId: id }, true)
      if (!['uploading', 'restoring', 'undoing'].includes(state.phase)) return state
      await delay(30)
      return complete(id)
    }
    expect(transfer.action(access, root, command, false).phase).toBe('failed')
    transfer.action(access, root, { ...command, accountId: 'wrong' }, true)
    expect((await complete('wrong')).phase).toBe('failed')
    expect(posted).toEqual([])
    const linked = 'hermes-transfer-2026-01-01-000000-0123456789abcdee.zip'
    symlinkSync(source, join(root, 'backups', linked))
    transfer.action(access, root, { ...command, archive: linked }, true)
    expect((await complete()).phase).toBe('failed')
    expect(posted).toEqual(['/api/status'])
    transfer.action(access, root, command, true)
    transfer.action(access, root, { kind: 'cancel', machineId, accountId }, true)
    expect((await complete()).phase).toBe('idle')
    transfer.action(access, root, command, true)
    const failed = await complete()
    expect(failed).toMatchObject({ phase: 'failed', undoable: true, fraction: 1 })
    expect(received).toBe(bytes.length)
    expect(JSON.stringify(failed)).not.toContain('private-undo-point')
    expect(JSON.stringify(failed)).not.toContain('machine-only')
    expect(
      transfer.action(access, root, { kind: 'undo', machineId, accountId: 'wrong', confirmed: true }, true)
        .phase,
    ).toBe('failed')
    transfer.action(access, root, { kind: 'undo', machineId, accountId, confirmed: true }, true)
    expect(await complete()).toMatchObject({ phase: 'undone', undoable: false })
    expect(undo).toBe(true)
  } finally {
    await portal.stop(true)
    rmSync(root, { recursive: true, force: true })
  }
}, 20_000)
