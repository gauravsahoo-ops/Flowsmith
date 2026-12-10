// stepDataStore: per-node run history for the canvas "Step Data" inspector.
//
// Availability is loaded once per workflow so the node action only appears
// for steps that actually have stored runs. Opening the inspector fetches the
// latest 10 runs for that node (the API caps the result), and the play action
// runs one step, waits for it to finish, then opens the same inspector.

import { create } from 'zustand'
import { api } from '../api'
import { useExecutionStore } from './executionStore'
import { useWorkflowStore } from './workflowStore'

const TERMINAL_STATUSES = new Set(['success', 'failed', 'cancelled', 'error', 'timeout'])

let availabilitySeq = 0
let openSeq = 0

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

export const useStepDataStore = create((set, get) => ({
  workflowId: null,
  counts: {},
  availabilityLoading: false,

  modalOpen: false,
  activeNode: null, // { id, name }
  runs: [],
  selectedRunId: null,
  loading: false,
  error: null,

  runningNodeId: null,
  runError: null,

  async loadAvailability(workflowId) {
    if (!workflowId) return
    const requestId = ++availabilitySeq
    if (get().workflowId !== workflowId) {
      set({
        workflowId,
        counts: {},
        modalOpen: false,
        activeNode: null,
        runs: [],
        selectedRunId: null,
        error: null,
        runError: null,
      })
    }
    set({ availabilityLoading: true })
    try {
      const res = await api.getWorkflowStepData(workflowId)
      if (requestId !== availabilitySeq || get().workflowId !== workflowId) return
      set({ counts: res?.nodes || {}, availabilityLoading: false })
    } catch {
      if (requestId !== availabilitySeq || get().workflowId !== workflowId) return
      set({ availabilityLoading: false })
    }
  },

  async open(nodeId, nodeName, nodeType = null) {
    const workflowId = get().workflowId
    if (!workflowId || !nodeId) return
    const requestId = ++openSeq
    set({
      modalOpen: true,
      activeNode: { id: nodeId, name: nodeName || nodeId, type: nodeType },
      runs: [],
      selectedRunId: null,
      loading: true,
      error: null,
    })
    try {
      const res = await api.getWorkflowStepData(workflowId, nodeId, 5)
      if (requestId !== openSeq || !get().modalOpen) return
      const runs = Array.isArray(res?.runs) ? res.runs : []
      set({
        runs,
        selectedRunId: runs[0]?.id || null,
        loading: false,
      })
    } catch (err) {
      if (requestId !== openSeq || !get().modalOpen) return
      set({ loading: false, error: err.message || 'Could not load step data.' })
    }
  },

  async refresh() {
    const workflowId = get().workflowId
    const activeNode = get().activeNode
    if (!workflowId || !activeNode?.id) return
    const requestId = openSeq
    try {
      const res = await api.getWorkflowStepData(workflowId, activeNode.id, 5)
      if (requestId !== openSeq || !get().modalOpen) return
      const runs = Array.isArray(res?.runs) ? res.runs : []
      const selected = get().runs.find((r) => r.id === get().selectedRunId)
      const match = selected
        ? runs.find((r) => r.execution_id === selected.execution_id)
        : null
      set({ runs, selectedRunId: match?.id || runs[0]?.id || null })
    } catch {
      // Keep the last good snapshot; the next poll retries.
    }
  },

  close() {
    openSeq += 1
    set({
      modalOpen: false,
      activeNode: null,
      runs: [],
      selectedRunId: null,
      loading: false,
      error: null,
    })
  },

  async runNode(nodeId, nodeName, nodeType = null) {
    const workflowId = get().workflowId
    if (!workflowId || !nodeId || get().runningNodeId) return false

    set({ runningNodeId: nodeId, runError: null })
    try {
      try {
        await useWorkflowStore.getState().save()
      } catch {
        // Save may fail for an incomplete draft; the run endpoint will
        // surface the real validation error below.
      }

      const sourceExecutionId = useExecutionStore.getState().executionId
      const result = await api.runNode(workflowId, nodeId, sourceExecutionId)
      const executionId = result?.execution_id
      if (!executionId) throw new Error('The server did not return an execution id.')

      // Paint the running node / statuses on the canvas.
      await useExecutionStore.getState().load(executionId)

      const deadline = Date.now() + 120_000
      const pollStatus = api.getExecutionStatus || api.getExecution
      let status = useExecutionStore.getState().status
      while (!TERMINAL_STATUSES.has(status) && Date.now() < deadline) {
        await sleep(250)
        const current = await pollStatus(executionId).catch(() => null)
        status = current?.status || status
      }
      if (!TERMINAL_STATUSES.has(status)) {
        throw new Error('Timed out waiting for the step to finish.')
      }

      await useExecutionStore.getState().load(executionId)
      await get().loadAvailability(workflowId)
      await get().open(nodeId, nodeName, nodeType)
      for (let attempt = 0; attempt < 3; attempt += 1) {
        if (get().runs.some((run) => run.execution_id === executionId)) break
        await sleep(250)
        await get().open(nodeId, nodeName, nodeType)
      }
      return true
    } catch (err) {
      set({ runError: err.message || String(err) })
      return false
    } finally {
      set({ runningNodeId: null })
    }
  },
}))
