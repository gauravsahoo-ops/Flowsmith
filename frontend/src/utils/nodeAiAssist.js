// Pure helpers for the node-level AI assist panel. Kept separate from the
// component so fast-refresh and unit tests can use them directly.

export function mergeMappingParameters(parameters, mapping) {
  const current = parameters && typeof parameters === 'object' ? parameters : {}
  const fields = current.fields
  if (fields && typeof fields === 'object' && !Array.isArray(fields)) {
    return { ...current, fields: { ...fields, ...mapping } }
  }
  return { ...current, ...mapping }
}

export function mergeSuggestedParameters(parameters, suggested) {
  return {
    ...(parameters && typeof parameters === 'object' ? parameters : {}),
    ...(suggested && typeof suggested === 'object' ? suggested : {}),
  }
}

export function formatPreviewValue(value) {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

export function hasMappingTargets(parameters) {
  const params = parameters && typeof parameters === 'object' ? parameters : {}
  const fields = params.fields
  if (fields && typeof fields === 'object' && !Array.isArray(fields)) {
    return Object.keys(fields).length > 0
  }
  return Object.keys(params).length > 0
}
