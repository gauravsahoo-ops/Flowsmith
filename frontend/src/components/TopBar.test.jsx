import { afterEach, describe, expect, it, vi } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import TopBar from './TopBar'

const mockStore = vi.hoisted(() => {
  const state = {
    workflow: null,
    saving: false,
    savedAt: null,
    _dirty: false,
    autoSave: false,
    nodes: [],
    error: null,
    catalog: [],
  }
  const useWorkflowStore = (selector) => selector(state)
  useWorkflowStore.getState = () => state
  return { state, useWorkflowStore }
})

vi.mock('../stores/workflowStore', () => ({
  useWorkflowStore: mockStore.useWorkflowStore,
  confirmDiscard: () => true,
}))

function renderTopBar() {
  return renderToStaticMarkup(
    React.createElement(
      MemoryRouter,
      null,
      React.createElement(TopBar, { onOpenSmith: () => {} }),
    ),
  )
}

function runButtonHtml(html) {
  return html.match(/<button[^>]*class="primary primary--run"[^>]*>[\s\S]*?<\/button>/)?.[0] || ''
}

afterEach(() => {
  mockStore.state.workflow = null
})

describe('TopBar Run button', () => {
  it('is enabled for an inactive workflow', () => {
    mockStore.state.workflow = { id: 'wf_1', name: 'Draft Flow', active: false }
    const button = runButtonHtml(renderTopBar())
    expect(button).toContain('aria-label="Run workflow"')
    expect(button).toContain('title="Run workflow manually once"')
    expect(button).not.toMatch(/\sdisabled(?:=""|\s|>)/)
  })

  it('is disabled while the workflow is active', () => {
    mockStore.state.workflow = { id: 'wf_1', name: 'Live Flow', active: true }
    const button = runButtonHtml(renderTopBar())
    expect(button).toMatch(/\sdisabled=""/)
    expect(button).toContain('aria-label="Run workflow (deactivate first)"')
    expect(button).toContain('Workflow is active — deactivate it to run manually')
  })
})
