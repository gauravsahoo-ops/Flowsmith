// Tiny fetch wrapper: attaches the JWT, unwraps the {data, meta}
// envelope, and redirects to login on 401.

const TOKEN_KEY = 'mat_token'
const DEFAULT_TIMEOUT_MS = 60000

export function getToken() {
  if (typeof localStorage === 'undefined') return null
  return localStorage.getItem(TOKEN_KEY)
}

export function setToken(token) {
  if (typeof localStorage === 'undefined') return
  if (token) localStorage.setItem(TOKEN_KEY, token)
  else localStorage.removeItem(TOKEN_KEY)
}

function parseStructuredDetail(detail) {
  if (typeof detail !== 'string') return null
  const trimmed = detail.trim()
  if (!trimmed.startsWith('{') || !trimmed.endsWith('}')) return null
  try {
    const parsed = JSON.parse(trimmed)
    return parsed && typeof parsed === 'object' ? parsed : null
  } catch {
    return null
  }
}

function formatErrorDetail(detail) {
  if (typeof detail === 'string') {
    const structured = parseStructuredDetail(detail)
    return structured ? formatErrorDetail(structured) : detail
  }
  if (Array.isArray(detail)) {
    return detail.map((d) => d.message || d.msg || JSON.stringify(d)).join('; ')
  }
  if (detail && typeof detail === 'object') {
    if (detail.error === 'rate_limit_exceeded') {
      const seconds = Number(detail.retry_after)
      return Number.isFinite(seconds) && seconds > 0
        ? `Too many requests. Please try again in ${Math.ceil(seconds)}s.`
        : 'Too many requests. Please try again shortly.'
    }
    return detail.message || detail.detail || detail.msg || JSON.stringify(detail)
  }
  return 'Request failed'
}

export class ApiError extends Error {
  constructor(status, detail) {
    super(formatErrorDetail(detail))
    this.status = status
    this.detail = detail
  }
}

// A 401 can mean two very different things:
//   1. the Flowsmith session/JWT is invalid -> sign the user out;
//   2. a *third-party* credential (HubSpot, Salesforce, an LLM key, …) was
//      rejected while the Flowsmith session is still valid -> keep the user
//      signed in and let the caller surface the error.
// Discovery/test endpoints report (2) with a structured connector error code,
// so match that code instead of relying only on a brittle path allow-list.
const THIRD_PARTY_AUTH_CODES = new Set([
  'CONNECTOR_AUTH_FAILED',
  'CONNECTOR_NOT_CONFIGURED',
])

export function isThirdPartyAuthFailure(path, detail) {
  if (
    path.startsWith('/connectors/salesforce/') ||
    path.startsWith('/connectors/hubspot/') ||
    path.includes('/llm/test-connection') ||
    /^\/credentials\/[^/]+\/test/.test(path)
  ) {
    return true
  }
  const code = detail && typeof detail === 'object' ? detail.code : null
  return typeof code === 'string' && THIRD_PARTY_AUTH_CODES.has(code)
}

async function request(method, path, body, opts) {
  const { data } = await requestEnvelope(method, path, body, opts)
  return data
}

function workflowsPath(options = {}) {
  const params = new URLSearchParams()
  params.set('pageSize', String(options.pageSize || 100))
  if (options.page && options.page > 1) params.set('page', String(options.page))
  if (options.summary) params.set('summary', 'true')
  return `/workflows?${params.toString()}`
}

// Share identical concurrent catalog reads (shell boot + page mount + global
// search often ask for the same data at once). Keyed by token so sessions
// can never observe each other's responses.
const inflightReads = new Map()
function dedupeRead(path, run) {
  const key = `${getToken() || 'anon'}:${path}`
  const pending = inflightReads.get(key)
  if (pending) return pending
  const promise = run()
  inflightReads.set(key, promise)
  const clear = () => {
    if (inflightReads.get(key) === promise) inflightReads.delete(key)
  }
  promise.then(clear, clear)
  return promise
}

// Fetch a stored binary file with header auth. Tokens never go in URLs
// (URLs leak via history/logs/Referer); the Authorization header does not.
async function fetchFileBlob(fileId, kind = 'view') {
  const headers = {}
  const token = getToken()
  if (token) headers.Authorization = `Bearer ${token}`
  const resp = await fetch(`/api/files/${encodeURIComponent(fileId)}/${kind}`, { headers })
  if (resp.status === 401) {
    setToken(null)
    window.dispatchEvent(new Event('auth:expired'))
    throw new ApiError(401, 'Session expired')
  }
  if (!resp.ok) throw new ApiError(resp.status, `File fetch failed (${resp.status})`)
  return resp.blob()
}

export async function fetchFileObjectUrl(fileId, kind = 'view') {
  const blob = await fetchFileBlob(fileId, kind)
  return URL.createObjectURL(blob)
}

export async function downloadStoredFile(fileId, fileName) {
  const blob = await fetchFileBlob(fileId, 'download')
  const url = URL.createObjectURL(blob)
  try {
    const a = document.createElement('a')
    a.href = url
    a.download = fileName || 'download.bin'
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), 60000)
  }
}

async function requestEnvelope(method, path, body, opts = {}) {
  // A catalog read that started before a write must not be shared with
  // callers that expect post-write data (e.g. importing a connector).
  if (method !== 'GET') inflightReads.clear()
  const { timeout = DEFAULT_TIMEOUT_MS, signal: userSignal } = opts
  const headers = { 'Content-Type': 'application/json' }
  const token = getToken()
  if (token) {
    headers.Authorization = `Bearer ${token}`
  }

  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeout)
  if (userSignal) {
    if (userSignal.aborted) {
      controller.abort()
    } else {
      userSignal.addEventListener('abort', () => controller.abort(), { once: true })
    }
  }

  let resp
  try {
    resp = await fetch(`/api${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: controller.signal,
    })
  } catch (err) {
    if (err.name === 'AbortError') {
      if (userSignal?.aborted) {
        throw new ApiError(0, 'Request cancelled by user')
      }
      throw new ApiError(0, `Request timed out after ${timeout / 1000}s`)
    }
    throw new ApiError(0, 'Cannot reach the server. Is the backend running?')
  } finally {
    clearTimeout(timer)
  }

  const text = await resp.text()
  let parsed = null
  try {
    parsed = text ? JSON.parse(text) : null
  } catch {
    // Non-JSON response (HTML error page, proxy 502/503, etc.)
    if (resp.status === 401 && !isThirdPartyAuthFailure(path, null)) {
      setToken(null)
      window.dispatchEvent(new Event('auth:expired'))
    }
    let cleanMsg = `Server error (${resp.status})`
    if (resp.status === 502) {
      cleanMsg = '502 Bad Gateway — The backend service is temporarily restarting. Please refresh in a moment.'
    } else if (resp.status === 503) {
      cleanMsg = '503 Service Unavailable — The server is temporarily overloaded or down for maintenance.'
    } else if (resp.status === 504) {
      cleanMsg = '504 Gateway Timeout — The request took too long to complete.'
    } else if (text && !text.trim().startsWith('<')) {
      cleanMsg = text
    }
    if (!resp.ok) throw new ApiError(resp.status, cleanMsg)
    throw new ApiError(resp.status, 'Invalid response from server')
  }
  if (resp.status === 401 && !isThirdPartyAuthFailure(path, parsed?.detail)) {
    setToken(null)
    window.dispatchEvent(new Event('auth:expired'))
  }
  if (!resp.ok) throw new ApiError(resp.status, parsed?.detail ?? text)
  return { data: parsed?.data, meta: parsed?.meta }
}

export const api = {
  register: (email, password) => request('POST', '/auth/register', { email, password }),
  login: (email, password, tenantCode) =>
    request('POST', '/auth/login', {
      email,
      password,
      ...(tenantCode ? { tenant_code: tenantCode } : {}),
    }),
  getMfaStatus: () => request('GET', '/auth/mfa'),
  setupMfa: (password) => request('POST', '/auth/mfa/setup', { password }),
  startMfaEnrollment: (enrollmentToken) =>
    request('POST', '/auth/mfa/enroll/start', { enrollment_token: enrollmentToken }),
  completeMfaEnrollment: (enrollmentToken, code) =>
    request('POST', '/auth/mfa/enroll/complete', { enrollment_token: enrollmentToken, code }),
  enableMfa: (password, code) => request('POST', '/auth/mfa/enable', { password, code }),
  disableMfa: (password, code) => request('POST', '/auth/mfa/disable', { password, code }),
  verifyMfa: (challengeToken, code) =>
    request('POST', '/auth/mfa/verify', { challenge_token: challengeToken, code }),
  getWebAuthn: () => request('GET', '/auth/webauthn'),
  webauthnRegisterOptions: (password) =>
    request('POST', '/auth/webauthn/register/options', { password }),
  webauthnRegisterComplete: (registrationToken, credential, name) =>
    request('POST', '/auth/webauthn/register/complete', {
      registration_token: registrationToken,
      credential,
      name,
    }),
  webauthnDelete: (credentialId) =>
    request('DELETE', `/auth/webauthn/${encodeURIComponent(credentialId)}`),
  webauthnAuthenticateComplete: (webauthnToken, credential) =>
    request('POST', '/auth/webauthn/authenticate/complete', {
      webauthn_token: webauthnToken,
      credential,
    }),
  webauthnCapabilities: () =>
    request('GET', '/auth/webauthn/capabilities'),
  webauthnConditionalOptions: () =>
    request('POST', '/auth/webauthn/conditional/options'),
  webauthnConditionalComplete: (webauthnToken, credential) =>
    request('POST', '/auth/webauthn/conditional/complete', {
      webauthn_token: webauthnToken,
      credential,
    }),
  getSsoProviders: () => request('GET', '/auth/sso/providers'),
  exchangeSsoCode: (code) => request('POST', '/auth/sso/exchange', { code }),
  forgotPassword: (email) => request('POST', '/auth/forgot-password', { email }),
  resetPassword: (token, newPassword) =>
    request('POST', '/auth/reset-password', { token, new_password: newPassword }),
  listWorkflows: (options = {}) => request('GET', workflowsPath(options)),
  listWorkflowPage: (options = {}) => requestEnvelope('GET', workflowsPath(options)),
  getWorkflowStats: () =>
    dedupeRead('/workflows/stats', () => request('GET', '/workflows/stats')),
  createWorkflow: (wf) => request('POST', '/workflows', wf),
  getWorkflow: (id) => request('GET', `/workflows/${id}`),
  expressionContext: (workflowId) => request('GET', `/workflows/${workflowId}/expression-context`),
  saveWorkflow: (id, wf) => request('PUT', `/workflows/${id}`, wf),
  deleteWorkflow: (id) => request('DELETE', `/workflows/${id}`),
  duplicateWorkflow: (id) => request('POST', `/workflows/${id}/duplicate`),
  exportWorkflow: (id) => request('GET', `/workflows/${id}/export`),
  importWorkflow: (doc) => request('POST', '/workflows/import', doc),
  setActive: (id, active) => request('PATCH', `/workflows/${id}/active`, { active }),
  getActivationReadiness: (id) => request('GET', `/workflows/${id}/activation-readiness`),
  addActivationTrigger: (id, triggerType, parameters = null) =>
    request('POST', `/workflows/${id}/activation-trigger`, parameters
      ? { trigger_type: triggerType, parameters }
      : { trigger_type: triggerType }),
  setPinned: (id, pinned) => request('PATCH', `/workflows/${id}/pinned`, { pinned }),
  rollbackVersion: (workflowId, body) => request('POST', `/workflows/${workflowId}/rollback`, body),
  listVersions: (workflowId) => request('GET', `/workflows/${workflowId}/versions`),
  getVersion: (workflowId, versionNum) => request('GET', `/workflows/${workflowId}/versions/${versionNum}`),
  getActivationHistory: (workflowId) => request('GET', `/workflows/${workflowId}/activation-history`),
  upstreamFields: (workflowId, nodeId) =>
    request('GET', `/workflows/${workflowId}/upstream-fields?node_id=${encodeURIComponent(nodeId)}`),
  previewExpression: (workflowId, body) =>
    request('POST', `/workflows/${workflowId}/preview-expression`, body),
  run: (id, data) => request('POST', `/workflows/${id}/run`, data !== undefined ? { data } : {}),
  runNode: (workflowId, nodeId, sourceExecutionId = null) =>
    request('POST', `/workflows/${workflowId}/run-node`, {
      node_id: nodeId,
      ...(sourceExecutionId ? { source_execution_id: sourceExecutionId } : {}),
    }),
  runToNode: (workflowId, nodeId) =>
    request('POST', `/workflows/${workflowId}/run-to-node`, { node_id: nodeId }),
  getWorkflowStepData: async (workflowId, nodeId = null, limit = 10, options = {}) => {
    const q = new URLSearchParams({ limit: String(limit) })
    if (nodeId) q.set('node_id', nodeId)
    if (options.executionId) q.set('execution_id', options.executionId)
    if (options.requestLimit) q.set('request_limit', String(options.requestLimit))
    if (options.offset) q.set('offset', String(options.offset))
    if (options.includePayload === false) q.set('include_payload', 'false')
    const { data, meta } = await requestEnvelope(
      'GET',
      `/workflows/${workflowId}/step-data?${q.toString()}`,
    )
    return { ...data, ...(meta || {}) }
  },
  // Phase 14: first-class workflow tests (mock runs, PASS/FAIL/DIFF).
  listWorkflowTests: (workflowId) => request('GET', `/workflows/${workflowId}/tests`),
  getWorkflowTest: (workflowId, testId) => request('GET', `/workflows/${workflowId}/tests/${testId}`),
  createWorkflowTest: (workflowId, payload) =>
    request('POST', `/workflows/${workflowId}/tests`, payload),
  updateWorkflowTest: (workflowId, testId, payload) =>
    request('PATCH', `/workflows/${workflowId}/tests/${testId}`, payload),
  deleteWorkflowTest: (workflowId, testId) =>
    request('DELETE', `/workflows/${workflowId}/tests/${testId}`),
  runWorkflowTest: (workflowId, testId) =>
    request('POST', `/workflows/${workflowId}/tests/${testId}/run`, {}),
  cancel: (id) => request('POST', `/executions/${id}/cancel`),
  // Phase 13 + Monitoring: nodeId re-runs safely from one failed node; reason/idempotency supported
  retry: (id, nodeId, reason = null, idempotencyKey = null) => {
    const body = {}
    if (nodeId) body.node_id = nodeId
    if (reason) body.reason = reason
    if (idempotencyKey) body.idempotency_key = idempotencyKey
    return request('POST', `/executions/${id}/retry`, body)
  },
  resume: (id, approved = true) => request('POST', `/executions/${id}/resume`, { approved }),
  getExecution: (id, full = false, params = {}) => {
    const q = new URLSearchParams()
    if (full) q.set('full', 'true')
    if (params.traceAll) q.set('trace_all', 'true')
    if (params.traceOffset != null) q.set('trace_offset', String(params.traceOffset))
    if (params.traceLimit != null) q.set('trace_limit', String(params.traceLimit))
    if (params.includeTrace === false) q.set('include_trace', 'false')
    const suffix = q.size ? `?${q.toString()}` : ''
    return request('GET', `/executions/${id}${suffix}`)
  },
  getExecutionSummary: (id) =>
    request('GET', `/executions/${id}?include_trace=false`),
  getExecutionTrace: (id, params = {}, opts) => {
    const q = new URLSearchParams()
    if (params.full) q.set('full', 'true')
    if (params.offset != null) q.set('offset', String(params.offset))
    if (params.limit != null) q.set('limit', String(params.limit))
    if (params.includePayloads === false) q.set('include_payloads', 'false')
    if (params.all) q.set('all', 'true')
    const suffix = q.size ? `?${q.toString()}` : ''
    return request('GET', `/executions/${id}/trace${suffix}`, undefined, opts)
  },
  getExecutionStatus: (id) => request('GET', `/executions/${id}/status`),
  getExecutionNodeOutput: (id, nodeId) =>
    request('GET', `/executions/${id}/nodes/${encodeURIComponent(nodeId)}/output`),
  getExecutionNodeOutputMeta: (id, nodeId) =>
    request('GET', `/executions/${id}/nodes/${encodeURIComponent(nodeId)}/output/meta`),
  getExecutionNodeOutputPage: (id, nodeId, params = {}) => {
    const q = new URLSearchParams()
    if (params.path) q.set('path', params.path)
    if (params.offset != null) q.set('offset', String(params.offset))
    if (params.limit != null) q.set('limit', String(params.limit))
    if (params.search) q.set('search', params.search)
    const suffix = q.size ? `?${q.toString()}` : ''
    return request(
      'GET',
      `/executions/${id}/nodes/${encodeURIComponent(nodeId)}/output/items${suffix}`,
    )
  },
  downloadExecutionNodeOutput: async (id, nodeId, params = {}) => {
    const token = getToken()
    const q = new URLSearchParams()
    if (params.path) q.set('path', params.path)
    if (params.format) q.set('format', params.format)
    const suffix = q.size ? `?${q.toString()}` : ''
    const res = await fetch(
      `/api/executions/${id}/nodes/${encodeURIComponent(nodeId)}/output/download${suffix}`,
      { headers: token ? { Authorization: `Bearer ${token}` } : {} },
    )
    if (res.status === 401) {
      setToken(null)
      window.dispatchEvent(new Event('auth:expired'))
      throw new ApiError(401, 'Session expired')
    }
    if (!res.ok) {
      let message = `Download failed: ${res.statusText}`
      try {
        const body = await res.json()
        message = body?.detail?.message || body?.detail || body?.message || message
      } catch {}
      throw new ApiError(res.status, String(message))
    }
    const disposition = res.headers?.get?.('Content-Disposition') || ''
    const match = /filename="?([^";]+)"?/i.exec(disposition)
    const filename = match?.[1] || `execution-${id.slice(0, 8)}-${nodeId}-output.${params.format || 'json'}`
    if (typeof window !== 'undefined' && window.showSaveFilePicker) {
      try {
        const handle = await window.showSaveFilePicker({ suggestedName: filename })
        const writable = await handle.createWritable()
        if (res.body?.pipeTo) await res.body.pipeTo(writable)
        else await writable.write(await res.blob())
        await writable.close()
        return filename
      } catch (err) {
        if (err?.name === 'AbortError') return filename
        // Fall back to a normal blob download below.
      }
    }
    const blob = await res.blob()
    const url = window.URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    a.remove()
    window.URL.revokeObjectURL(url)
    return filename
  },
  getExecutionSteps: (id) => request('GET', `/executions/${id}/steps`),
  getExecutionStepsPage: (id, params = {}, opts) => {
    const q = new URLSearchParams()
    if (params.offset != null) q.set('offset', String(params.offset))
    if (params.limit != null) q.set('limit', String(params.limit))
    const suffix = q.size ? `?${q.toString()}` : ''
    return requestEnvelope('GET', `/executions/${id}/steps${suffix}`, undefined, opts)
  },
  getExecutionTransaction: (id) => request('GET', `/executions/${id}/transaction`),
  getExecutionTimeline: (id) => request('GET', `/executions/${id}/timeline`),
  getExecutionRequests: (id, params = {}, opts) => {
    const q = new URLSearchParams()
    if (params.page) q.set('page', String(params.page))
    if (params.pageSize) q.set('pageSize', String(params.pageSize))
    if (params.requestId) q.set('request_id', params.requestId)
    const suffix = q.size ? `?${q.toString()}` : ''
    return requestEnvelope('GET', `/executions/${id}/requests${suffix}`, undefined, opts)
  },
  getExecutionTransactions: (id, params = {}, opts) => {
    const q = new URLSearchParams()
    if (params.page) q.set('page', String(params.page))
    if (params.pageSize) q.set('pageSize', String(params.pageSize))
    if (params.search) q.set('search', params.search)
    if (params.nodeId) q.set('node_id', params.nodeId)
    const suffix = q.size ? `?${q.toString()}` : ''
    return requestEnvelope('GET', `/executions/${id}/transactions${suffix}`, undefined, opts)
  },
  getExecutionRequestDetail: (id, reqId) => request('GET', `/executions/${id}/requests/${reqId}`),
  getExecutionRetries: (id) => request('GET', `/executions/${id}/retries`),
  getMonitoringSummary: (params = {}, opts) => {
    const q = new URLSearchParams()
    const startDate = params.startDate ?? params.fromDate
    const endDate = params.endDate ?? params.toDate
    if (params.workflowId) q.set('workflow_id', params.workflowId)
    if (params.connector) q.set('connector', params.connector)
    if (startDate) q.set('start_date', startDate)
    if (endDate) q.set('end_date', endDate)
    const suffix = q.size ? `?${q.toString()}` : ''
    return request('GET', `/monitoring/summary${suffix}`, undefined, opts)
  },
  exportExecutionsCsv: async (params = {}) => {
    const token = getToken()
    const q = new URLSearchParams()
    const startDate = params.startDate ?? params.fromDate
    const endDate = params.endDate ?? params.toDate
    if (params.workflowId) q.set('workflow_id', params.workflowId)
    if (params.status) q.set('status', params.status)
    if (params.connector) q.set('connector', params.connector)
    if (params.sourceObject) q.set('source_object', params.sourceObject)
    if (params.destinationObject) q.set('destination_object', params.destinationObject)
    if (params.httpStatus != null && params.httpStatus !== '') q.set('http_status', String(params.httpStatus))
    if (params.errorType) q.set('error_type', params.errorType)
    if (params.trigger) q.set('trigger', params.trigger)
    if (params.search) q.set('search', params.search)
    if (startDate) q.set('start_date', startDate)
    if (endDate) q.set('end_date', endDate)
    const suffix = q.size ? `?${q.toString()}` : ''
    const res = await fetch(`/api/executions/export${suffix}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
    if (res.status === 401) {
      setToken(null)
      window.dispatchEvent(new Event('auth:expired'))
      throw new ApiError(401, 'Session expired')
    }
    if (!res.ok) throw new Error(`Export failed: ${res.statusText}`)
    return {
      blob: await res.blob(),
      truncated: res.headers.get('X-Export-Truncated') === 'true',
      limit: Number(res.headers.get('X-Export-Limit') || 0) || null,
    }
  },
  exportExecution: async (id, format = 'json') => {
    const token = getToken()
    const res = await fetch(`/api/executions/${id}/export?format=${format}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
    if (res.status === 401) {
      setToken(null)
      window.dispatchEvent(new Event('auth:expired'))
      throw new ApiError(401, 'Session expired')
    }
    if (!res.ok) throw new Error(`Export failed: ${res.statusText}`)
    const blob = await res.blob()
    const url = window.URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `execution-${id.slice(0, 8)}-${format === 'csv' ? 'trace.csv' : 'audit.json'}`
    document.body.appendChild(a)
    a.click()
    a.remove()
    window.URL.revokeObjectURL(url)
  },
  listExecutions: (params = {}, opts) => {
    const q = new URLSearchParams()
    const startDate = params.startDate ?? params.fromDate
    const endDate = params.endDate ?? params.toDate
    if (params.workflowId) q.set('workflow_id', params.workflowId)
    if (params.status) q.set('status', params.status)
    if (params.connector) q.set('connector', params.connector)
    if (params.sourceObject) q.set('source_object', params.sourceObject)
    if (params.destinationObject) q.set('destination_object', params.destinationObject)
    if (params.httpStatus != null && params.httpStatus !== '') q.set('http_status', String(params.httpStatus))
    if (params.errorType) q.set('error_type', params.errorType)
    if (params.trigger) q.set('trigger', params.trigger)
    if (params.search) q.set('search', params.search)
    if (startDate) q.set('start_date', startDate)
    if (endDate) q.set('end_date', endDate)
    if (params.sortBy) q.set('sort_by', params.sortBy)
    if (params.sortDir) q.set('sort_dir', params.sortDir)
    if (params.page) q.set('page', String(params.page))
    if (params.pageSize) q.set('pageSize', String(params.pageSize))
    const suffix = q.size ? `?${q.toString()}` : ''
    return requestEnvelope('GET', `/executions${suffix}`, undefined, opts)
  },
  getExecutionErrorTypes: () => request('GET', '/executions/error-types'),
  universalSearchExecutions: (params = {}, opts) => {
    const q = new URLSearchParams()
    const startDate = params.startDate ?? params.fromDate
    const endDate = params.endDate ?? params.toDate
    if (params.q) q.set('q', params.q)
    if (params.category) q.set('category', params.category)
    if (params.workflowId) q.set('workflow_id', params.workflowId)
    if (params.status) q.set('status', params.status)
    if (startDate) q.set('start_date', startDate)
    if (endDate) q.set('end_date', endDate)
    if (params.page) q.set('page', String(params.page))
    if (params.pageSize) q.set('pageSize', String(params.pageSize))
    const suffix = q.size ? `?${q.toString()}` : ''
    return requestEnvelope('GET', `/executions/universal-search${suffix}`, undefined, opts)
  },
  listNodes: (options = {}) => {
    const path = `/nodes${options.compact ? '?compact=true' : ''}`
    return dedupeRead(path, () => request('GET', path))
  },
  getNodeParameters: (type) =>
    dedupeRead(`/nodes/${encodeURIComponent(type)}/parameters`, () =>
      request('GET', `/nodes/${encodeURIComponent(type)}/parameters`)),
  getNodeStats: () => dedupeRead('/nodes/stats', () => request('GET', '/nodes/stats')),
  listCredentials: () => request('GET', '/credentials'),
  listCredentialTypes: () => request('GET', '/credentials/types'),
  listCredentialProviders: () => request('GET', '/credentials/providers'),
  listPredefinedCredentials: () => request('GET', '/credentials/predefined'),
  testCredential: (id) => request('POST', `/credentials/${id}/test`),
  listCredentialShares: (id) => request('GET', `/credentials/${encodeURIComponent(id)}/shares`),
  listEndUserConnections: (id) => request('GET', `/credentials/${encodeURIComponent(id)}/end-user-connections`),
  deleteEndUserConnection: (id, connectionId) => request('DELETE', `/credentials/${encodeURIComponent(id)}/end-user-connections/${encodeURIComponent(connectionId)}`),
  credentialShareTargets: () => request('GET', '/credentials/share-targets'),
  createCredentialShare: (id, payload) => request('POST', `/credentials/${encodeURIComponent(id)}/shares`, payload),
  deleteCredentialShare: (id, shareId) => request('DELETE', `/credentials/${encodeURIComponent(id)}/shares/${encodeURIComponent(shareId)}`),
  reconnectCredential: (id) => request('POST', `/credentials/${id}/reconnect`),
  updateCredentialConfig: (id, payload) => request('PATCH', `/credentials/${id}/config`, payload),
  updateCredential: (id, payload) => request('PUT', `/credentials/${id}`, payload),
  getOAuthConfig: (provider) => request('GET', `/credentials/oauth-config/${provider}`),
  saveOAuthConfig: (provider, payload) => request('POST', `/credentials/oauth-config/${provider}`, payload),
  logoutCredential: (id) => request('POST', `/credentials/${id}/logout`),
  createCredential: (payload) => request('POST', '/credentials', payload),
  deleteCredential: (id) => request('DELETE', `/credentials/${id}`),
  getHealth: () => request('GET', '/health'),
  getMe: () => request('GET', '/auth/me'),
  // One-time short-TTL ticket for the WebSocket handshake (?ticket= keeps
  // the bearer JWT out of URLs and access logs).
  wsTicket: () => request('POST', '/auth/ws-ticket'),
  listApiKeys: () => request('GET', '/apikeys'),
  createApiKey: (name) => request('POST', '/apikeys', { name }),
  revokeApiKey: (id) => request('DELETE', `/apikeys/${id}`),
  // Templates gallery (Phase 32/36)
  listTemplates: (page = 1, pageSize = 100) =>
    request('GET', `/templates?page=${page}&pageSize=${pageSize}`),
  getTemplate: (id) => request('GET', `/templates/${id}`),
  createTemplate: (payload) => request('POST', '/templates', payload),
  useTemplate: (id) => request('POST', `/templates/${id}/use`, {}),
  deleteTemplate: (id) => request('DELETE', `/templates/${id}`),
  // Workspace environment variables (Phase 31/32)
  listWorkspaces: () => request('GET', '/workspaces?pageSize=100'),
  // MCP server registry
  listMCPServers: (workspaceId) =>
    request('GET', `/mcp/servers?workspace_id=${encodeURIComponent(workspaceId)}`),
  createMCPServer: (payload) => request('POST', '/mcp/servers', payload),
  updateMCPServer: (id, payload) => request('PATCH', `/mcp/servers/${encodeURIComponent(id)}`, payload),
  deleteMCPServer: (id) => request('DELETE', `/mcp/servers/${encodeURIComponent(id)}`),
  discoverMCPServerTools: (id) =>
    request('POST', `/mcp/servers/${encodeURIComponent(id)}/discover`, {}),
  updateMCPTool: (serverId, toolId, payload) =>
    request(
      'PATCH',
      `/mcp/servers/${encodeURIComponent(serverId)}/tools/${encodeURIComponent(toolId)}`,
      payload,
    ),
  listEnvVars: (workspaceId) => request('GET', `/environments/${workspaceId}`),
  upsertEnvVar: (payload) => request('POST', '/environments', payload),
  deleteEnvVar: (id) => request('DELETE', `/environments/${id}`),
  listOrganizations: () => request('GET', '/organizations?pageSize=100'),
  updateOrganization: (id, data) => request('PATCH', `/organizations/${encodeURIComponent(id)}`, data),
  salesforceConnect: (loginUrl, prompt) =>
    request('POST', '/auth/salesforce/connect', {
      ...(loginUrl ? { login_url: loginUrl } : {}),
      ...(prompt ? { prompt } : {}),
    }),
  // Live Salesforce schema/object discovery (Phase 9): dynamic
  // object/field configuration for the generic salesforce node.
  salesforceObjects: (refresh = false) =>
    request('GET', `/connectors/salesforce/objects${refresh ? '?refresh=true' : ''}`),
  salesforceObjectSchema: (objectName, refresh = false) =>
    request(
      'GET',
      `/connectors/salesforce/schema/${encodeURIComponent(objectName)}${refresh ? '?refresh=true' : ''}`,
    ),
  // Live HubSpot standard/custom object discovery for the object picker.
  hubspotObjects: (credentialId = null, refresh = false) => {
    const params = new URLSearchParams()
    if (credentialId) params.set('credential_id', credentialId)
    if (refresh) params.set('refresh', 'true')
    const qs = params.toString()
    return request('GET', `/connectors/hubspot/objects${qs ? `?${qs}` : ''}`)
  },
  connectOAuth: (provider, loginUrl, prompt, extra = {}) => {
    let actualLoginUrl = loginUrl
    let actualPrompt = prompt
    let actualExtra = extra
    if (typeof loginUrl === 'object' && loginUrl !== null) {
      actualExtra = { ...loginUrl, ...extra }
      actualLoginUrl = loginUrl.login_url || loginUrl.loginUrl || undefined
      actualPrompt = loginUrl.prompt || prompt || undefined
    }
    const resolvedLoginUrl = typeof actualLoginUrl === 'string' ? actualLoginUrl.trim() : undefined
    return request('POST', `/auth/${provider}/connect`, {
      ...(resolvedLoginUrl ? { login_url: resolvedLoginUrl } : {}),
      ...(actualPrompt ? { prompt: actualPrompt } : {}),
      ...(actualExtra.clientId || actualExtra.client_id ? { client_id: actualExtra.clientId || actualExtra.client_id } : {}),
      ...(actualExtra.clientSecret || actualExtra.client_secret ? { client_secret: actualExtra.clientSecret || actualExtra.client_secret } : {}),
      ...(actualExtra.credentialId || actualExtra.credential_id ? { credential_id: actualExtra.credentialId || actualExtra.credential_id } : {}),
      ...(actualExtra.templateId || actualExtra.template_id ? { template_id: actualExtra.templateId || actualExtra.template_id } : {}),
      ...(actualExtra.name ? { name: actualExtra.name } : {}),
      ...(actualExtra.allowedDomains || actualExtra.allowed_domains ? { allowed_domains: actualExtra.allowedDomains || actualExtra.allowed_domains } : {}),
      ...(actualExtra.tenantId || actualExtra.tenant_id ? { tenant_id: actualExtra.tenantId || actualExtra.tenant_id } : {}),
    })
  },
  aiStatus: () => request('GET', '/ai/status'),
  explain: (executionId) => request('POST', '/ai/explain', { execution_id: executionId }),
  generateWorkflow: (prompt, opts = {}) =>
    request('POST', '/ai/generate-workflow', {
      prompt,
      existing_workflow: opts.existingWorkflow,
      history: opts.history,
      credential_id: opts.credentialId,
    }),
  clearAiMemory: (sessionId, workflowId = null) =>
    request('DELETE', `/ai/memory/${encodeURIComponent(sessionId)}${workflowId ? `?workflow_id=${encodeURIComponent(workflowId)}` : ''}`),
  chatWithAgent: (payload, opts) => request('POST', '/ai/chat', payload, opts),
  // Phase 16: AI assistant surfaces (read-only suggestions).
  suggestMapping: (payload) => request('POST', '/ai/suggest-mapping', payload),
  suggestExpression: (payload) => request('POST', '/ai/suggest-expression', payload),
  suggestNodeConfig: (payload) => request('POST', '/ai/suggest-node-config', payload),
  optimizeWorkflow: (workflowId) => request('POST', '/ai/optimize-workflow', { workflow_id: workflowId }),
  explainWorkflow: (workflowId) => request('POST', '/ai/explain-workflow', { workflow_id: workflowId }),
  documentWorkflow: (workflowId) => request('POST', '/ai/document-workflow', { workflow_id: workflowId }),
  autoFixNode: (payload) => request('POST', '/ai/auto-fix', payload),
  // AI-Native Workflow Builder API
  getAiCapabilities: (q = '', limit = 15) => request('GET', `/ai/capabilities?q=${encodeURIComponent(q)}&limit=${limit}`),
  extractIntent: (payload) => request('POST', '/ai/intent', payload),
  validatePipeline: (workflow, credentialId = null) => request('POST', '/ai/validate-pipeline', { workflow, credential_id: credentialId }),
  simulateWorkflow: (workflow, mockInput = null, credentialId = null) => request('POST', '/ai/simulate', { workflow, mock_input: mockInput, credential_id: credentialId }),
  repairWorkflow: (payload) => request('POST', '/ai/repair-workflow', payload),
  modifyWorkflow: (payload) => request('POST', '/ai/modify-workflow', payload),
  // Data Tables (DATA-TABLES-01)
  listDataTables: (params = {}) => {
    const q = new URLSearchParams()
    if (params.workspace_id) q.set('workspace_id', params.workspace_id)
    if (params.search) q.set('search', params.search)
    if (params.page) q.set('page', String(params.page))
    if (params.pageSize) q.set('pageSize', String(params.pageSize))
    const s = q.size ? `?${q.toString()}` : ''
    return requestEnvelope('GET', `/data-tables${s}`)
  },
  // Webhook deliveries
  listWebhookDeliveries: (params = {}) => {
    const q = new URLSearchParams()
    if (params.workflow_id) q.set('workflow_id', params.workflow_id)
    if (params.node_id) q.set('node_id', params.node_id)
    if (params.page) q.set('page', String(params.page))
    if (params.pageSize) q.set('pageSize', String(params.pageSize))
    const s = q.size ? `?${q.toString()}` : ''
    return requestEnvelope('GET', `/webhooks/deliveries${s}`)
  },
  // Monitoring
  getMonitoringStats: (opts) => request('GET', '/monitoring/stats', undefined, opts),
  getDeadLetterQueue: (page = 1, pageSize = 50) => request('GET', `/monitoring/dlq?page=${page}&pageSize=${pageSize}`),
  retryDeadLetter: (executionId) => request('POST', `/monitoring/dlq/${encodeURIComponent(executionId)}/retry`, {}),
  createDataTable: (payload) => request('POST', '/data-tables', payload),
  getDataTable: (id) => request('GET', `/data-tables/${id}`),
  updateDataTable: (id, payload) => request('PATCH', `/data-tables/${id}`, payload),
  deleteDataTable: (id) => request('DELETE', `/data-tables/${id}`),
  createDataTableColumn: (tableId, payload) => request('POST', `/data-tables/${tableId}/columns`, payload),
  updateDataTableColumn: (tableId, colId, payload) => request('PATCH', `/data-tables/${tableId}/columns/${colId}`, payload),
  deleteDataTableColumn: (tableId, colId) => request('DELETE', `/data-tables/${tableId}/columns/${colId}`),
  reorderDataTableColumns: (tableId, order) => request('POST', `/data-tables/${tableId}/columns/reorder`, { order }),
  listDataTableRows: (tableId, params = {}) => {
    const q = new URLSearchParams()
    if (params.page) q.set('page', String(params.page))
    if (params.pageSize) q.set('pageSize', String(params.pageSize))
    if (params.search) q.set('search', params.search)
    if (params.sort_by) q.set('sort_by', params.sort_by)
    if (params.sort_order) q.set('sort_order', params.sort_order)
    if (params.filters) q.set('filters', typeof params.filters === 'string' ? params.filters : JSON.stringify(params.filters))
    const s = q.size ? `?${q.toString()}` : ''
    return requestEnvelope('GET', `/data-tables/${tableId}/rows${s}`)
  },
  createDataTableRow: (tableId, data) => request('POST', `/data-tables/${tableId}/rows`, { data }),
  updateDataTableRow: (tableId, rowId, data) => request('PATCH', `/data-tables/${tableId}/rows/${rowId}`, { data }),
  deleteDataTableRow: (tableId, rowId) => request('DELETE', `/data-tables/${tableId}/rows/${rowId}`),
  bulkDeleteDataTableRows: (tableId, ids) => request('POST', `/data-tables/${tableId}/rows/bulk-delete`, { ids }),
  // Phase 18: production RAG (collections, ingestion, retrieval debugging).
  ragStatus: () => request('GET', '/rag/status'),
  listRagCollections: () => request('GET', '/rag/collections'),
  createRagCollection: (payload) => request('POST', '/rag/collections', payload),
  deleteRagCollection: (id) => request('DELETE', `/rag/collections/${id}`),
  ragIngest: (id, payload) => request('POST', `/rag/collections/${id}/documents`, payload, { timeout: 120000 }),
  ragQuery: (id, payload) => request('POST', `/rag/collections/${id}/query`, payload, { timeout: 120000 }),
  getWorkflowAuthState: (workflowId, provider = '') => {
    const q = provider ? `?provider=${encodeURIComponent(provider)}` : ''
    return requestEnvelope('GET', `/workflows/${workflowId}/auth-state${q}`)
  },
  refreshWorkflowAuthState: (workflowId, provider = '', force = true) => {
    const q = provider ? `?provider=${encodeURIComponent(provider)}&force=${force}` : `?force=${force}`
    return requestEnvelope('POST', `/workflows/${workflowId}/auth-state/refresh${q}`)
  },
  // Tenant management (superadmin + tenant admin)
  listTenants: () => request('GET', '/tenants'),
  createTenant: (data) => request('POST', '/tenants', data),
  getTenant: (id) => request('GET', `/tenants/${encodeURIComponent(id)}`),
  getCurrentTenant: () => request('GET', '/tenants/current'),
  getTenantLookup: (code) => request('GET', `/tenants/lookup/${encodeURIComponent(code)}`),
  updateTenant: (id, data) => request('PATCH', `/tenants/${encodeURIComponent(id)}`, data),
  deactivateTenant: (id) => request('DELETE', `/tenants/${encodeURIComponent(id)}`),
  purgeTenant: (id, confirm) =>
    request('POST', `/tenants/${encodeURIComponent(id)}/purge`, { confirm }),
  listTenantUsers: (id) => request('GET', `/tenants/${encodeURIComponent(id)}/users`),
  createTenantUser: (id, data) => request('POST', `/tenants/${encodeURIComponent(id)}/users`, data),
  updateTenantUser: (id, userId, data) =>
    request('PATCH', `/tenants/${encodeURIComponent(id)}/users/${userId}`, data),
  deactivateTenantUser: (id, userId) =>
    request('DELETE', `/tenants/${encodeURIComponent(id)}/users/${userId}`),
  // Custom company branding & white-labeling
  getBranding: (tenantCode) =>
    request('GET', tenantCode ? `/branding?tenant=${encodeURIComponent(tenantCode)}` : '/branding'),
  getMyBranding: () => request('GET', '/branding/me'),
  updateBranding: (data) => request('PUT', '/branding', data),
  resetBranding: (tenantId) =>
    request('POST', `/branding/reset${tenantId ? `?tenant_id=${encodeURIComponent(tenantId)}` : ''}`),
  // Connectors & OpenAPI Importer
  listConnectors: (options = {}) => {
    const path = `/connectors${options.includeAliases ? '?include_aliases=true' : ''}`
    return dedupeRead(path, () => request('GET', path))
  },
  listConnectorOptions: () =>
    dedupeRead('/connectors/options', () => request('GET', '/connectors/options')),
  getConnectorStats: () =>
    dedupeRead('/connectors/stats', () => request('GET', '/connectors/stats')),
  getConnector: (key) => request('GET', `/connectors/${encodeURIComponent(key)}`),
  connectorTrust: (key) => request('GET', `/connectors/${encodeURIComponent(key)}/trust`),
  connectorVersions: (key) => request('GET', `/connectors/${encodeURIComponent(key)}/versions`),
  listConnectorReleases: (key, includeAll = true) =>
    request('GET', `/connectors/${encodeURIComponent(key)}/releases${includeAll ? '' : '?include_all=false'}`),
  getConnectorRelease: (key, version) =>
    request('GET', `/connectors/${encodeURIComponent(key)}/releases/${encodeURIComponent(version)}`),
  publishConnectorRelease: (key, payload) =>
    request('POST', `/connectors/${encodeURIComponent(key)}/releases`, payload),
  updateConnectorReleaseLifecycle: (key, version, payload) =>
    request('PATCH', `/connectors/${encodeURIComponent(key)}/releases/${encodeURIComponent(version)}/lifecycle`, payload),
  connectorReleaseCatalog: () =>
    dedupeRead('/connector-installations/catalog', () => request('GET', '/connector-installations/catalog')),
  listConnectorInstallations: (params = {}) => {
    const q = new URLSearchParams()
    if (params.workspaceId) q.set('workspace_id', params.workspaceId)
    if (params.updatesOnly) q.set('updates_only', 'true')
    if (params.allWorkspaces) q.set('all_workspaces', 'true')
    if (params.compact) q.set('compact', 'true')
    const path = `/connector-installations${q.toString() ? `?${q.toString()}` : ''}`
    return dedupeRead(path, () => request('GET', path))
  },
  previewBulkConnectorUpdate: (workspaceId = '', migrateWorkflows = true) => {
    const q = new URLSearchParams()
    if (workspaceId) q.set('workspace_id', workspaceId)
    if (!migrateWorkflows) q.set('migrate_workflows', 'false')
    return request(
      'GET',
      `/connector-installations/bulk-update/preview${q.toString() ? `?${q.toString()}` : ''}`,
    )
  },
  startBulkConnectorUpdate: (payload) =>
    request('POST', '/connector-installations/bulk-update', payload),
  getBulkConnectorUpdate: (batchId) =>
    request('GET', `/connector-installations/bulk-update/${encodeURIComponent(batchId)}`),
  setConnectorPreference: (key, payload, workspaceId = '') => {
    const q = workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ''
    return request('PUT', `/connector-installations/${encodeURIComponent(key)}/preference${q}`, payload)
  },
  installConnector: (payload) => request('POST', '/connector-installations', payload),
  getConnectorInstallation: (key, workspaceId = '', options = {}) => {
    const q = new URLSearchParams()
    if (workspaceId) q.set('workspace_id', workspaceId)
    if (options.brief) q.set('brief', 'true')
    const path = `/connector-installations/${encodeURIComponent(key)}${q.toString() ? `?${q.toString()}` : ''}`
    return dedupeRead(path, () => request('GET', path))
  },
  previewConnectorUpgrade: (key, payload, workspaceId = '') => {
    const q = workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ''
    return request('POST', `/connector-installations/${encodeURIComponent(key)}/upgrade/preview${q}`, payload)
  },
  startConnectorUpgrade: (key, payload, workspaceId = '') => {
    const q = workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ''
    return request('POST', `/connector-installations/${encodeURIComponent(key)}/upgrade${q}`, payload)
  },
  remainOnConnectorVersion: (key, payload, workspaceId = '') => {
    const q = workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ''
    return request('POST', `/connector-installations/${encodeURIComponent(key)}/remain${q}`, payload)
  },
  rollbackConnectorInstallation: (key, payload, workspaceId = '') => {
    const q = workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ''
    return request('POST', `/connector-installations/${encodeURIComponent(key)}/rollback${q}`, payload)
  },
  getConnectorUpgrade: (upgradeId) =>
    request('GET', `/connector-upgrades/${encodeURIComponent(upgradeId)}`),
  retryConnectorUpgrade: (upgradeId) =>
    request('POST', `/connector-upgrades/${encodeURIComponent(upgradeId)}/retry`, {}),
  cancelConnectorUpgrade: (upgradeId) =>
    request('POST', `/connector-upgrades/${encodeURIComponent(upgradeId)}/cancel`, {}),
  getConnectorInstallationHistory: (key, workspaceId = '') => {
    const q = workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ''
    return request('GET', `/connector-installations/${encodeURIComponent(key)}/history${q}`)
  },
  listConnectorTools: () => request('GET', '/connector-tools'),
  executeConnectorTool: (payload) => request('POST', '/connector-tools/execute', payload),
  getSourceControlConfig: (workspaceId) => request('GET', `/source-control/config?workspace_id=${encodeURIComponent(workspaceId)}`),
  listTriggerSubscriptions: (workflowId = '') => request('GET', `/trigger-subscriptions${workflowId ? `?workflow_id=${encodeURIComponent(workflowId)}` : ''}`),
  createTriggerSubscription: (payload) => request('POST', '/trigger-subscriptions', payload),
  renewTriggerSubscription: (id) => request('POST', `/trigger-subscriptions/${encodeURIComponent(id)}/renew`),
  deleteTriggerSubscription: (id) => request('DELETE', `/trigger-subscriptions/${encodeURIComponent(id)}`),
  getTriggerOverview: () => request('GET', '/triggers/overview'),
  updatePollingTrigger: (id, payload) => request('PATCH', `/triggers/polling/${encodeURIComponent(id)}`, payload),
  runPollingTrigger: (id) => request('POST', `/triggers/polling/${encodeURIComponent(id)}/run`, {}),
  resetPollingTrigger: (id) => request('POST', `/triggers/polling/${encodeURIComponent(id)}/reset`),
  previewScheduleRules: (rules, count = 5) => request('POST', '/triggers/schedules/preview', { rules, count }),
  listSecretVaults: (workspaceId) => request('GET', `/secret-vaults?workspace_id=${encodeURIComponent(workspaceId)}`),
  saveSecretVault: (payload) => request('PUT', '/secret-vaults', payload),
  deleteSecretVault: (provider, workspaceId) => request('DELETE', `/secret-vaults/${encodeURIComponent(provider)}?workspace_id=${encodeURIComponent(workspaceId)}`),
  saveSourceControlConfig: (payload) => request('PUT', '/source-control/config', payload),
  exportSourceControl: (workspaceId) => request('POST', '/source-control/export', { workspace_id: workspaceId }),
  importSourceControl: (workspaceId) => request('POST', '/source-control/import', { workspace_id: workspaceId }),
  connectorFieldOptions: (key, field, credentialId = '', depends = {}) => {
    const q = new URLSearchParams({ depends: JSON.stringify(depends || {}) })
    if (credentialId) q.set('credential_id', credentialId)
    return request('GET', `/connectors/${encodeURIComponent(key)}/options/${encodeURIComponent(field)}?${q.toString()}`)
  },
  connectorObjectFields: (key, objectName, credentialId = '') => {
    const q = credentialId ? `?credential_id=${encodeURIComponent(credentialId)}` : ''
    return request('GET', `/connectors/${encodeURIComponent(key)}/objects/${encodeURIComponent(objectName)}/fields${q}`)
  },
  previewOpenApi: (payload) => request('POST', '/connectors/preview-openapi', payload),
  importOpenApi: (payload) => request('POST', '/connectors/import-openapi', payload),
  listProviderWebhooks: (workflowId) =>
    request('GET', `/provider-webhooks?workflow_id=${encodeURIComponent(workflowId)}`),
  registerProviderWebhook: (payload) =>
    request('POST', '/provider-webhooks/register', payload),
  unregisterProviderWebhook: (id, force = false) =>
    request('DELETE', `/provider-webhooks/${encodeURIComponent(id)}${force ? '?force=true' : ''}`),
  listConnectorPacks: () => request('GET', '/connector-packs'),
  installConnectorPack: (payload) => request('POST', '/connector-packs/install', payload),
  previewConnectorRegistry: (payload) =>
    request('POST', '/connector-packs/registry/preview', payload),
  upgradeConnectorPack: (key, payload) =>
    request('POST', `/connector-packs/${encodeURIComponent(key)}/upgrade`, payload),
  uninstallConnectorPack: (key) =>
    request('DELETE', `/connector-packs/${encodeURIComponent(key)}`),
  // Model Context Protocol (MCP)
  listMcpTools: () => request('GET', '/mcp/tools'),
  callMcpTool: (payload) => request('POST', '/mcp/call', payload),
  // Universal Integration Catalog, Coverage & Canonical Nodes (Phase 4, 6, 29)
  listIntegrationCatalog: (params) => {
    const q = new URLSearchParams()
    if (params?.q) q.set('q', params.q)
    if (params?.category) q.set('category', params.category)
    const qs = q.toString() ? `?${q.toString()}` : ''
    return request('GET', `/integrations/catalog${qs}`)
  },
  getIntegrationCoverage: () => request('GET', '/integrations/coverage'),
  getIntegrationCertification: () => request('GET', '/integrations/certification'),
  listCanonicalNodes: () => request('GET', '/integrations/canonical-nodes'),
  // Multi-Provider LLM Platform
  listLLMProviders: (params) => {
    const q = new URLSearchParams()
    if (params?.q) q.set('q', params.q)
    if (params?.category) q.set('category', params.category)
    if (params?.status) q.set('status', params.status)
    const qs = q.toString() ? `?${q.toString()}` : ''
    return request('GET', `/llm/providers${qs}`)
  },
  testLLMConnection: (payload) => request('POST', '/llm/test-connection', payload),
  discoverLLMModels: (payload) => request('POST', '/llm/discover-models', payload),
  getLLMCredentialModels: (credId, refresh = false) => request('GET', `/llm/credentials/${credId}/models?refresh=${refresh}`),
  // AI Builder Pipeline Methods
  aiModifyWorkflow: (workflow, instruction) => request('POST', '/ai/modify-workflow', { workflow, instruction }),
  aiOptimizeDraft: (workflow, dimension = 'cost') => request('POST', '/ai/optimize-draft', { workflow, dimension }),
  aiExplainDraft: (workflow, failureContext = null) => request('POST', '/ai/explain-draft', { workflow, failure_context: failureContext }),
  // Error Monitoring & Notification Alerts
  listNotifications: (params) => {
    const q = new URLSearchParams()
    if (params?.severity) q.set('severity', params.severity)
    if (params?.category) q.set('category', params.category)
    if (params?.workflow_id) q.set('workflow_id', params.workflow_id)
    if (params?.status) q.set('status', params.status)
    if (params?.resolved !== undefined) q.set('resolved', params.resolved)
    if (params?.limit) q.set('limit', params.limit)
    if (params?.offset) q.set('offset', params.offset)
    const qs = q.toString() ? `?${q.toString()}` : ''
    return request('GET', `/notifications${qs}`)
  },
  getNotificationStats: (opts) => request('GET', '/notifications/stats', undefined, opts),
  getNotificationDetail: (id) => request('GET', `/notifications/${encodeURIComponent(id)}`),
  acknowledgeNotification: (id) => request('POST', `/notifications/${encodeURIComponent(id)}/acknowledge`),
  resolveNotification: (id) => request('POST', `/notifications/${encodeURIComponent(id)}/resolve`),
  getNotificationPreferences: () => request('GET', '/notifications/preferences'),
  updateNotificationPreferences: (data) => request('PUT', '/notifications/preferences', data),
  sendTestNotificationEmail: () => request('POST', '/notifications/test-email'),
  // Session Recovery & Multi-Device Management
  listSessions: () => request('GET', '/auth/sessions'),
  renewSession: async () => {
    const res = await request('POST', '/auth/sessions/renew')
    if (res?.token) {
      setToken(res.token)
    }
    return res
  },
  revokeSession: (sessionId) => request('POST', `/auth/sessions/${encodeURIComponent(sessionId)}/revoke`),
  revokeAllSessions: () => request('POST', '/auth/sessions/revoke-all'),
  getSessionSettings: () => request('GET', '/auth/sessions/settings'),
  updateSessionSettings: (data) => request('PUT', '/auth/sessions/settings', data),
  // Connection Authentication Policy & Recovery
  getCredentialPolicy: (credId) => request('GET', `/credentials/${encodeURIComponent(credId)}/policy`),
  updateCredentialPolicy: (credId, data) => request('PATCH', `/credentials/${encodeURIComponent(credId)}/policy`, data),
  recoverCredential: (credId) => request('POST', `/credentials/${encodeURIComponent(credId)}/recover`),
  getCredentialHistory: (credId) => request('GET', `/credentials/${encodeURIComponent(credId)}/history`),
  // Platform Security & Audit Trail
  listAuditEvents: (params = {}) => {
    const q = new URLSearchParams()
    if (params?.action) q.set('action', params.action)
    if (params?.user_id) q.set('user_id', params.user_id)
    if (params?.page) q.set('page', params.page)
    if (params?.pageSize) q.set('pageSize', params.pageSize)
    const qs = q.toString() ? `?${q.toString()}` : ''
    return request('GET', `/audit${qs}`)
  },
}



