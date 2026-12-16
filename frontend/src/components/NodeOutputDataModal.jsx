import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import LoadingSkeleton from './shared/LoadingSkeleton'
import JsonTree from './JsonTree'
import './NodeOutputDataModal.css'

const PAGE_SIZE = 50
const MAX_TABLE_COLUMNS = 10
const EMPTY_ITEMS = []

function formatBytes(value) {
  const n = Number(value || 0)
  if (!Number.isFinite(n) || n <= 0) return '0 B'
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`
}

function cellText(value) {
  if (value == null) return ''
  if (typeof value === 'string') return value.length > 240 ? `${value.slice(0, 240)}…` : value
  if (typeof value === 'object') {
    try {
      const text = JSON.stringify(value)
      return text.length > 240 ? `${text.slice(0, 240)}…` : text
    } catch {
      return String(value)
    }
  }
  return String(value)
}

function pathLabel(path) {
  return path || '$ (root)'
}

export default function NodeOutputDataModal({
  open,
  onClose,
  executionId,
  nodeId,
  nodeLabel,
  initialPath = '',
}) {
  const [meta, setMeta] = useState(null)
  const [metaLoading, setMetaLoading] = useState(false)
  const [metaError, setMetaError] = useState(null)
  const [selectedPath, setSelectedPath] = useState('')
  const [pageData, setPageData] = useState(null)
  const [pageLoading, setPageLoading] = useState(false)
  const [pageError, setPageError] = useState(null)
  const [offset, setOffset] = useState(0)
  const [searchInput, setSearchInput] = useState('')
  const [search, setSearch] = useState('')
  const [selectedItem, setSelectedItem] = useState(null)
  const [detailTab, setDetailTab] = useState('explorer')
  const [downloadError, setDownloadError] = useState(null)
  const [downloading, setDownloading] = useState('')
  const requestRef = useRef(0)
  const pageRequestRef = useRef(0)

  useEffect(() => {
    if (!searchInput.trim()) {
      setSearch('')
      return undefined
    }
    const timer = setTimeout(() => {
      setSearch(searchInput.trim())
      setOffset(0)
    }, 300)
    return () => clearTimeout(timer)
  }, [searchInput])

  useEffect(() => {
    if (!open || !executionId || !nodeId) return undefined
    const requestId = ++requestRef.current
    setMeta(null)
    setMetaError(null)
    setMetaLoading(true)
    setPageData(null)
    setPageError(null)
    setOffset(0)
    setSearchInput('')
    setSearch('')
    setSelectedItem(null)
    setDownloadError(null)
    api
      .getExecutionNodeOutputMeta(executionId, nodeId)
      .then((res) => {
        if (requestRef.current !== requestId) return
        setMeta(res || null)
        const paths = Array.isArray(res?.paths) ? res.paths : []
        const preferred = initialPath && paths.some((p) => p.path === initialPath)
          ? initialPath
          : (paths[0]?.path || '')
        setSelectedPath(preferred)
      })
      .catch((err) => {
        if (requestRef.current === requestId) {
          setMetaError(err?.message || 'Could not load output metadata.')
        }
      })
      .finally(() => {
        if (requestRef.current === requestId) setMetaLoading(false)
      })
    return () => {
      requestRef.current += 1
    }
  }, [open, executionId, nodeId, initialPath])

  useEffect(() => {
    if (!open || !executionId || !nodeId || !meta || !selectedPath) return undefined
    const requestId = ++pageRequestRef.current
    setPageLoading(true)
    setPageError(null)
    api
      .getExecutionNodeOutputPage(executionId, nodeId, {
        path: selectedPath,
        offset,
        limit: PAGE_SIZE,
        search: search || undefined,
      })
      .then((res) => {
        if (pageRequestRef.current !== requestId) return
        setPageData(res || null)
      })
      .catch((err) => {
        if (pageRequestRef.current === requestId) {
          setPageError(err?.message || 'Could not load output rows.')
        }
      })
      .finally(() => {
        if (pageRequestRef.current === requestId) setPageLoading(false)
      })
    return () => {
      pageRequestRef.current += 1
    }
  }, [open, executionId, nodeId, meta, selectedPath, offset, search])

  useEffect(() => {
    if (!open) return undefined
    const onKey = (e) => {
      if (e.key === 'Escape') onClose?.()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

  const paths = Array.isArray(meta?.paths) ? meta.paths : []
  const items = Array.isArray(pageData?.items) ? pageData.items : EMPTY_ITEMS
  const columns = useMemo(() => {
    const serverColumns = Array.isArray(pageData?.columns) ? pageData.columns : []
    const union = [...serverColumns]
    for (const item of items.slice(0, 12)) {
      if (item && typeof item === 'object' && !Array.isArray(item)) {
        for (const key of Object.keys(item)) {
          if (!union.includes(key)) union.push(key)
        }
      }
    }
    return union.slice(0, MAX_TABLE_COLUMNS)
  }, [items, pageData])
  const hasColumns = columns.length > 0
  const total = Number(pageData?.total ?? 0)
  const pageStart = total > 0 && items.length > 0 ? offset + 1 : 0
  const pageEnd = offset + items.length

  const handleClose = useCallback(() => {
    onClose?.()
  }, [onClose])

  const handleDownload = useCallback(async (format) => {
    if (!executionId || !nodeId || !selectedPath || downloading) return
    setDownloadError(null)
    setDownloading(format)
    try {
      await api.downloadExecutionNodeOutput(executionId, nodeId, {
        path: selectedPath,
        format,
      })
    } catch (err) {
      setDownloadError(err?.message || 'Download failed.')
    } finally {
      setDownloading('')
    }
  }, [executionId, nodeId, selectedPath, downloading])

  if (!open) return null

  return (
    <div className="nop-modal-overlay" onClick={handleClose}>
      <div
        className="nop-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="nop-modal-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="nop-modal-header">
          <div className="nop-modal-title-wrap">
            <h2 id="nop-modal-title">Execution output data</h2>
            <span className="nop-modal-subtitle">
              {nodeLabel || nodeId} · <code>{nodeId}</code>
            </span>
          </div>
          <button
            type="button"
            className="ghost small"
            onClick={handleClose}
            aria-label="Close output data"
          >
            Close
          </button>
        </div>

        {metaLoading ? (
          <div className="nop-modal-body">
            <LoadingSkeleton rows={5} />
          </div>
        ) : metaError ? (
          <div className="nop-modal-body">
            <div className="banner-inline err">{metaError}</div>
          </div>
        ) : (
          <>
            <div className="nop-toolbar">
              <div className="nop-toolbar-left">
                {paths.length > 1 ? (
                  <label className="nop-path-select">
                    <span>Array</span>
                    <select
                      value={selectedPath}
                      onChange={(e) => {
                        setSelectedPath(e.target.value)
                        setOffset(0)
                        setSearchInput('')
                        setSearch('')
                        setSelectedItem(null)
                      }}
                      aria-label="Select output array"
                    >
                      {paths.map((entry) => (
                        <option key={entry.path} value={entry.path}>
                          {pathLabel(entry.path)} ({Number(entry.count || 0).toLocaleString()} items)
                        </option>
                      ))}
                    </select>
                  </label>
                ) : (
                  <span className="nop-meta-chip">{pathLabel(selectedPath)}</span>
                )}
                {meta && (
                  <span className="nop-meta-chip">
                    {formatBytes(meta.total_bytes)} raw
                    {meta.compressed_bytes > 0 ? ` · ${formatBytes(meta.compressed_bytes)} compressed` : ''}
                  </span>
                )}
                {pageData && (
                  <span className="nop-meta-chip">
                    {total.toLocaleString()} item{total === 1 ? '' : 's'}
                  </span>
                )}
              </div>
              <div className="nop-toolbar-right">
                <button
                  type="button"
                  className="ghost small"
                  onClick={() => handleDownload('json')}
                  disabled={Boolean(downloading) || !selectedPath}
                  title="Download redacted JSON for this array"
                >
                  {downloading === 'json' ? 'Preparing…' : 'Download JSON'}
                </button>
                <button
                  type="button"
                  className="ghost small"
                  onClick={() => handleDownload('ndjson')}
                  disabled={Boolean(downloading) || !selectedPath}
                  title="Download redacted newline-delimited JSON"
                >
                  {downloading === 'ndjson' ? 'Preparing…' : 'NDJSON'}
                </button>
                <button
                  type="button"
                  className="ghost small"
                  onClick={() => handleDownload('csv')}
                  disabled={Boolean(downloading) || !selectedPath}
                  title="Download redacted CSV"
                >
                  {downloading === 'csv' ? 'Preparing…' : 'CSV'}
                </button>
              </div>
            </div>

            {downloadError && <div className="banner-inline err nop-banner">{downloadError}</div>}

            {paths.length === 0 ? (
              <div className="nop-empty">
                This output has no paginated array. Use the download buttons for the full payload.
              </div>
            ) : (
              <div className="nop-modal-body">
                <div className="nop-controls">
                  <input
                    type="search"
                    className="nop-search"
                    placeholder="Search rows on the server…"
                    value={searchInput}
                    onChange={(e) => setSearchInput(e.target.value)}
                    aria-label="Search output rows"
                    autoComplete="off"
                    spellCheck={false}
                  />
                  <div className="nop-pagination">
                    <button
                      type="button"
                      className="ghost small"
                      onClick={() => setOffset((value) => Math.max(0, value - PAGE_SIZE))}
                      disabled={offset <= 0 || pageLoading}
                    >
                      Previous
                    </button>
                    <span>
                      {total > 0
                        ? `${pageStart.toLocaleString()}–${pageEnd.toLocaleString()} of ${total.toLocaleString()}`
                        : '0 rows'}
                    </span>
                    <button
                      type="button"
                      className="ghost small"
                      onClick={() => setOffset((value) => value + PAGE_SIZE)}
                      disabled={!pageData?.has_more || pageLoading}
                    >
                      Next
                    </button>
                    {pageLoading && pageData && <span className="nop-loading">Loading…</span>}
                  </div>
                </div>

                {pageError ? (
                  <div className="banner-inline err">{pageError}</div>
                ) : pageLoading && !pageData ? (
                  <LoadingSkeleton rows={6} />
                ) : items.length === 0 ? (
                  <div className="nop-empty">
                    {search ? `No rows match “${search}”.` : 'No rows in this page.'}
                  </div>
                ) : (
                  <div className={`nop-table-wrap ${pageLoading ? 'is-loading' : ''}`}>
                    <table className="nop-table">
                      <thead>
                        <tr>
                          <th>#</th>
                          {hasColumns ? columns.map((col) => <th key={col}>{col}</th>) : <th>Value</th>}
                        </tr>
                      </thead>
                      <tbody>
                        {items.map((item, index) => {
                          const rowIndex = offset + index
                          return (
                            <tr
                              key={rowIndex}
                              className={selectedItem?.index === rowIndex ? 'is-selected' : ''}
                              onClick={() => {
                                setSelectedItem({ index: rowIndex, value: item })
                                setDetailTab('explorer')
                              }}
                            >
                              <td className="nop-row-index">{rowIndex + 1}</td>
                              {hasColumns ? (
                                columns.map((col) => (
                                  <td key={col} title={cellText(item?.[col])}>
                                    {cellText(item?.[col])}
                                  </td>
                                ))
                              ) : (
                                <td title={cellText(item)}>{cellText(item)}</td>
                              )}
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                )}

                {selectedItem != null && (
                  <div className="nop-detail">
                    <div className="nop-detail-header">
                      <strong>Row {selectedItem.index + 1} details</strong>
                      <div className="nop-detail-tabs">
                        <button
                          type="button"
                          className={detailTab === 'explorer' ? 'active' : ''}
                          onClick={() => setDetailTab('explorer')}
                        >
                          Explorer
                        </button>
                        <button
                          type="button"
                          className={detailTab === 'raw' ? 'active' : ''}
                          onClick={() => setDetailTab('raw')}
                        >
                          Raw
                        </button>
                        <button
                          type="button"
                          className="ghost small"
                          onClick={() => setSelectedItem(null)}
                        >
                          Clear
                        </button>
                      </div>
                    </div>
                    <div className="nop-detail-body">
                      {detailTab === 'raw' ? (
                        <pre>{JSON.stringify(selectedItem.value, null, 2)}</pre>
                      ) : (
                        <JsonTree
                          value={selectedItem.value}
                          search={search}
                          defaultExpandDepth={3}
                          initialChunkLimit={50}
                          allowInsert={false}
                          showToolbar={false}
                        />
                      )}
                    </div>
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}
