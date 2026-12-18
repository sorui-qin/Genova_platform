import { readonly, shallowRef } from 'vue'

interface ConfirmationOptions {
  title: string
  message: string
  confirmLabel: string
  destructive?: boolean
}

const current = shallowRef<ConfirmationOptions | null>(null)
let resolve: ((accepted: boolean) => void) | null = null

export const pendingConfirmation = readonly(current)

export function requestConfirmation(options: ConfirmationOptions): Promise<boolean> {
  // Never replace a prompt that the user has not answered yet.
  if (resolve) return Promise.resolve(false)
  return new Promise<boolean>(answer => {
    resolve = answer
    current.value = options
  })
}

export function completeConfirmation(accepted: boolean) {
  const answer = resolve
  resolve = null
  current.value = null
  answer?.(accepted)
}
