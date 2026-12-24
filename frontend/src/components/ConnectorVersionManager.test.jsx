import { describe, it, expect, vi } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import ConnectorVersionManager from './ConnectorVersionManager'
import ConnectorUpdateNotifier from './ConnectorUpdateNotifier'
import { NodeConnectorVersionMeta } from './NodeEditorModal'
import { MemoryRouter } from 'react-router-dom'
import {
  TERMINAL_UPGRADE_STATUSES,
  compareSemver,
  formatDate,
  formatDateTime,
  formatUpdateRange,
  groupConnectorUpdates,
  releaseStatusLabel,
  statusTone,
  stepIcon,
} from '../utils/connectorVersioning'

vi.mock('../api', () => ({
  api: {
    connectorReleaseCatalog: vi.fn().mockResolvedValue({ count: 0, connectors: [] }),
    connectorVersions: vi.fn().mockResolvedValue({ releases: [] }),
    installConnector: vi.fn().mockResolvedValue({ connector_key: 'hubspot', current_version: '1.0.1' }),
    listConnectorInstallations: vi.fn().mockResolvedValue({ items: [], update_count: 0 }),
    getConnectorInstallation: vi.fn().mockResolvedValue(null),
  },
}))

describe('connector versioning helpers', () => {
  it('compares semantic versions numerically', () => {
    expect(compareSemver('1.10.0', '1.2.0')).toBeGreaterThan(0)
    expect(compareSemver('2.0.0', '10.0.0')).toBeLessThan(0)
    expect(compareSemver('1.0.0', '1.0.0')).toBe(0)
    expect(compareSemver('bad', '0.0.0')).toBe(0)
  })

  it('classifies release lifecycle status labels and tones', () => {
    expect(releaseStatusLabel(null)).toBe('')
    expect(releaseStatusLabel({})).toBe('Active')
    expect(releaseStatusLabel({ is_deprecated: true })).toBe('Deprecated')
    expect(releaseStatusLabel({ is_end_of_life: true })).toBe('End of life')
    expect(releaseStatusLabel({ is_yanked: true })).toBe('Yanked')
    expect(statusTone({ is_deprecated: true })).toBe('warning')
    expect(statusTone({ is_yanked: true })).toBe('danger')
    expect(statusTone({})).toBe('success')
    expect(statusTone(null)).toBe('neutral')
  })

  it('maps upgrade step statuses to accessible icons and terminal sets', () => {
    expect(stepIcon('completed')).toBe('✓')
    expect(stepIcon('failed')).toBe('✕')
    expect(stepIcon('running')).toBe('●')
    expect(stepIcon('pending')).toBe('○')
    expect(TERMINAL_UPGRADE_STATUSES.has('completed')).toBe(true)
    expect(TERMINAL_UPGRADE_STATUSES.has('running')).toBe(false)
  })

  it('formats empty and invalid dates safely', () => {
    expect(formatDate(null)).toBe('—')
    expect(formatDate('not-a-date')).toBe('not-a-date')
    expect(formatDateTime(null)).toBe('—')
    expect(formatDate('2026-12-22T00:00:00Z')).not.toBe('—')
  })
})

describe('connector versioning components', () => {
  it('renders the version manager loading state with an accessible status role', () => {
    const html = renderToStaticMarkup(React.createElement(ConnectorVersionManager))
    expect(html).toContain('cvm-root')
    expect(html).toContain('role="status"')
    expect(html).toContain('Loading connector versions')
  })

  it('renders no connector update toast when there are no updates', () => {
    const html = renderToStaticMarkup(
      React.createElement(MemoryRouter, null, React.createElement(ConnectorUpdateNotifier)),
    )
    expect(html).toBe('')
  })
})

describe('connector update grouping and node editor affordance', () => {
  const install = (workspaceId, workspaceName, overrides = {}) => ({
    connector_key: 'dynamics_crm',
    workspace_id: workspaceId,
    workspace_name: workspaceName,
    current_version: '1.0.0',
    effective_user_version: '1.0.0',
    latest_active_version: '1.0.1',
    user_update_available: true,
    update_deferred: false,
    ...overrides,
  })

  it('groups duplicate workspace notifications for the same connector release', () => {
    const groups = groupConnectorUpdates([
      install('ws_personal_2', 'Personal'),
      install('ws_personal_2904', 'Personal'),
    ])
    expect(groups).toHaveLength(1)
    expect(groups[0].connector_key).toBe('dynamics_crm')
    expect(groups[0].workspace_count).toBe(2)
    expect(groups[0].workspace_label).toBe('2 workspaces')
    expect(groups[0].current_versions).toEqual(['1.0.0'])
    expect(formatUpdateRange(groups[0])).toBe('v1.0.0 → v1.0.1')
  })

  it('separates targets, drops deferred rows and summarizes multiple source versions', () => {
    const groups = groupConnectorUpdates([
      install('ws_a', 'Alpha', { effective_user_version: '1.0.0', current_version: '1.0.0' }),
      install('ws_b', 'Beta', { effective_user_version: '0.9.0', current_version: '0.9.0' }),
      install('ws_c', 'Gamma', { effective_user_version: '1.0.0', current_version: '1.0.0' }),
      install('ws_d', 'Delta', { update_deferred: true }),
      install('ws_e', 'Epsilon', { user_update_available: false }),
      install('ws_f', 'Zeta', {
        connector_key: 'hubspot',
        current_version: '2.0.0',
        effective_user_version: '2.0.0',
        latest_active_version: '2.1.0',
      }),
    ])
    expect(groups.map((group) => group.connector_key)).toEqual(['dynamics_crm', 'hubspot'])
    const dynamics = groups.find((group) => group.connector_key === 'dynamics_crm')
    expect(dynamics.workspace_count).toBe(3)
    expect(dynamics.current_versions).toEqual(['0.9.0', '1.0.0'])
    expect(formatUpdateRange(dynamics)).toBe('v0.9.0, v1.0.0 → v1.0.1')
  })

  it('renders version and update chips in the node editor header context', () => {
    const html = renderToStaticMarkup(
      React.createElement(NodeConnectorVersionMeta, {
        connectorKey: 'dynamics_crm',
        connectorVersion: '1.0.0',
        latestVersion: '1.0.1',
        updateAvailable: true,
      }),
    )
    expect(html).toContain('v1.0.0')
    expect(html).toContain('Update v1.0.1')
    expect(html).toContain('nem-update-chip')
  })

  it('hides the node update chip when deferred or already current', () => {
    const deferredHtml = renderToStaticMarkup(
      React.createElement(NodeConnectorVersionMeta, {
        connectorKey: 'dynamics_crm',
        connectorVersion: '1.0.0',
        latestVersion: '1.0.1',
        updateAvailable: true,
        deferred: true,
      }),
    )
    expect(deferredHtml).toContain('v1.0.0')
    expect(deferredHtml).not.toContain('Update v1.0.1')

    const currentHtml = renderToStaticMarkup(
      React.createElement(NodeConnectorVersionMeta, {
        connectorKey: 'dynamics_crm',
        connectorVersion: '1.0.1',
        latestVersion: '1.0.1',
        updateAvailable: false,
      }),
    )
    expect(currentHtml).toContain('v1.0.1')
    expect(currentHtml).not.toContain('nem-update-chip')
  })
})
