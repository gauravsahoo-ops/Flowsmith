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
  detailLoading: false,
  detailError: null,
  error: null,
  total: 0,
  hasMore: false,
  nextOffset: 0,
  loadingMore: false,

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
      detailLoading: false,
      detailError: null,
      error: null,
      total: 0,
      hasMore: false,
      nextOffset: 0,
      loadingMore: false,
    })
    try {
      const res = await api.getWorkflowStepData(workflowId, nodeId, 5, {
        includePayload: false,
        requestLimit: 200,
      })
      if (requestId !== openSeq || !get().modalOpen) return
      const runs = Array.isArray(res?.runs) ? res.runs : []
      const total = Number(res?.total ?? runs.length)
      const pageLimit = Number(res?.limit ?? 200)
      const pageOffset = Number(res?.offset ?? 0)
      set({
        runs,
        selectedRunId: runs[0]?.id || null,
        loading: false,
        total,
        hasMore: Boolean(res?.has_more ?? (pageOffset + pageLimit < total)),
        nextOffset: pageOffset + pageLimit,
        loadingMore: false,
      })
      if (runs[0] && runs[0].payload_loaded === false) {
        get().loadDetail(runs[0].execution_id)
      }
    } catch (err) {
      if (requestId !== openSeq || !get().modalOpen) return
      set({ loading: false, error: err.message || 'Could not load step data.' })
    }
  },

  selectRun(id) {
    set({ selectedRunId: id })
    const run = get().runs.find((item) => item.id === id)
    if (run && run.payload_loaded === false) get().loadDetail(run.execution_id)
  },

  async loadDetail(executionId) {
    const workflowId = get().workflowId
    const activeNode = get().activeNode
    if (!workflowId || !activeNode?.id || !executionId) return
    const requestId = openSeq
    set({ detailLoading: true, detailError: null })
    try {
      const res = await api.getWorkflowStepData(workflowId, activeNode.id, 1, {
        executionId,
        includePayload: true,
      })
      if (requestId !== openSeq || !get().modalOpen) return
      const detail =
        (res?.runs || []).find((r) => r.execution_id === executionId) ||
        (res?.runs || [])[0]
      if (!detail) {
        set({ detailLoading: false })
        return
      }
      set((state) => {
        const index = state.runs.findIndex((r) => r.execution_id === executionId)
        if (index < 0) {
          return { runs: [detail, ...state.runs], detailLoading: false }
        }
        const previous = state.runs[index]
        const merged = {
          ...previous,
          ...detail,
          id: previous.id,
          live: previous.live || detail.live,
          payload_loaded: true,
        }
        const runs = state.runs.slice()
        runs[index] = merged
        return { runs, detailLoading: false }
      })
    } catch (err) {
      set({
        detailLoading: false,
        detailError: err.message || 'Could not load step data.',
      })
    }
  },

  async loadMore() {
    const { workflowId, activeNode, hasMore, loadingMore } = get()
    if (!workflowId || !activeNode?.id || !hasMore || loadingMore) return
    const requestId = openSeq
    const offset = get().nextOffset
    set({ loadingMore: true })
    try {
      const res = await api.getWorkflowStepData(workflowId, activeNode.id, 5, {
        includePayload: false,
        requestLimit: 200,
        offset,
      })
      if (requestId !== openSeq || !get().modalOpen) return
      const incoming = Array.isArray(res?.runs) ? res.runs : []
      const total = Number(res?.total ?? get().total)
      const pageLimit = Number(res?.limit ?? 200)
      const pageOffset = Number(res?.offset ?? offset)
      const hasMoreNext = Boolean(res?.has_more ?? (pageOffset + pageLimit < total))
      set((state) => {
        const seen = new Set(state.runs.map((r) => r.request_id || r.id))
        const additions = incoming.filter(
          (r) => !seen.has(r.request_id || r.id),
        )
        return {
          runs: [...state.runs, ...additions],
          total,
          hasMore: hasMoreNext,
          nextOffset: pageOffset + pageLimit,
          loadingMore: false,
        }
      })
    } catch {
      set({ loadingMore: false })
    }
  },

  async refresh() {
    const workflowId = get().workflowId
    const activeNode = get().activeNode
    if (!workflowId || !activeNode?.id) return
    const requestId = openSeq
    try {
      const res = await api.getWorkflowStepData(workflowId, activeNode.id, 5, {
        includePayload: false,
        requestLimit: 200,
      })
      if (requestId !== openSeq || !get().modalOpen) return
      const incoming = Array.isArray(res?.runs) ? res.runs : []
      const runKey = (run) => run.request_id || run.id
      set((state) => {
        const previous = new Map(state.runs.map((r) => [runKey(r), r]))
        const incomingKeys = new Set(incoming.map((run) => runKey(run)))
        const mergedPage = incoming.map((run) => {
          const old = previous.get(runKey(run))
          if (old?.payload_loaded && !run.live) {
            // Keep the already-fetched payloads; the poll only returns metadata.
            return {
              ...run,
              id: run.id,
              request_id: run.request_id || old.request_id,
              step: { ...run.step, ...old.step },
              requests: old.requests,
              payload_loaded: true,
            }
          }
          return run
        })
        // Keep pages the user loaded beyond the first page. A live row whose
        // execution has now reached the paginated list is stale.
        const incomingExecutions = new Set(
          incoming.map((run) => run.execution_id).filter(Boolean),
        )
        const older = state.runs.filter(
          (run) =>
            !incomingKeys.has(runKey(run)) &&
            !(run.live && incomingExecutions.has(run.execution_id)),
        )
        const runs = [...mergedPage, ...older]
        const total = Number(res?.total ?? state.total ?? runs.length)
        const nextOffset = state.nextOffset || runs.length
        const selected = state.runs.find((r) => r.id === state.selectedRunId)
        const selectedKey = selected ? runKey(selected) : null
        let match = selectedKey
          ? runs.find((r) => runKey(r) === selectedKey)
          : null
        if (!match && selected?.live) {
          const sameExecution = runs.filter(
            (r) => r.execution_id === selected.execution_id && !r.live,
          )
          if (sameExecution.length === 1) match = sameExecution[0]
        }
        return {
          runs,
          selectedRunId: match?.id || runs[0]?.id || null,
          total,
          hasMore: nextOffset < total,
        }
      })
      const state = get()
      const selected = state.runs.find((r) => r.id === state.selectedRunId)
      if (selected && selected.payload_loaded === false && !selected.live) {
        get().loadDetail(selected.execution_id)
      }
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
      detailLoading: false,
      detailError: null,
      error: null,
      total: 0,
      hasMore: false,
      nextOffset: 0,
      loadingMore: false,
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
