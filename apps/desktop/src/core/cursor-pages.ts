/** Fetch the next page only when requested. Each read owns a tentative set
 * of visited cursors so a failed append can retry from its last good page. */
export async function* cursorPages<Key extends string | number, Page>(
  read: (cursor: Key | null) => Promise<Page>,
  next: (page: Page) => Key | null,
  options: { before?: Key | null; visited?: Set<Key>; signal?: AbortSignal } = {},
): AsyncGenerator<Page> {
  const { visited = new Set<Key>(), signal } = options
  let cursor = options.before ?? null
  do {
    signal?.throwIfAborted()
    if (cursor !== null) visited.add(cursor)
    // oxlint-disable-next-line no-await-in-loop -- only this response can name the next page
    const page = await read(cursor)
    signal?.throwIfAborted()
    cursor = next(page)
    if (cursor !== null && visited.has(cursor)) throw new Error('Repeated history cursor')
    yield page
  } while (cursor !== null)
}
