// Canvas logic tests (M10): node/edge CRUD, duplicate, validation.

import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useUiStore } from './uiStore'
import { resetInit, useWorkflowStore } from './workflowStore'

const mockApi = vi.hoisted(() => ({
  generateWorkflow: vi.fn(),
  createWorkflow: vi.fn(),
  getWorkflow: vi.fn(),
  saveWorkflow: vi.fn(),
  deleteWorkflow: vi.fn(),
  listNodes: vi.fn(),
  listWorkflows: vi.fn(),
}))

vi.mock('../api', () => ({ api: mockApi }))

beforeEach(() => {
  vi.clearAllMocks()
  resetInit()
  useWorkflowStore.setState({
    nodes: [],
    edges: [],
    workflow: null,
    hydratedId: null,
    loading: false,
    saving: false,
    savedAt: null,
    error: null,
    versions: [],
    previewVersion: null,
    previewLoading: false,
    generated: null,
    _dirty: false,
    _editSeq: 0,
  })
  useUiStore.setState({ selectedNodeId: null, nodeEditorOpen: false })
})

function add(type = 'set_data', x = 0) {
  useWorkflowStore.getState().addNode(type, { x, y: 0 })
}

describe('node ids', () => {
  it('are unique per type and reused after deletion', () => {
    add('set_data')
    add('set_data')
    add('http_request')
    const ids = useWorkflowStore.getState().nodes.map((n) => n.id)
    expect(ids).toEqual(['set_data_1', 'set_data_2', 'http_request_1'])

    useWorkflowStore.getState().deleteNodes(['set_data_1'])
    add('set_data')
    expect(useWorkflowStore.getState().nodes.some((n) => n.id === 'set_data_1')).toBe(true)
  })
})

describe('connections', () => {
  it('rejects self-loops and exact duplicates', () => {
    add('set_data', 0)
    add('set_data', 100)
    const [a, b] = useWorkflowStore.getState().nodes.map((n) => n.id)

    const { canConnect, onConnect } = useWorkflowStore.getState()
    expect(canConnect({ source: a, target: a })).toBe(false)
    expect(canConnect({ source: a, target: b })).toBe(true)

    onConnect({ source: a, target: b })
    onConnect({ source: a, target: b })
    expect(useWorkflowStore.getState().edges).toHaveLength(1)
  })
})

describe('duplicateNodes', () => {
  it('copies nodes and internal edges with new ids, offset position', () => {
    add('set_data', 0)
    add('set_data', 100)
    const [a, b] = useWorkflowStore.getState().nodes.map((n) => n.id)
    useWorkflowStore.getState().onConnect({ source: a, target: b })

    useWorkflowStore.getState().duplicateNodes([a, b])
    const { nodes, edges } = useWorkflowStore.getState()
    expect(nodes).toHaveLength(4)
    expect(edges).toHaveLength(2)

    const copyA = nodes.find((n) => n.data.node.type === 'set_data' && n.position.x === 40)
    const copyB = nodes.find((n) => n.data.node.type === 'set_data' && n.position.x === 140)
    expect(copyA).toBeDefined()
    expect(copyB).toBeDefined()
    expect(copyA.id).not.toBe(a)
    expect(copyA.selected).toBe(true)

    const internal = edges.find((e) => e.source === copyA.id && e.target === copyB.id)
    expect(internal).toBeDefined()
    expect(useUiStore.getState().selectedNodeId).toBe(copyA.id)
  })
})

describe('deleteNodes', () => {
  it('removes nodes and any touching edge, clears selection', () => {
    add('set_data', 0)
    add('set_data', 100)
    add('set_data', 200)
    const [a, b, c] = useWorkflowStore.getState().nodes.map((n) => n.id)
    useWorkflowStore.getState().onConnect({ source: a, target: b })
    useWorkflowStore.getState().onConnect({ source: b, target: c })
    useUiStore.getState().selectNode(b)

    useWorkflowStore.getState().deleteNodes([b])
    const { nodes, edges } = useWorkflowStore.getState()
    expect(nodes.map((n) => n.id)).toEqual([a, c])
    expect(edges).toHaveLength(0)
    expect(useUiStore.getState().selectedNodeId).toBeNull()
  })
})

describe('generateWorkflow', () => {
  it('stores the candidate as a preview without creating anything', async () => {
    const candidate = { workflow: { id: 'wf_ai', name: 'Poller', status: 'draft', nodes: [], connections: [], settings: {} },
      validation: { ok: true, errors: [], warnings: [] }, attempts: 1, created: false }
    mockApi.generateWorkflow.mockResolvedValue(candidate)

    await useWorkflowStore.getState().generateWorkflow('poll the api')

    expect(mockApi.generateWorkflow).toHaveBeenCalledWith('poll the api')
    // Approval gate: nothing is created until approveGenerated.
    expect(mockApi.createWorkflow).not.toHaveBeenCalled()
    expect(useWorkflowStore.getState().generated).toEqual(candidate)
  })

  it('approveGenerated creates the draft, loads it and clears the preview', async () => {
    const candidate = { workflow: { id: 'wf_ai', name: 'Poller', status: 'draft', nodes: [], connections: [], settings: {} },
      validation: { ok: true, errors: [], warnings: [] }, attempts: 1 }
    const saved = { ...candidate.workflow, version: 1 }
    const loaded = { ...saved, nodes: [], connections: [] }
    mockApi.generateWorkflow.mockResolvedValue(candidate)
    mockApi.createWorkflow.mockResolvedValue(saved)
    mockApi.getWorkflow.mockResolvedValue(loaded)
    useUiStore.getState().selectNode('set_data_1')
    await useWorkflowStore.getState().generateWorkflow('poll the api')

    await useWorkflowStore.getState().approveGenerated()

    expect(mockApi.createWorkflow).toHaveBeenCalledWith(
      expect.objectContaining({ id: 'wf_ai', status: 'draft' }),
    )
    expect(mockApi.getWorkflow).toHaveBeenCalledWith(saved.id)
    expect(useWorkflowStore.getState().workflow).toEqual(loaded)
    expect(useWorkflowStore.getState().generated).toBeNull()
    expect(useUiStore.getState().selectedNodeId).toBeNull()
  })

  it('discardGenerated clears the preview without side effects', async () => {
    const candidate = { workflow: { id: 'wf_ai', nodes: [] }, validation: { ok: false, errors: [{ code: 'X' }], warnings: [] } }
    mockApi.generateWorkflow.mockResolvedValue(candidate)
    await useWorkflowStore.getState().generateWorkflow('x')

    useWorkflowStore.getState().discardGenerated()

    expect(useWorkflowStore.getState().generated).toBeNull()
    expect(mockApi.createWorkflow).not.toHaveBeenCalled()
  })

  it('propagates API errors and leaves the canvas untouched', async () => {
    mockApi.generateWorkflow.mockRejectedValue(new Error('No usable llm credential'))
    const before = useWorkflowStore.getState().workflow

    await expect(useWorkflowStore.getState().generateWorkflow('x')).rejects.toThrow(
      'No usable llm credential',
    )
    expect(useWorkflowStore.getState().workflow).toBe(before)
    expect(mockApi.createWorkflow).not.toHaveBeenCalled()
  })
})
describe('save', () => {
  it('PUTs the mapped workflow and records savedAt', async () => {
    const wf = { id: 'wf_1', name: 'My Workflow', version: 1, active: false, nodes: [], connections: [] }
    const saved = { ...wf, name: 'My Workflow', version: 2, active: false }
    useWorkflowStore.setState({ workflow: wf, savedAt: null, saving: false })
    add('set_data', 0)
    add('set_data', 100)
    const [a, b] = useWorkflowStore.getState().nodes.map((n) => n.id)
    useWorkflowStore.getState().onConnect({ source: a, target: b })
    mockApi.saveWorkflow.mockResolvedValue(saved)

    const result = await useWorkflowStore.getState().save()

    expect(mockApi.saveWorkflow).toHaveBeenCalledTimes(1)
    const [savedId, payload] = mockApi.saveWorkflow.mock.calls[0]
    expect(savedId).toBe('wf_1')
    expect(payload.nodes).toHaveLength(2)
    expect(payload.nodes.map((n) => n.type)).toEqual(['set_data', 'set_data'])
    expect(payload.connections).toHaveLength(1)
    expect(result).toBe(saved)
    expect(useWorkflowStore.getState().workflow).toBe(saved)
    expect(useWorkflowStore.getState().savedAt).not.toBeNull()
    expect(useWorkflowStore.getState().saving).toBe(false)
  })

  it('reports save errors and clears the saving flag', async () => {
    const wf = { id: 'wf_1', name: 'My Workflow', version: 1, active: false, nodes: [], connections: [] }
    useWorkflowStore.setState({ workflow: wf, savedAt: null, saving: false })
    mockApi.saveWorkflow.mockRejectedValue(new Error('Invalid workflow'))

    await expect(useWorkflowStore.getState().save()).rejects.toThrow('Invalid workflow')
    expect(useWorkflowStore.getState().saving).toBe(false)
    expect(useWorkflowStore.getState().error).toBe('Invalid workflow')
  })
})

describe('deleteWorkflow', () => {
  it('deletes, resets the canvas, and loads the next workflow', async () => {
    const wf = { id: 'wf_1', name: 'Old', version: 1, active: false, nodes: [], connections: [], settings: {} }
    const next = { id: 'wf_2', name: 'Next', version: 1, active: false, nodes: [], connections: [], settings: {} }
    useWorkflowStore.setState({ workflow: wf })
    add('set_data', 0)
    mockApi.deleteWorkflow.mockResolvedValue(undefined)
    mockApi.listWorkflows.mockResolvedValue([next])
    mockApi.getWorkflow.mockResolvedValue(next)

    await useWorkflowStore.getState().deleteWorkflow('wf_1')

    expect(mockApi.deleteWorkflow).toHaveBeenCalledWith('wf_1')
    expect(mockApi.getWorkflow).toHaveBeenCalledWith('wf_2')
    expect(useWorkflowStore.getState().workflow).toBe(next)
    expect(useWorkflowStore.getState().nodes).toHaveLength(0)
  })

  it('leaves the canvas empty when the last workflow is deleted', async () => {
    const wf = { id: 'wf_1', name: 'Solo', version: 1, active: false, nodes: [], connections: [], settings: {} }
    useWorkflowStore.setState({ workflow: wf })
    add('set_data', 0)
    mockApi.deleteWorkflow.mockResolvedValue(undefined)
    mockApi.listWorkflows.mockResolvedValue([])

    await useWorkflowStore.getState().deleteWorkflow('wf_1')

    expect(mockApi.createWorkflow).not.toHaveBeenCalled()
    expect(useWorkflowStore.getState().workflow).toBeNull()
    expect(useWorkflowStore.getState().nodes).toEqual([])
    expect(useWorkflowStore.getState().loading).toBe(false)
  })

  it('propagates API errors and leaves the current workflow intact', async () => {
    const wf = { id: 'wf_1', name: 'Old', version: 1, active: false, nodes: [], connections: [], settings: {} }
    useWorkflowStore.setState({ workflow: wf })
    add('set_data', 0)
    const nodesBefore = useWorkflowStore.getState().nodes
    mockApi.deleteWorkflow.mockRejectedValue(new Error('Not found'))

    await expect(useWorkflowStore.getState().deleteWorkflow('wf_1')).rejects.toThrow('Not found')
    expect(useWorkflowStore.getState().workflow).toBe(wf)
    expect(useWorkflowStore.getState().nodes).toBe(nodesBefore)
  })
})

describe('load / refresh', () => {
  it('hydrates nodes/edges from the saved workflow and marks it saved', async () => {
    const saved = {
      id: 'wf_1',
      name: 'Saved Workflow',
      version: 2,
      active: true,
      nodes: [
        { id: 'trigger', type: 'manual_trigger', position: { x: 0, y: 0 }, parameters: {}, settings: {} },
        { id: 'transform', type: 'set_data', position: { x: 100, y: 0 }, parameters: { fields: {} }, settings: {} },
      ],
      connections: [{ source: 'trigger', sourceHandle: 'main', target: 'transform', targetHandle: 'main' }],
      settings: {},
    }
    mockApi.getWorkflow.mockResolvedValue(saved)

    await useWorkflowStore.getState().load('wf_1')

    const state = useWorkflowStore.getState()
    expect(state.workflow).toBe(saved)
    expect(state.hydratedId).toBe('wf_1')
    expect(state.nodes.map((n) => n.id)).toEqual(['trigger', 'transform'])
    expect(state.edges).toHaveLength(1)
    expect(state.savedAt).not.toBeNull()
    expect(state.loading).toBe(false)
  })

  it('adopts a server-saved workflow document and clears dirty state', () => {
    useWorkflowStore.setState({
      workflow: { id: 'wf_old', name: 'Old', version: 1, nodes: [], connections: [], settings: {} },
      nodes: [],
      edges: [],
      _dirty: true,
    })
    const saved = {
      id: 'wf_1',
      name: 'Saved Workflow',
      version: 2,
      active: true,
      nodes: [
        { id: 'schedule_1', type: 'schedule', position: { x: -280, y: 0 }, parameters: {}, settings: {} },
        { id: 'transform', type: 'set_data', position: { x: 100, y: 0 }, parameters: { fields: {} }, settings: {} },
      ],
      connections: [{ source: 'schedule_1', sourceHandle: 'main', target: 'transform', targetHandle: 'main' }],
      settings: {},
    }

    useWorkflowStore.getState().adoptServerWorkflow(saved)

    const state = useWorkflowStore.getState()
    expect(state.workflow).toBe(saved)
    expect(state.hydratedId).toBe('wf_1')
    expect(state.nodes.map((n) => n.data.node.type)).toEqual(['schedule', 'set_data'])
    expect(state.edges).toHaveLength(1)
    expect(state._dirty).toBe(false)
    expect(state.savedAt).not.toBeNull()
  })

  it('clears dirty state and stale editor selection when loading another workflow', async () => {
    const previous = { id: 'wf_old', name: 'Old', version: 1, nodes: [], connections: [], settings: {} }
    const next = { id: 'wf_new', name: 'New', version: 1, nodes: [], connections: [], settings: {} }
    useWorkflowStore.setState({ workflow: previous, _dirty: true })
    useUiStore.setState({ selectedNodeId: 'set_data_1', nodeEditorOpen: true })
    mockApi.getWorkflow.mockResolvedValue(next)

    await useWorkflowStore.getState().load('wf_new')

    expect(useWorkflowStore.getState()._dirty).toBe(false)
    expect(useWorkflowStore.getState().workflow.id).toBe('wf_new')
    expect(useUiStore.getState().selectedNodeId).toBeNull()
    expect(useUiStore.getState().nodeEditorOpen).toBe(false)
  })

  it('ignores an out-of-order response when switching A -> B quickly', async () => {
    let resolveA
    let resolveB
    const wfA = { id: 'wf_a', name: 'A', version: 1, nodes: [], connections: [], settings: {} }
    const wfB = { id: 'wf_b', name: 'B', version: 1, nodes: [], connections: [], settings: {} }
    mockApi.getWorkflow.mockImplementation((id) => new Promise((resolve) => {
      if (id === 'wf_a') resolveA = resolve
      else resolveB = resolve
    }))

    const loadA = useWorkflowStore.getState().load('wf_a')
    const loadB = useWorkflowStore.getState().load('wf_b')
    resolveB(wfB)
    await loadB
    resolveA(wfA)
    await expect(loadA).resolves.toBeNull()

    expect(useWorkflowStore.getState().workflow.id).toBe('wf_b')
    expect(useWorkflowStore.getState().loading).toBe(false)
  })

  it('does not let a save response overwrite the newly selected workflow', async () => {
    const wfA = { id: 'wf_a', name: 'A', version: 1, nodes: [], connections: [], settings: {} }
    const wfB = { id: 'wf_b', name: 'B', version: 1, nodes: [], connections: [], settings: {} }
    let finishSave
    useWorkflowStore.setState({ workflow: wfA, nodes: [], edges: [], _dirty: true })
    mockApi.saveWorkflow.mockImplementation(() => new Promise((resolve) => { finishSave = resolve }))

    const savePromise = useWorkflowStore.getState().save()
    useWorkflowStore.setState({ workflow: wfB, nodes: [], edges: [] })
    finishSave({ ...wfA, version: 2 })
    await savePromise

    expect(useWorkflowStore.getState().workflow.id).toBe('wf_b')
  })

  it('keeps the dirty flag when an edit happens while a save is in flight', async () => {
    const wf = { id: 'wf_a', name: 'A', version: 1, nodes: [], connections: [], settings: {} }
    let finishSave
    useWorkflowStore.setState({ workflow: wf, nodes: [], edges: [], _dirty: false, _editSeq: 0 })
    mockApi.saveWorkflow.mockImplementation(() => new Promise((resolve) => { finishSave = resolve }))

    const savePromise = useWorkflowStore.getState().save()
    useWorkflowStore.getState().setName('Edited during save')
    finishSave({ ...wf, name: 'A', version: 2 })
    await savePromise

    expect(useWorkflowStore.getState()._dirty).toBe(true)
  })

  it('init reloads the most recent workflow after a browser refresh', async () => {
    const wf = { id: 'wf_1', name: 'Refreshed', version: 3, active: false, nodes: [], connections: [], settings: {} }
    mockApi.listNodes.mockResolvedValue([])
    mockApi.listWorkflows.mockResolvedValue([wf])
    mockApi.getWorkflow.mockResolvedValue(wf)
    useWorkflowStore.setState({ loading: true, workflow: null })

    await useWorkflowStore.getState().init()

    const state = useWorkflowStore.getState()
    expect(state.loading).toBe(false)
    expect(mockApi.getWorkflow).toHaveBeenCalledWith('wf_1')
    expect(state.workflow.id).toBe('wf_1')
    expect(state.savedAt).not.toBeNull()
  })

  it('can initialize only the catalog for non-editor routes', async () => {
    mockApi.listNodes.mockResolvedValue([{ type: 'set', display_name: 'Set' }])
    mockApi.listWorkflows.mockResolvedValue([])
    useWorkflowStore.setState({ loading: true, workflow: null })

    await useWorkflowStore.getState().init(null, false)

    expect(mockApi.listNodes).toHaveBeenCalled()
    expect(mockApi.listWorkflows).not.toHaveBeenCalled()
    expect(mockApi.getWorkflow).not.toHaveBeenCalled()
    expect(useWorkflowStore.getState().loading).toBe(false)
  })

  it('does not auto-load the first workflow when the route supplies a workflow id', async () => {
    const first = { id: 'wf_first', name: 'First', version: 1, nodes: [], connections: [], settings: {} }
    mockApi.listNodes.mockResolvedValue([])
    mockApi.listWorkflows.mockResolvedValue([first])
    useWorkflowStore.setState({ loading: true, workflow: null })

    await useWorkflowStore.getState().init('wf_route')

    expect(mockApi.getWorkflow).not.toHaveBeenCalled()
  })

  it('does not let init auto-load the first workflow over a route-specific load', async () => {
    let finishList
    const first = { id: 'wf_first', name: 'First', version: 1, nodes: [], connections: [], settings: {} }
    const route = { id: 'wf_route', name: 'Route', version: 1, nodes: [], connections: [], settings: {} }
    mockApi.listNodes.mockResolvedValue([])
    mockApi.listWorkflows.mockImplementation(() => new Promise((resolve) => { finishList = resolve }))
    mockApi.getWorkflow.mockResolvedValue(route)

    const initPromise = useWorkflowStore.getState().init()
    await vi.waitFor(() => expect(finishList).toBeDefined())
    await useWorkflowStore.getState().load('wf_route')
    finishList([first])
    await initPromise

    expect(useWorkflowStore.getState().workflow.id).toBe('wf_route')
    expect(mockApi.getWorkflow).toHaveBeenCalledTimes(1)
    expect(mockApi.getWorkflow).toHaveBeenCalledWith('wf_route')
  })

  it('does not let a background createNew overwrite a route-specific load', async () => {
    let resolveCreate
    const created = { id: 'wf_created', name: 'My Workflow', version: 1, active: false, nodes: [], connections: [], settings: {} }
    const route = { id: 'wf_route', name: 'Route', version: 1, nodes: [], connections: [], settings: {} }
    mockApi.createWorkflow.mockImplementation(() => new Promise((resolve) => { resolveCreate = resolve }))
    mockApi.getWorkflow.mockResolvedValue(route)

    const createPromise = useWorkflowStore.getState().createNew('My Workflow')
    await useWorkflowStore.getState().load('wf_route')
    resolveCreate(created)
    await createPromise

    expect(useWorkflowStore.getState().workflow.id).toBe('wf_route')
    expect(useWorkflowStore.getState().hydratedId).toBe('wf_route')
    expect(useWorkflowStore.getState().nodes).toEqual([])
  })

  it('init is idempotent under double invocation (StrictMode)', async () => {
    mockApi.listNodes.mockResolvedValue([])
    mockApi.listWorkflows.mockResolvedValue([])
    useWorkflowStore.setState({ loading: true, workflow: null })

    await Promise.all([useWorkflowStore.getState().init(), useWorkflowStore.getState().init()])

    expect(mockApi.listWorkflows).toHaveBeenCalledTimes(1)
    expect(mockApi.createWorkflow).not.toHaveBeenCalled()
  })

  it('leaves the canvas empty for an account with no workflows', async () => {
    mockApi.listNodes.mockResolvedValue([])
    mockApi.listWorkflows.mockResolvedValue([])
    useWorkflowStore.setState({ loading: true, workflow: null })

    await useWorkflowStore.getState().init()

    const state = useWorkflowStore.getState()
    expect(mockApi.createWorkflow).not.toHaveBeenCalled()
    expect(state.workflow).toBeNull()
    expect(state.hydratedId).toBeNull()
    expect(state.nodes).toEqual([])
    expect(state.edges).toEqual([])
    expect(state.loading).toBe(false)
  })
})

describe('discardUnsavedChanges', () => {
  it('clears the dirty flag after the user confirms leaving the editor', () => {
    const wf = { id: 'wf_1', name: 'A', version: 1, nodes: [], connections: [], settings: {} }
    useWorkflowStore.setState({ workflow: wf, _dirty: true })
    add('set_data', 0)

    useWorkflowStore.getState().discardUnsavedChanges()

    expect(useWorkflowStore.getState()._dirty).toBe(false)
    expect(useWorkflowStore.getState().nodes).toHaveLength(1)
  })
})

describe('clearSelection', () => {
  it('unselects all nodes and the config panel selection', () => {
    add('set_data', 0)
    add('set_data', 100)
    useWorkflowStore.setState({
      nodes: useWorkflowStore.getState().nodes.map((n) => ({ ...n, selected: true })),
    })
    useUiStore.getState().selectNode('set_data_1')

    useWorkflowStore.getState().clearSelection()
    expect(useWorkflowStore.getState().nodes.every((n) => !n.selected)).toBe(true)
    expect(useUiStore.getState().selectedNodeId).toBeNull()
  })
})

describe('connector-only node types', () => {
  it('can be added with connector defaults from the catalog', () => {
    const salesforce = {
      type: 'salesforce',
      display_name: 'Salesforce',
      icon: '??',
      credential_types: ['salesforce'],
      parameters_schema: {
        type: 'object',
        properties: {
          operation: { type: 'string', enum: ['query', 'create'], default: 'query' },
          soql: { type: 'string', default: 'SELECT Id FROM Account' },
        },
      },
    }
    useWorkflowStore.setState({ catalog: [salesforce] })
    useWorkflowStore.getState().addNode('salesforce', { x: 10, y: 10 })
    const node = useWorkflowStore.getState().nodes.find((n) => n.id === 'salesforce_1')
    expect(node.data.node.parameters).toEqual({
      operation: 'query',
      soql: 'SELECT Id FROM Account',
      resource: 'Account',
    })
    expect(node.data.node.type).toBe('salesforce')
  })
})

describe('insertNodeOnEdge', () => {
  it('splits the edge and connects source -> new node -> target', () => {
    add('set_data', 0)
    add('set_data', 200)
    const [a, b] = useWorkflowStore.getState().nodes.map((n) => n.id)
    const edgeId = 'edge_ab'
    useWorkflowStore.setState({
      edges: [{ id: edgeId, source: a, target: b, type: 'exec' }],
    })

    const newId = useWorkflowStore.getState().insertNodeOnEdge(edgeId, 'http_request')
    const state = useWorkflowStore.getState()

    expect(state.nodes.some((n) => n.id === newId)).toBe(true)
    expect(state.edges.some((e) => e.id === edgeId)).toBe(false)
    expect(state.edges.some((e) => e.source === a && e.target === newId)).toBe(true)
    expect(state.edges.some((e) => e.source === newId && e.target === b)).toBe(true)
    expect(useUiStore.getState().selectedNodeId).toBe(newId)
  })

  it('wires branching output handles such as if_condition true instead of null', () => {
    useWorkflowStore.setState({
      catalog: [
        { type: 'set_data', display_name: 'Set Data', output_handles: ['main'], parameters_schema: { properties: {} } },
        { type: 'if_condition', display_name: 'If', output_handles: ['true', 'false'], parameters_schema: { properties: {} } },
      ],
    })
    add('set_data', 0)
    add('set_data', 200)
    const [a, b] = useWorkflowStore.getState().nodes.map((n) => n.id)
    const edgeId = 'edge_branch'
    useWorkflowStore.setState({
      edges: [{ id: edgeId, source: a, sourceHandle: 'main', target: b, targetHandle: 'main', type: 'exec' }],
    })

    const newId = useWorkflowStore.getState().insertNodeOnEdge(edgeId, 'if_condition')
    const state = useWorkflowStore.getState()
    const outEdge = state.edges.find((e) => e.source === newId && e.target === b)
    expect(outEdge?.sourceHandle).toBe('true')
    const shiftedTarget = state.nodes.find((n) => n.id === b)
    expect(shiftedTarget.position.x).toBeGreaterThanOrEqual(500)
  })

  it('addConnectedNode connects true then false handles sequentially from selected if_condition', () => {
    useWorkflowStore.setState({
      catalog: [
        { type: 'if_condition', display_name: 'If', output_handles: ['true', 'false'], parameters_schema: { properties: {} } },
        { type: 'set_data', display_name: 'Set Data', output_handles: ['main'], parameters_schema: { properties: {} } },
      ],
    })
    const ifId = useWorkflowStore.getState().addNode('if_condition', { x: 100, y: 100 })
    const b1 = useWorkflowStore.getState().addConnectedNode('set_data', { x: 0, y: 0 }, ifId)
    const b2 = useWorkflowStore.getState().addConnectedNode('set_data', { x: 0, y: 0 }, ifId)
    const state = useWorkflowStore.getState()
    expect(state.edges.find((e) => e.target === b1)?.sourceHandle).toBe('true')
    expect(state.edges.find((e) => e.target === b2)?.sourceHandle).toBe('false')
  })
})

describe('group frames', () => {
  it('creates, updates, syncs bounds on move, and ungroups correctly', () => {
    add('set_data', 100)
    const node = useWorkflowStore.getState().nodes[0]
    const groupId = useWorkflowStore.getState().groupSelected([node.id], 'Stage 1', 'emerald')
    const state = useWorkflowStore.getState()
    expect(state.groups).toHaveLength(1)
    expect(state.groups[0].label).toBe('Stage 1')
    expect(state.groups[0].color).toBe('emerald')

    // Updating group properties
    useWorkflowStore.getState().updateGroup(groupId, { label: 'New Label', color: 'purple' })
    expect(useWorkflowStore.getState().groups[0].label).toBe('New Label')
    expect(useWorkflowStore.getState().groups[0].color).toBe('purple')

    // Moving member node triggers syncGroupBounds without throwing ReferenceError
    useWorkflowStore.getState().onNodesChange([
      { id: node.id, type: 'position', position: { x: 120, y: 10 } },
    ])
    expect(useWorkflowStore.getState().groups).toHaveLength(1)

    // Ungroup removes the frame while keeping the node
    useWorkflowStore.getState().ungroup(groupId)
    expect(useWorkflowStore.getState().groups).toHaveLength(0)
    expect(useWorkflowStore.getState().nodes).toHaveLength(1)
  })
})

describe('autoSave & manual save', () => {
  it('defaults autoSave to false and leaves workflow dirty until manual save()', async () => {
    const wf = { id: 'wf_manual', name: 'Manual Save Wf', version: 1, active: false, nodes: [], connections: [] }
    useWorkflowStore.setState({ workflow: wf, savedAt: new Date(), saving: false, _dirty: false, autoSave: false })
    mockApi.saveWorkflow.mockClear()

    // Add a node
    add('set_data', 0)
    expect(useWorkflowStore.getState()._dirty).toBe(true)
    expect(useWorkflowStore.getState().savedAt).toBeNull()

    // Even after waiting 600ms, mockApi.saveWorkflow should NOT be called because autoSave is false
    await new Promise((r) => setTimeout(r, 650))
    expect(mockApi.saveWorkflow).not.toHaveBeenCalled()

    // Only when manual save() is called does it save
    const saved = { ...wf, version: 2 }
    mockApi.saveWorkflow.mockResolvedValue(saved)
    await useWorkflowStore.getState().save()

    expect(mockApi.saveWorkflow).toHaveBeenCalledTimes(1)
    expect(useWorkflowStore.getState()._dirty).toBe(false)
    expect(useWorkflowStore.getState().savedAt).not.toBeNull()
  })

  it('allows toggling autoSave via setAutoSave', () => {
    useWorkflowStore.setState({ autoSave: false })
    expect(useWorkflowStore.getState().autoSave).toBe(false)
    useWorkflowStore.getState().setAutoSave(true)
    expect(useWorkflowStore.getState().autoSave).toBe(true)
    useWorkflowStore.getState().setAutoSave(false)
    expect(useWorkflowStore.getState().autoSave).toBe(false)
  })

  it('does not mark workflow dirty when React Flow sends dimensions or select changes after save', async () => {
    const wf = { id: 'wf_test', name: 'Test Wf', version: 1, active: false, nodes: [], connections: [] }
    useWorkflowStore.setState({ workflow: wf, savedAt: null, saving: false, _dirty: false, autoSave: false })
    add('set_data', 0)
    const node = useWorkflowStore.getState().nodes[0]

    mockApi.saveWorkflow.mockResolvedValue({ ...wf, version: 2 })
    await useWorkflowStore.getState().save()
    expect(useWorkflowStore.getState()._dirty).toBe(false)
    expect(useWorkflowStore.getState().savedAt).not.toBeNull()

    // Simulate React Flow sending dimensions measuring event
    useWorkflowStore.getState().onNodesChange([
      { id: node.id, type: 'dimensions', dimensions: { width: 180, height: 80 } },
    ])
    expect(useWorkflowStore.getState()._dirty).toBe(false)
    expect(useWorkflowStore.getState().savedAt).not.toBeNull()

    // Simulate clicking node (select event)
    useWorkflowStore.getState().onNodesChange([
      { id: node.id, type: 'select', selected: true },
    ])
    expect(useWorkflowStore.getState()._dirty).toBe(false)
    expect(useWorkflowStore.getState().savedAt).not.toBeNull()
  })
})

