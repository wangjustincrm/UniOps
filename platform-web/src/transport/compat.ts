// Compatibility epoch (contract §8.6): the generated client's epoch vs `X-Api-Compat` of each answer. Another
// value marks the service skewed: a sticky "out of date, reload" notice; an answer without the header (a proxy
// answer) never changes the state. No automatic reload.
type Listener = () => void

class CompatState {
  private expected: number | null = null
  private skewed = false
  private listeners = new Set<Listener>()

  configure(epoch: number): void {
    this.expected = epoch
  }

  observe(header: string | null): void {
    if (header === null || this.expected === null) return
    if (Number(header) !== this.expected && !this.skewed) {
      this.skewed = true
      for (const l of [...this.listeners]) l()
    }
  }

  isSkewed = (): boolean => this.skewed

  subscribe = (l: Listener): (() => void) => {
    this.listeners.add(l)
    return () => this.listeners.delete(l)
  }
}

export const compatState = new CompatState()
