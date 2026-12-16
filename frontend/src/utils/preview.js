// Helpers for the execution API's bounded preview payloads.
//
// The API deliberately returns only the first 50 items of large lists and
// appends a metadata object:
//   { _truncated: true, _total_count: 282, _omitted: 232, _note: ... }
// That marker is transport metadata, not a node record. Rendering it makes a
// 282-record output look like it contains 51 records.

export function isTruncationMarker(value) {
  return Boolean(
    value
    && typeof value === 'object'
    && !Array.isArray(value)
    && value._truncated === true
    && (value._total_count != null || value._omitted != null)
  )
}

export function stripPreviewMarkers(value) {
  if (Array.isArray(value)) {
    return value
      .filter((item) => !isTruncationMarker(item))
      .map(stripPreviewMarkers)
  }
  if (value && typeof value === 'object') {
    const out = {}
    for (const [key, child] of Object.entries(value)) {
      out[key] = stripPreviewMarkers(child)
    }
    return out
  }
  return value
}

export function findPreviewTruncation(value) {
  // Preview payloads are small; this budget is a safety net so a caller can
  // never freeze the UI by accidentally passing a multi-MB full output.
  const seen = new Set()
  let budget = 5000
  function walk(node) {
    if (node == null || typeof node !== 'object') return null
    if (seen.has(node)) return null
    seen.add(node)
    if (--budget < 0) return null
    if (Array.isArray(node)) {
      const marker = node.find(isTruncationMarker)
      if (marker) {
        return {
          returned: node.length - 1,
          total: Number(marker._total_count) || node.length - 1,
        }
      }
      for (const item of node) {
        const found = walk(item)
        if (found) return found
      }
      return null
    }
    for (const child of Object.values(node)) {
      const found = walk(child)
      if (found) return found
    }
    return null
  }
  return walk(value)
}
