// Shared node handle resolution used by both Canvas node rendering and
// graph operations (e.g. insertNodeOnEdge, auto-connect).

export function getNodeInputHandles(type, meta) {
  return meta?.input_handles?.length ? meta.input_handles : ['main']
}

export function getNodeOutputHandles(type, meta, params = {}) {
  if (type === 'loop' || type === 'loop_over_items') {
    return ['done', 'loop']
  }
  if (type === 'if_condition' || type === 'if') {
    return meta?.output_handles?.length ? meta.output_handles : ['true', 'false']
  }
  if (type === 'switch') {
    if (Array.isArray(params?.rules) && params.rules.length > 0) {
      return [
        ...params.rules.map((r, i) =>
          r.rename_output && r.output_name ? r.output_name : (r.output || `route_${i}`)
        ),
        ...(params.options?.fallbackOutput ? ['fallback'] : []),
      ]
    }
    return meta?.output_handles?.length ? meta.output_handles : ['route_0', 'route_1', 'route_2', 'default']
  }
  return meta?.output_handles?.length ? meta.output_handles : ['main']
}
