/** Pure display helpers for the connector version management UI. */

export const TERMINAL_UPGRADE_STATUSES = new Set(['completed', 'failed', 'rolled_back', 'cancelled'])

export function formatDate(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  return date.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' })
}

export function formatDateTime(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  return date.toLocaleString()
}

export function releaseStatusLabel(release) {
  if (!release) return ''
  if (release.is_yanked) return 'Yanked'
  if (release.is_end_of_life) return 'End of life'
  if (release.is_deprecated) return 'Deprecated'
  return 'Active'
}

export function statusTone(release) {
  if (!release) return 'neutral'
  if (release.is_yanked || release.is_end_of_life) return 'danger'
  if (release.is_deprecated) return 'warning'
  return 'success'
}

export function stepIcon(status) {
  if (status === 'completed') return '✓'
  if (status === 'failed') return '✕'
  if (status === 'running') return '●'
  if (status === 'skipped') return '–'
  return '○'
}

export function compareSemver(left, right) {
  const a = String(left || '').split('.').map((value) => Number.parseInt(value, 10) || 0)
  const b = String(right || '').split('.').map((value) => Number.parseInt(value, 10) || 0)
  for (let i = 0; i < 3; i += 1) {
    const diff = (a[i] || 0) - (b[i] || 0)
    if (diff !== 0) return diff
  }
  return 0
}
