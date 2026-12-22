import { describe, it, expect, vi } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import ConnectorVersionManager from './ConnectorVersionManager'
import ConnectorUpdateNotifier from './ConnectorUpdateNotifier'
import { MemoryRouter } from 'react-router-dom'
import {
  TERMINAL_UPGRADE_STATUSES,
  compareSemver,
  formatDate,
  formatDateTime,
  releaseStatusLabel,
  statusTone,
  stepIcon,
} from '../utils/connectorVersioning'

vi.mock('../api', () => ({
  api: {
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
