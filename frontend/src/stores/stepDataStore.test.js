import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useStepDataStore } from './stepDataStore'

const mockApi = vi.hoisted(() => ({
  getWorkflowStepData: vi.fn(),
  runNode: vi.fn(),
  getExecution: vi.fn(),
}))

const mockExecution = vi.hoisted(() => ({
  executionId: null,
  status: 'success',
  load: vi.fn(),
}))

const mockWorkflow = vi.hoisted(() => ({
  save: vi.fn(),
}))

vi.mock('../api', () => ({ api: mockApi }))
vi.mock('./executionStore', () => ({
  useExecutionStore: { getState: () => mockExecution },
}))
vi.mock('./workflowStore', () => ({
  useWorkflowStore: { getState: () => mockWorkflow },
}))

beforeEach(() => {
  vi.clearAllMocks()
  mockExecution.executionId = null
  mockExecution.status = 'success'
  useStepDataStore.setState({
    workflowId: null,
    counts: {},
    availabilityLoading: false,
    modalOpen: false,
    activeNode: null,
    runs: [],
    selectedRunId: null,
    loading: false,
    detailLoading: false,
    detailError: null,
    error: null,
    total: 0,
    hasMore: false,
    nextOffset: 0,
    loadingMore: false,
    runningNodeId: null,
    runError: null,
  })
})

describe('stepDataStore', () => {
  it('loads which nodes have stored step data', async () => {
    mockApi.getWorkflowStepData.mockResolvedValue({ nodes: { n1: 3, n2: 1 } })

    await useStepDataStore.getState().loadAvailability('wf_1')

    expect(mockApi.getWorkflowStepData).toHaveBeenCalledWith('wf_1')
    expect(useStepDataStore.getState().workflowId).toBe('wf_1')
    expect(useStepDataStore.getState().counts).toEqual({ n1: 3, n2: 1 })
    expect(useStepDataStore.getState().availabilityLoading).toBe(false)
  })

  it('opens the inspector with the latest transaction selected', async () => {
    useStepDataStore.setState({ workflowId: 'wf_1' })
    mockApi.getWorkflowStepData.mockResolvedValue({
      runs: [
        { id: 'txn_new', execution_id: 'exec_new', status: 'success', requests: [] },
        { id: 'txn_old', execution_id: 'exec_old', status: 'failed', requests: [] },
      ],
    })

    await useStepDataStore.getState().open('n1', 'Set Data', 'set_data')

    expect(mockApi.getWorkflowStepData).toHaveBeenCalledWith('wf_1', 'n1', 5, {
      includePayload: false,
      requestLimit: 200,
    })
    const state = useStepDataStore.getState()
    expect(state.modalOpen).toBe(true)
    expect(state.activeNode).toEqual({ id: 'n1', name: 'Set Data', type: 'set_data' })
    expect(state.runs).toHaveLength(2)
    expect(state.selectedRunId).toBe('txn_new')
  })

  it('refreshes a live run and keeps selection by execution id', async () => {
    useStepDataStore.setState({
      workflowId: 'wf_1',
      modalOpen: true,
      activeNode: { id: 'n1', name: 'Set Data' },
      runs: [{ id: 'live_1', execution_id: 'exec_live', live: true, status: 'running' }],
      selectedRunId: 'live_1',
    })
    mockApi.getWorkflowStepData.mockResolvedValue({
      runs: [
        { id: 'step_final', execution_id: 'exec_live', status: 'success', requests: [] },
      ],
    })

    await useStepDataStore.getState().refresh()

    expect(mockApi.getWorkflowStepData).toHaveBeenCalledWith('wf_1', 'n1', 5, {
      includePayload: false,
      requestLimit: 200,
    })
    const state = useStepDataStore.getState()
    expect(state.runs[0].id).toBe('step_final')
    expect(state.selectedRunId).toBe('step_final')
  })

  it('pages through all step transactions without losing loaded pages', async () => {
    useStepDataStore.setState({
      workflowId: 'wf_1',
      modalOpen: true,
      activeNode: { id: 'n1', name: 'Loop Over Items' },
    })
    mockApi.getWorkflowStepData.mockResolvedValueOnce({
      runs: [{ id: 'run_1', payload_loaded: true }],
      total: 3,
      limit: 1,
      offset: 0,
      has_more: true,
    })

    await useStepDataStore.getState().open('n1', 'Loop Over Items', 'loop_over_items')
    let state = useStepDataStore.getState()
    expect(state.total).toBe(3)
    expect(state.runs).toHaveLength(1)
    expect(state.hasMore).toBe(true)
    expect(state.nextOffset).toBe(1)

    mockApi.getWorkflowStepData.mockResolvedValueOnce({
      runs: [{ id: 'run_2', payload_loaded: true }],
      total: 3,
      limit: 1,
      offset: 1,
      has_more: true,
    })
    await useStepDataStore.getState().loadMore()
    state = useStepDataStore.getState()
    expect(state.runs.map((run) => run.id)).toEqual(['run_1', 'run_2'])
    expect(state.nextOffset).toBe(2)

    mockApi.getWorkflowStepData.mockResolvedValueOnce({
      runs: [{ id: 'run_3', payload_loaded: true }],
      total: 3,
      limit: 1,
      offset: 2,
      has_more: false,
    })
    await useStepDataStore.getState().loadMore()
    state = useStepDataStore.getState()
    expect(state.runs.map((run) => run.id)).toEqual(['run_1', 'run_2', 'run_3'])
    expect(state.hasMore).toBe(false)
    expect(state.total).toBe(3)
  })

  it('surfaces step-data load errors in the modal', async () => {
    useStepDataStore.setState({ workflowId: 'wf_1' })
    mockApi.getWorkflowStepData.mockRejectedValue(new Error('not available'))

    await useStepDataStore.getState().open('n1', 'Set Data')

    const state = useStepDataStore.getState()
    expect(state.modalOpen).toBe(true)
    expect(state.loading).toBe(false)
    expect(state.error).toBe('not available')
  })

  it('close clears the modal state', () => {
    useStepDataStore.setState({
      modalOpen: true,
      activeNode: { id: 'n1', name: 'Set Data' },
      runs: [{ execution_id: 'e1' }],
      selectedRunId: 'e1',
    })

    useStepDataStore.getState().close()

    const state = useStepDataStore.getState()
    expect(state.modalOpen).toBe(false)
    expect(state.activeNode).toBeNull()
    expect(state.runs).toEqual([])
    expect(state.selectedRunId).toBeNull()
  })
})
