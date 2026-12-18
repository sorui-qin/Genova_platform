export class CommandNotSent extends Error {}

export function definiteRejection(error: any) {
  const status = error?.response?.status
  return status >= 400 && status < 500 && status !== 408
}

export async function checkTurnReceipt(id: string, lookup: (id: string) => Promise<{client_request_id: string} | null>) {
  const turn = await lookup(id)
  if (turn === null) return 'absent'
  if (turn?.client_request_id !== id) throw new Error('REQUEST_CONFLICT')
  return 'recorded'
}

// One invocation per explicit action. A lost response may only trigger a read.
export async function runSessionCommand<T>(
  pending: Map<string, string>, key: string, newId: () => string,
  post: (id: string) => Promise<T>, lookup: (id: string) => Promise<T | null>,
) {
  const previous = pending.get(key)
  if (previous) {
    const recorded = await lookup(previous)
    if (recorded === undefined) throw new Error('REQUEST_CONFLICT')
    if (recorded !== null) {
      pending.delete(key)
      return recorded
    }
  }
  const id = previous ?? newId()
  pending.set(key, id)
  try {
    const result = await post(id)
    if (result == null) throw new Error('REQUEST_CONFLICT')
    pending.delete(key)
    return result
  } catch (error: any) {
    if (error instanceof CommandNotSent || definiteRejection(error)) {
      pending.delete(key)
      throw error
    }
    const recorded = await lookup(id)
    if (!recorded) throw error
    pending.delete(key)
    return recorded
  }
}
