import { fuzzyScore } from './fuzzy'

/**
 * Rank catalog nodes for the palette search.
 *
 * Name exact/prefix/substring matches get a large boost so the obvious result
 * (e.g. "sales" -> Salesforce) is first; fuzzy description/operation matches
 * follow in score order.
 */
export function rankNodeSearch(query, nodes, searchText) {
  const q = String(query || '').trim().toLowerCase()
  if (!q) return []
  const scored = []
  for (const node of nodes) {
    if (node.type === 'loop') continue
    const raw = fuzzyScore(q, searchText.get(node.type) || '')
    if (raw < 0) continue
    const name = (node.display_name || '').toLowerCase()
    const boost =
      name === q ? 10000
        : name.startsWith(q) ? 5000
          : name.includes(q) ? 2000
            : 0
    scored.push([raw + boost, node])
  }
  scored.sort((a, b) => (
    b[0] - a[0] ||
    (a[1].display_name || '').localeCompare(b[1].display_name || '')
  ))
  return scored.map(([, node]) => node)
}
