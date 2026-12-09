// Owner review of f92591c4: ordinary requests have no option that reports or adopts an actor tag.
import { send, type OperationLike } from '@platform/web'

declare const op: OperationLike
// @ts-expect-error onActor is not a request option
void send(op, { onActor: (_tag: string) => {} })
void send(op, { background: true })
