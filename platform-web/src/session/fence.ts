// The actor fence (contract §8.2 client rules; FE §4.2.1): one current actor tag per tab.
//
// - `adopt(tag)`: only the session store calls it, with the tag and the config of the latest bootstrap together.
// - `send` notes `epoch` when it sends. Any change of the tag since then (A → B, A → B → A, a trip, sign-out) makes
//   the answer a late answer of an earlier actor: `send` drops it, whatever it carries (a tagged 200, or a 401 or
//   network error without a tag), when the header arrives and again after the body is read.
// - `accept(tag)`: only for an answer sent under the current epoch. It is used only when its tag equals the current
//   one. A different tag means the account changed under this tab: the fence trips (listeners clear every cached
//   answer and re-bootstrap) and the answer is dropped.
// - While no actor is known (start, or after a trip until the next adopt) every authenticated answer is dropped.
// - `epoch` changes whenever the tag changes (adopt of another tag, trip, clear).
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

  accept(tag: string): boolean {
    if (this.tag !== null && tag === this.tag) return true
    this.dropped += 1
    if (this.tag !== null) {
      this.tag = null
      this.epoch += 1
      this.emit('tripped', tag)
    }
    return false
  }

  /** A late answer of an earlier actor (noted by `send`): dropped, counted, nothing else. */
  late(): void {
    this.dropped += 1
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
