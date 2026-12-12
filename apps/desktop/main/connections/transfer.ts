/** Relay a private local backup to an authenticated cloud machine. Only progress crosses IPC. */
import { constants } from 'node:fs'
import { open, realpath } from 'node:fs/promises'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'

import { DEFAULT_PROFILE, s, type CloudTransferStatus, type ParamsOf } from '@hermes/desktop-ipc'
import type { CloudAccess } from './cloud.ts'
import { Refusal } from './registry.ts'

type Access = Pick<CloudAccess, 'signal' | 'signedIn' | 'discover' | 'bearer'>
type Action = ParamsOf<'cloud.transfer'>
type Start = Extract<Action, { kind: 'start' }>
type Machine = Pick<Start, 'machineId' | 'accountId'>
type Gateway = (path: string, payload?: object) => Promise<s.JsonRecord>
const PART = 8 * 1024 * 1024
const EMPTY: CloudTransferStatus = {
  phase: 'idle',
  machineId: '',
  fraction: 0,
  message: null,
  undoable: false,
  messagingOff: [],
  routinesPaused: 0,
  gatewayDown: false,
}

class OffsetGap extends Error {
  constructor(readonly received: number) {
    super('The transfer offset changed.')
  }
}

async function gateway(cloud: Access, target: Machine, signal: AbortSignal): Promise<Gateway> {
  const listing = (await cloud.discover())()
  const machine = listing.machines.find(row => row.id === target.machineId)
  if (listing.accountId !== target.accountId || !machine?.url)
    throw new Refusal('Select a machine in the signed-in team.')
  const url = machine.url
  return async (path, payload) => {
    signal.throwIfAborted()
    const bearer = await cloud.bearer(url, target.machineId, target.accountId)
    const response = await fetch(url + path, {
      method: payload ? 'POST' : 'GET',
      redirect: 'error',
      headers: {
        Authorization: 'Bearer ' + bearer,
        Accept: 'application/json',
        'Content-Type': 'application/json',
      },
      ...(payload ? { body: JSON.stringify(payload) } : {}),
      signal: AbortSignal.any([signal, AbortSignal.timeout(payload ? 300_000 : 20_000)]),
    })
    const value: unknown = await response.json()
    if (!s.isRecord(value)) throw new Refusal('Invalid response from the cloud agent.')
    const detail = value['detail']
    if (response.status === 409 && s.isRecord(detail) && detail['code'] === 'offset_gap') {
      const received = detail['received']
      throw new OffsetGap(typeof received === 'number' && Number.isSafeInteger(received) ? received : -1)
    }
    if (!response.ok) throw new Refusal('Cloud agent refused the request (HTTP ' + response.status + ').')
    return value
  }
}

async function upload(
  root: string,
  action: Start,
  request: Gateway,
  signal: AbortSignal,
  progress: (n: number) => void,
) {
  const base = await realpath(root)
  const home = action.profile === DEFAULT_PROFILE ? base : join(base, 'profiles', action.profile)
  const path = join(home, 'backups', action.archive)
  if ((await realpath(path)) !== path) throw new Refusal('Linked archives cannot be transferred.')
  const file = await open(path, constants.O_RDONLY | constants.O_NOFOLLOW)
  try {
    const start = await file.stat()
    if (!start.isFile() || start.nlink !== 1 || start.size === 0)
      throw new Refusal('Expected a private backup archive.')
    const chunk = Buffer.allocUnsafe(Math.min(PART, start.size))
    let uploadId: string | null = null
    let offset = 0
    let retries = 0
    while (offset < start.size) {
      signal.throwIfAborted()
      // oxlint-disable-next-line no-await-in-loop -- read chunks only after acknowledging the previous offset
      const part = await file.read(chunk, 0, Math.min(chunk.length, start.size - offset), offset)
      if (!part.bytesRead) throw new Refusal('The backup changed during transfer.')
      let received
      try {
        // oxlint-disable-next-line no-await-in-loop -- the target assigns the upload id and confirms each write
        received = await request('/api/ops/transfer/chunk', {
          upload_id: uploadId,
          offset,
          data: chunk.toString('base64', 0, part.bytesRead),
        })
      } catch (error) {
        signal.throwIfAborted()
        if (++retries > 5 || error instanceof Refusal) throw error
        if (error instanceof OffsetGap) {
          if (uploadId && error.received >= 0 && error.received <= offset) offset = error.received
          else {
            offset = 0
            uploadId = null
          }
        }
        // oxlint-disable-next-line no-await-in-loop -- back off before retransmitting
        await delay(retries * 500, undefined, { signal })
        continue
      }
      const id = received['upload_id']
      offset += part.bytesRead
      if (typeof id !== 'string' || !id || (uploadId && id !== uploadId) || received['received'] !== offset)
        throw new Refusal('The cloud agent did not acknowledge the uploaded bytes.')
      uploadId = id
      progress(offset / start.size)
    }
    const end = await file.stat()
    if (
      !uploadId ||
      start.size !== end.size ||
      start.mtimeMs !== end.mtimeMs ||
      start.ctimeMs !== end.ctimeMs
    )
      throw new Refusal('The backup changed during transfer.')
    return { size: start.size, upload_id: uploadId }
  } finally {
    await file.close()
  }
}

/** One in-flight transfer. The UI may leave and resume polling without starting a second restore. */
export class CloudTransfer {
  #owner = ''
  #state = EMPTY
  #cancel: AbortController | null = null
  #undo: string | null = null
  #session: AbortSignal | null = null

  action(cloud: Access, root: string, action: Action, local: boolean): CloudTransferStatus {
    const current =
      this.#owner === action.accountId && this.#session === cloud.signal && !cloud.signal.aborted
    if (action.kind === 'status') return current ? this.#state : EMPTY
    const same = current && this.#state.machineId === action.machineId
    if (action.kind === 'cancel') {
      if (same && this.#state.phase === 'uploading') this.#cancel?.abort()
      return same ? this.#state : EMPTY
    }
    const error = (message: string): CloudTransferStatus => ({
      ...EMPTY,
      phase: 'failed',
      machineId: action.machineId,
      message,
    })
    if (!local) return error('Transfers must start from this computer.')
    if (!cloud.signedIn()) return error('Sign in to Hermes Cloud to transfer an agent.')
    if (this.#cancel) return current ? this.#state : error('A transfer is already running.')
    if (action.kind === 'undo' && !(same && this.#undo)) return error('This transfer cannot be undone.')
    if (action.kind === 'start') this.#undo = null
    this.#owner = action.accountId
    this.#session = cloud.signal
    const cancel = new AbortController()
    this.#cancel = cancel
    this.#state = {
      ...EMPTY,
      phase: action.kind === 'undo' ? 'undoing' : 'uploading',
      machineId: action.machineId,
    }
    const signal = AbortSignal.any([cancel.signal, cloud.signal])
    void this.#run(cloud, root, action, signal)
      .catch(reason => {
        this.#state = signal.aborted
          ? EMPTY
          : {
              ...this.#state,
              phase: 'failed',
              undoable: Boolean(this.#undo),
              message:
                reason instanceof Refusal
                  ? reason.message
                  : 'Could not complete the cloud transfer. Check the connection.',
            }
      })
      .finally(() => {
        this.#cancel = null
      })
    return this.#state
  }

  async #run(
    cloud: Access,
    root: string,
    action: Extract<Action, { kind: 'start' | 'undo' }>,
    signal: AbortSignal,
  ) {
    const request = await gateway(cloud, action, signal)
    let job
    if (action.kind === 'start') {
      const target = await request('/api/status')
      if (!target['import_keep_host'] || target['config_file_tooling'] === false)
        throw new Refusal(
          'This cloud machine cannot receive a transfer. Check its version and configuration.',
        )
      const body = await upload(root, action, request, signal, fraction => {
        this.#state = { ...this.#state, fraction }
      })
      signal.throwIfAborted()
      this.#state = { ...this.#state, phase: 'restoring' }
      job = await request('/api/ops/transfer/restore', body)
    } else {
      job = await request('/api/ops/import', { archive: this.#undo, force: true, keep_host: true })
    }
    const name = typeof job['name'] === 'string' ? job['name'] : 'import'
    if (!/^[A-Za-z0-9_-]+$/.test(name)) throw new Refusal('Unexpected cloud import task.')
    let failures = 0
    for (;;) {
      // oxlint-disable-next-line no-await-in-loop -- poll a single import through a gateway restart
      await delay(1000, undefined, { signal })
      let status
      try {
        // oxlint-disable-next-line no-await-in-loop -- one status request at a time
        status = await request('/api/actions/' + name + '/status?lines=40')
        failures = 0
      } catch (error) {
        if (++failures > 10 || signal.aborted) throw error
        continue
      }
      const undo = status['undo_archive']
      if (action.kind === 'start' && typeof undo === 'string' && undo) this.#undo = undo
      if (status['running'] === true) continue
      if (status['running'] !== false || status['exit_code'] !== 0)
        throw new Refusal('The restore did not finish successfully.')
      if (action.kind === 'undo') this.#undo = null
      else if (!this.#undo) throw new Refusal('The cloud machine did not report an undo archive.')
      const bots = status['messaging_off']
      const paused = status['routines_paused']
      this.#state = {
        ...this.#state,
        phase: action.kind === 'undo' ? 'undone' : 'complete',
        undoable: Boolean(this.#undo),
        gatewayDown: Boolean(status['gateway_down']),
        messagingOff: Array.isArray(bots) ? bots.filter((bot): bot is string => typeof bot === 'string') : [],
        routinesPaused: typeof paused === 'number' && Number.isSafeInteger(paused) ? paused : 0,
      }
      return
    }
  }
}
