// Derive the "next to run" node state from the live graph.
//
// A node is next when the execution is running, the node has not started,
// and every incoming parent has finished successfully (or was skipped).
export function isNextNode({ id, status, edges, nodeStatuses, running }) {
  if (!running || status || !Array.isArray(edges)) return false
  const incoming = edges.filter((edge) => edge.target === id)
  if (!incoming.length) return false
  return incoming.every((edge) => {
    const source = nodeStatuses?.[edge.source]
    return source === 'success' || source === 'skipped'
  })
}
