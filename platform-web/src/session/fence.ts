// The actor fence (contract §8.2 client rules; FE §4.2.1): one current actor tag per tab.
//
// - `adopt(tag)`: only the session store calls it, with the tag and the config of the latest bootstrap together.
// - `accept(tag, tagAtSend)`: an authenticated answer is used only when its tag equals the current one.
//   A different tag on an answer sent *by the current actor* means the account changed under this tab: the fence
//   trips (listeners clear every cached answer and re-bootstrap) and the answer is dropped. A different tag on an
//   answer sent *before* the tab learned of a switch is a late answer of the previous account: dropped, counted.
// - While no actor is known (start, or after a trip until the next adopt) every authenticated answer is dropped.
// - `epoch` changes whenever the tag changes (adopt of another tag, trip, clear). `send` notes it when an answer's
//   header is accepted and checks it again after the body is read: a body that arrives after a switch is dropped
//   even though its header was accepted before it (A → B → A counts as a change too).
type Listener = (event: 'tripped' | 'adopted', tag: string | null) => void

class ActorFence {
  private tag: string | null = null
  private listeners = new Set<Listener>()
  dropped = 0
  epoch = 0

  current(): string | null {
    return this.tag
  }

  adopt(tag: string): void {
    if (tag !== this.tag) this.epoch += 1
    this.tag = tag
    this.emit('adopted', tag)
  }

  accept(tag: string, tagAtSend: string | null): boolean {
    if (this.tag !== null && tag === this.tag) return true
    this.dropped += 1
    if (this.tag !== null && tagAtSend === this.tag) {
      this.tag = null
      this.epoch += 1
      this.emit('tripped', tag)
    }
    return false
  }

  /** Sign-out and tests: forget the actor; nothing authenticated is accepted until the next adopt. */
  clear(): void {
    if (this.tag !== null) this.epoch += 1
    this.tag = null
  }

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  private emit(event: 'tripped' | 'adopted', tag: string | null): void {
    for (const l of [...this.listeners]) l(event, tag)
  }
}

export const actorFence = new ActorFence()
export type { ActorFence }
