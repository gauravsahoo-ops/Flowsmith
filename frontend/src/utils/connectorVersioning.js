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

/**
 * Collapse per-workspace update notifications into one entry per connector
 * release so the shell toast never repeats the same connector name for
 * multiple workspaces.
 */
export function groupConnectorUpdates(items) {
  const source = Array.isArray(items) ? items : []
  const groups = new Map()
  for (const item of source) {
    if (!item || !item.connector_key) continue
    if (!item.user_update_available || item.update_deferred) continue
    const target = item.latest_active_version || item.latest_version || ''
    if (!target) continue
    const current = item.effective_user_version || item.current_version || ''
    const key = `${item.connector_key}@${target}`
    let group = groups.get(key)
    if (!group) {
      group = {
        key,
        connector_key: item.connector_key,
        connector_name: String(item.connector_key).replaceAll('_', ' '),
        target_version: target,
        current_versions: [],
        workspace_ids: [],
        workspace_names: [],
        items: [],
      }
      groups.set(key, group)
    }
    group.items.push(item)
    if (current && !group.current_versions.includes(current)) {
      group.current_versions.push(current)
    }
    if (item.workspace_id && !group.workspace_ids.includes(item.workspace_id)) {
      group.workspace_ids.push(item.workspace_id)
    }
    if (item.workspace_name && !group.workspace_names.includes(item.workspace_name)) {
      group.workspace_names.push(item.workspace_name)
    }
  }
  return Array.from(groups.values())
    .map((group) => ({
      ...group,
      current_versions: [...group.current_versions].sort(compareSemver),
      workspace_count: group.items.length,
      workspace_label:
        group.items.length === 1
          ? group.items[0].workspace_name || ''
          : `${group.items.length} workspaces`,
    }))
    .sort((a, b) => a.connector_name.localeCompare(b.connector_name))
}

export function formatUpdateRange(group) {
  if (!group) return ''
  const versions = Array.isArray(group.current_versions) ? group.current_versions : []
  const from = versions.length > 2
    ? `${versions.slice(0, 2).map((version) => `v${version}`).join(', ')} +${versions.length - 2}`
    : versions.map((version) => `v${version}`).join(', ')
  return from ? `${from} → v${group.target_version}` : `v${group.target_version}`
}
