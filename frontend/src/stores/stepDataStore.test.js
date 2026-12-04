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
    error: null,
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

    expect(mockApi.getWorkflowStepData).toHaveBeenCalledWith('wf_1', 'n1', 5)
    const state = useStepDataStore.getState()
    expect(state.modalOpen).toBe(true)
    expect(state.activeNode).toEqual({ id: 'n1', name: 'Set Data', type: 'set_data' })
    expect(state.runs).toHaveLength(2)
    expect(state.selectedRunId).toBe('txn_new')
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
