// Execution history store tests (M8): fetchHistory pagination and
// loading a past execution into the inspector.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useExecutionStore } from './executionStore'

const mockApi = vi.hoisted(() => ({
  listExecutions: vi.fn(),
  getExecution: vi.fn(),
  getExecutionSummary: vi.fn(),
  getExecutionTrace: vi.fn(),
  retry: vi.fn(),
  cancel: vi.fn(),
  run: vi.fn(),
  wsTicket: vi.fn(),
}))

vi.mock('../api', () => ({ api: mockApi, getToken: () => 'tok' }))

const EXEC = {
  id: 'exec_1',
  workflow_id: 'wf_1',
  workflow_name: 'Demo',
  trigger: 'manual',
  status: 'success',
  started_at: '2026-08-12T10:00:00Z',
  finished_at: '2026-08-12T10:00:01Z',
  workflow_version: 1,
}

beforeEach(() => {
  vi.clearAllMocks()
  useExecutionStore.getState().close()
  useExecutionStore.setState({
    executionId: null,
    workflowId: null,
    status: null,
    nodeStatuses: {},
    trace: [],
    traceLoaded: false,
    traceLoading: false,
    _traceLoadingId: null,
    running: false,
    results: null,
    _loadSeq: 0,
    history: [],
    historyMeta: { page: 1, pageSize: 25, total: 0 },
    historyLoading: false,
    historyError: null,
  })
})

describe('fetchHistory', () => {
  it('stores items and pagination meta', async () => {
    mockApi.listExecutions.mockResolvedValue({ data: [EXEC], meta: { page: 1, pageSize: 25, total: 1 } })
    await useExecutionStore.getState().fetchHistory()
    expect(useExecutionStore.getState().history).toEqual([EXEC])
    expect(useExecutionStore.getState().historyMeta.total).toBe(1)
    expect(mockApi.listExecutions).toHaveBeenCalledWith({ page: 1, pageSize: 25 })
  })

  it('passes the workflow filter through', async () => {
    mockApi.listExecutions.mockResolvedValue({ data: [], meta: { page: 1, pageSize: 25, total: 0 } })
    await useExecutionStore.getState().fetchHistory({ workflowId: 'wf_9', page: 2 })
    expect(mockApi.listExecutions).toHaveBeenCalledWith({
      workflowId: 'wf_9',
      page: 2,
      pageSize: 25,
    })
  })

  it('records an error instead of throwing', async () => {
    mockApi.listExecutions.mockRejectedValue(new Error('boom'))
    await useExecutionStore.getState().fetchHistory()
    expect(useExecutionStore.getState().historyLoading).toBe(false)
    expect(useExecutionStore.getState().historyError).toBe('boom')
  })
})

describe('load', () => {
  it('hydrates the inspector with a finished execution', async () => {
    mockApi.getExecution.mockResolvedValue({
      ...EXEC,
      trace: [{ node_id: 'n1', status: 'success', duration_ms: 10 }],
      node_statuses: { n1: 'success' },
      error: null,
    })
    await useExecutionStore.getState().load('exec_1')
    const s = useExecutionStore.getState()
    expect(s.executionId).toBe('exec_1')
    expect(s.status).toBe('success')
    expect(s.trace).toHaveLength(1)
    expect(s.nodeStatuses).toEqual({ n1: 'success' })
    expect(s.running).toBe(false)
  })

  it('marks the run live when the execution is still running', async () => {
    mockApi.getExecution.mockResolvedValue({ ...EXEC, status: 'running' })
    await useExecutionStore.getState().load('exec_1')
    expect(useExecutionStore.getState().status).toBe('running')
    expect(useExecutionStore.getState().running).toBe(true)
  })

  it('marks the run live while it is still queued (Phase 15/16)', async () => {
    // A queued execution is not terminal: the inspector must stay live
    // so the WS/poll picks up the run once a worker claims it.
    mockApi.getExecution.mockResolvedValue({ ...EXEC, status: 'queued' })
    await useExecutionStore.getState().load('exec_1')
    expect(useExecutionStore.getState().status).toBe('queued')
    expect(useExecutionStore.getState().running).toBe(true)
  })

  it('ignores an older execution response after a newer load starts', async () => {
    let finishA
    let finishB
    mockApi.getExecution.mockImplementation((id) => new Promise((resolve) => {
      if (id === 'exec_a') finishA = resolve
      else finishB = resolve
    }))

    const loadA = useExecutionStore.getState().load('exec_a')
    const loadB = useExecutionStore.getState().load('exec_b')
    finishB({ ...EXEC, id: 'exec_b', status: 'success', trace: [{ node_id: 'b', status: 'success' }] })
    await loadB
    finishA({ ...EXEC, id: 'exec_a', status: 'failed', trace: [{ node_id: 'a', status: 'error' }] })
    await loadA

    const state = useExecutionStore.getState()
    expect(state.executionId).toBe('exec_b')
    expect(state.status).toBe('success')
    expect(state.trace[0].node_id).toBe('b')
  })

  it('ignores a load response after clear()', async () => {
    let finish
    mockApi.getExecution.mockImplementation(() => new Promise((resolve) => { finish = resolve }))
    const loadPromise = useExecutionStore.getState().load('exec_late')
    useExecutionStore.getState().clear()
    finish({ ...EXEC, id: 'exec_late', status: 'success' })
    await loadPromise

    const state = useExecutionStore.getState()
    expect(state.executionId).toBeNull()
    expect(state.status).toBeNull()
  })

  it('surfaces a load failure in the inspector', async () => {
    mockApi.getExecution.mockRejectedValue(new Error('nope'))
    await useExecutionStore.getState().load('exec_2')
    const s = useExecutionStore.getState()
    expect(s.executionId).toBe('exec_2')
    expect(s.status).toBe('failed')
    expect(s.error.code).toBe('LOAD_FAILED')
  })

  it('summaryOnly load skips the trace payload until ensureTrace runs', async () => {
    mockApi.getExecutionSummary.mockResolvedValue({
      ...EXEC,
      trace: [],
      node_statuses: { n1: 'success' },
      results: { outputs: {} },
      run_preview: { n1: { status: 'success', durationMs: 12, outputCount: 3 } },
    })
    await useExecutionStore.getState().load('exec_1', { summaryOnly: true })
    const afterLoad = useExecutionStore.getState()
    expect(mockApi.getExecution).not.toHaveBeenCalled()
    expect(mockApi.getExecutionSummary).toHaveBeenCalledWith('exec_1')
    expect(afterLoad.trace).toEqual([])
    expect(afterLoad.traceLoaded).toBe(false)
    expect(afterLoad.nodeStatuses).toEqual({ n1: 'success' })
    expect(afterLoad.runPreview).toEqual({ n1: { status: 'success', durationMs: 12, outputCount: 3 } })

    mockApi.getExecutionTrace.mockResolvedValue({
      steps: [{ node_id: 'n1', status: 'success', duration_ms: 12 }],
      pagination: { total: 1 },
    })
    await useExecutionStore.getState().ensureTrace()
    const afterTrace = useExecutionStore.getState()
    expect(mockApi.getExecutionTrace).toHaveBeenCalledWith('exec_1', { all: true })
    expect(afterTrace.trace).toHaveLength(1)
    expect(afterTrace.traceLoaded).toBe(true)
    expect(afterTrace.traceLoading).toBe(false)
    expect(afterTrace.runPreview.n1).toBeTruthy()
  })

  it('ensureTrace is a no-op when trace is already loaded', async () => {
    useExecutionStore.setState({
      executionId: 'exec_done',
      traceLoaded: true,
      trace: [{ node_id: 'n1' }],
    })
    await useExecutionStore.getState().ensureTrace()
    expect(mockApi.getExecutionTrace).not.toHaveBeenCalled()
  })
})

describe('clearNodeError', () => {
  it('clears failed node status and reset preview error', () => {
    useExecutionStore.setState({
      nodeStatuses: { node_1: 'failed', node_2: 'success' },
      runPreview: {
        node_1: { status: 'failed', error: 'URL required', note: 'Error occurred' },
        node_2: { status: 'success', outputCount: 1 },
      },
      error: 'Some execution error',
    })

    useExecutionStore.getState().clearNodeError('node_1')

    const s = useExecutionStore.getState()
    expect(s.nodeStatuses['node_1']).toBeUndefined()
    expect(s.nodeStatuses['node_2']).toBe('success')
    expect(s.runPreview['node_1'].error).toBeNull()
    expect(s.runPreview['node_1'].status).toBeNull()
    expect(s.runPreview['node_1'].note).toBeNull()
    expect(s.error).toBeNull()
  })
})

describe('connect (WS ticket)', () => {
  let wsUrls
  let originalWebSocket
  let originalWindow

  beforeEach(() => {
    wsUrls = []
    originalWebSocket = globalThis.WebSocket
    originalWindow = globalThis.window
    globalThis.window = { location: { protocol: 'http:', host: 'localhost:5173' } }
    globalThis.WebSocket = class FakeWebSocket {
      constructor(url) {
        wsUrls.push(url)
      }

      close() { }
    }
  })

  afterEach(() => {
    useExecutionStore.getState().close()
    globalThis.WebSocket = originalWebSocket
    if (originalWindow === undefined) delete globalThis.window
    else globalThis.window = originalWindow
  })

  it('puts the single-use ticket in the WS URL (envelope already unwrapped)', async () => {
    // api.wsTicket() resolves the unwrapped payload {ticket, expires_in};
    // reading res.data.ticket here once returned null for every run and
    // silently forced the polling fallback (no live node animation).
    mockApi.wsTicket.mockResolvedValue({ ticket: 'tk_1', expires_in: 30 })
    useExecutionStore.getState().connect('exec_9')
    await vi.waitFor(() => expect(wsUrls).toHaveLength(1))
    expect(wsUrls[0]).toContain('/api/ws/executions/exec_9?ticket=tk_1')
    expect(useExecutionStore.getState().socket).toBeTruthy()
    expect(useExecutionStore.getState().pollTimer).toBeNull()
  })

  it('degrades to polling when no ticket is available', async () => {
    mockApi.wsTicket.mockResolvedValue(null)
    useExecutionStore.getState().connect('exec_9')
    await vi.waitFor(() => expect(useExecutionStore.getState().pollTimer).toBeTruthy())
    expect(wsUrls).toHaveLength(0)
    expect(useExecutionStore.getState().socket).toBeFalsy()
  })
})

describe('live step events', () => {
  it('appends the full step payload immediately and dedupes by step_id', () => {
    useExecutionStore.setState({
      executionId: 'exec_live',
      status: 'running',
      running: true,
      trace: [],
      runPreview: {},
      nodeStatuses: {},
      pendingNodeUpdates: {},
      rafBatchHandle: null,
    })
    const step = {
      step_id: 'stp_1_set',
      node_id: 'set',
      node_type: 'set_data',
      status: 'success',
      duration_ms: 12,
      inputs: { main: [{ value: 'in' }] },
      outputs: { main: [{ value: 'out' }, { value: 'two' }] },
      note: 'Finished successfully',
    }
    const message = {
      data: JSON.stringify({ event: 'node.step', node_id: 'set', status: 'success', step }),
    }

    useExecutionStore.getState().onEvent('exec_live', message)
    let state = useExecutionStore.getState()
    expect(state.trace).toHaveLength(1)
    expect(state.trace[0].step_id).toBe('stp_1_set')
    expect(state.runPreview.set.outputCount).toBe(2)

    useExecutionStore.getState().onEvent('exec_live', message)
    state = useExecutionStore.getState()
    expect(state.trace).toHaveLength(1)
  })
})

describe('clear', () => {
  it('resets all execution state and closes connections cleanly', () => {
    useExecutionStore.setState({
      executionId: 'exec_old',
      workflowId: 'wf_old',
      status: 'running',
      running: true,
      nodeStatuses: { n1: 'running' },
      runPreview: { n1: { status: 'running' } },
      trace: [{ node_id: 'n1' }],
      error: 'some error',
    })

    useExecutionStore.getState().clear()

    const s = useExecutionStore.getState()
    expect(s.executionId).toBeNull()
    expect(s.workflowId).toBeNull()
    expect(s.status).toBeNull()
    expect(s.running).toBe(false)
    expect(s.nodeStatuses).toEqual({})
    expect(s.runPreview).toEqual({})
    expect(s.trace).toEqual([])
    expect(s.error).toBeNull()
  })

  it('poll preserves live streamed trace and nodeStatuses while execution is running', async () => {
    const liveStep = {
      step_id: 'stp_1_trigger',
      node_id: 'trigger',
      node_type: 'manual_trigger',
      status: 'success',
      duration_ms: 1,
      outputs: { main: [{}] },
    }
    useExecutionStore.setState({
      executionId: 'exec_wait',
      workflowId: 'wf_wait',
      status: 'running',
      running: true,
      nodeStatuses: { trigger: 'success', wait_1: 'running' },
      trace: [liveStep],
      runPreview: { trigger: { status: 'success', outputCount: 1 } },
      _loadSeq: 3,
    })

    mockApi.getExecution.mockResolvedValue({
      id: 'exec_wait',
      workflow_id: 'wf_wait',
      status: 'running',
      node_statuses: {},
      trace: [],
      started_at: '2026-12-08T12:00:00Z',
    })

    await useExecutionStore.getState().poll('exec_wait', 3)
    const s = useExecutionStore.getState()
    expect(s.running).toBe(true)
    expect(s.trace).toEqual([liveStep])
    expect(s.nodeStatuses).toEqual({ trigger: 'success', wait_1: 'running' })
  })

  it('load ignores execution from a different workflowId', async () => {
    mockApi.getExecution.mockResolvedValue({
      id: 'exec_from_wf1',
      workflow_id: 'wf_1',
      status: 'running',
      node_statuses: { n1: 'running' },
      trace: [],
    })

    await useExecutionStore.getState().load('exec_from_wf1', { workflowId: 'wf_2' })
    const s = useExecutionStore.getState()
    expect(s.running).toBe(false)
    expect(s.status).toBeNull()
  })

  it('updates live note on node.progress and fetches trace immediately on execution.terminal', async () => {
    useExecutionStore.setState({
      executionId: 'exec_prog',
      workflowId: 'wf_1',
      status: 'running',
      running: true,
      _loadSeq: 1,
      runPreview: {},
      trace: [],
      nodeStatuses: {},
      pendingNodeUpdates: {},
      rafBatchHandle: null,
    })

    useExecutionStore.getState().onEvent('exec_prog', {
      data: JSON.stringify({ event: 'node.progress', node_id: 'http_1', processed: 2600, total: 9327 }),
    })
    expect(useExecutionStore.getState().runPreview.http_1.note).toBe('Processing 2600/9327 items...')
    expect(useExecutionStore.getState().runPreview.http_1.status).toBe('running')

    mockApi.getExecution.mockResolvedValue({
      ...EXEC,
      id: 'exec_prog',
      status: 'success',
      trace: [{ node_id: 'http_1', status: 'success' }],
      node_statuses: { http_1: 'success' },
    })

    useExecutionStore.getState().onEvent('exec_prog', {
      data: JSON.stringify({ type: 'execution.terminal', status: 'success', error: null }),
    })

    await vi.waitFor(() => expect(mockApi.getExecution).toHaveBeenCalledWith('exec_prog', false, { traceAll: true }))
    expect(useExecutionStore.getState().status).toBe('success')
    expect(useExecutionStore.getState().trace).toHaveLength(1)
  })
})
