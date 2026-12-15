// Edge state mapping for live execution highlighting.
//
// Animation is reserved for `active`, which means data is actually flowing
// from a completed upstream node into a currently running downstream node.
// Every other state is static visual feedback only.

const FAILED_STATUSES = new Set(['failed', 'error'])
const WAITING_STATUSES = new Set(['waiting', 'waiting_approval'])

export function deriveEdgeState({ sourceStatus, targetStatus, running }) {
  if (FAILED_STATUSES.has(sourceStatus) || FAILED_STATUSES.has(targetStatus)) {
    return 'error'
  }
  if (targetStatus === 'skipped') {
    return 'skipped'
  }
  if (WAITING_STATUSES.has(sourceStatus) || WAITING_STATUSES.has(targetStatus)) {
    return 'waiting'
  }

  const sourceSucceeded = sourceStatus === 'success'
  if (running && sourceSucceeded && targetStatus === 'running') {
    return 'active'
  }
  if (running && sourceSucceeded && targetStatus == null) {
    return 'next'
  }
  if (sourceSucceeded && targetStatus === 'success') {
    return 'completed'
  }
  return 'idle'
}
