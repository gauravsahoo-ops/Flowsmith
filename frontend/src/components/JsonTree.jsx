// JsonTree: collapsible, high-performance viewer for node inputs/outputs with
// progressive chunking, search highlighting, copy path/value, and expandable long strings.

import { memo, useEffect, useState, useCallback, useMemo } from 'react'
import { requestParameterInsert } from '../utils/parameterInsert'
import { isTruncationMarker } from '../utils/preview'

function Highlight({ text, search }) {
  if (!search || !text) return <>{text}</>
  const str = String(text)
  const lower = str.toLowerCase()
  const searchLower = search.toLowerCase()
  const parts = []
  let idx = 0
  while (idx < str.length) {
    const pos = lower.indexOf(searchLower, idx)
    if (pos === -1) {
      parts.push(<span key={idx}>{str.slice(idx)}</span>)
      break
    }
    if (pos > idx) parts.push(<span key={`p${idx}`}>{str.slice(idx, pos)}</span>)
    parts.push(
      <mark key={`m${pos}`} className="jt-highlight">
        {str.slice(pos, pos + search.length)}
      </mark>
    )
    idx = pos + search.length
  }
  return <>{parts}</>
}

function StringScalar({ value, search }) {
  const [expanded, setExpanded] = useState(false)
  const [copied, setCopied] = useState(false)
  const isLong = typeof value === 'string' && value.length > 280

  const handleCopy = (e) => {
    e.stopPropagation()
    navigator.clipboard?.writeText(value)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  if (!isLong) {
    return (
      <span className="jt-str" title="Click to copy string" onClick={handleCopy}>
        "{search ? <Highlight text={value} search={search} /> : value}"
        {copied && <span className="jt-copied-pill">copied!</span>}
      </span>
    )
  }

  const displayText = expanded ? value : value.slice(0, 240) + '…'

  return (
    <span className="jt-str-wrap">
      <span className="jt-str">"{search ? <Highlight text={displayText} search={search} /> : displayText}"</span>
      <button
        type="button"
        className="jt-expand-text-btn"
        onClick={(e) => {
          e.stopPropagation()
          setExpanded((v) => !v)
        }}
        title={expanded ? 'Collapse long text' : `Expand full text (${value.length} characters)`}
      >
        {expanded ? '↑ Collapse' : `+ View full (${value.length} chars)`}
      </button>
      <button
        type="button"
        className="jt-copy-val-btn"
        onClick={handleCopy}
        title="Copy complete string"
      >
        {copied ? '✓' : 'Copy'}
      </button>
    </span>
  )
}

function Scalar({ value, search }) {
  const [copied, setCopied] = useState(false)

  const copyVal = (e) => {
    e.stopPropagation()
    navigator.clipboard?.writeText(String(value))
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  if (value === null) return <span className="jt-null">null</span>
  if (value === undefined) return <span className="jt-null">undefined</span>
  if (typeof value === 'string') {
    return <StringScalar value={value} search={search} />
  }
  if (typeof value === 'number') {
    return (
      <span className="jt-num" title="Click to copy number" onClick={copyVal}>
        {String(value)}
        {copied && <span className="jt-copied-pill">copied!</span>}
      </span>
    )
  }
  if (typeof value === 'boolean') {
    return (
      <span className="jt-bool" title="Click to copy boolean" onClick={copyVal}>
        {String(value)}
        {copied && <span className="jt-copied-pill">copied!</span>}
      </span>
    )
  }
  return <span className="jt-null">{String(value)}</span>
}

const CHUNK_SIZE = 50

// A 284-record Salesforce payload has >10k scalar fields. Rendering all of
// them (even behind <details>) blocks the main thread long enough for Chrome
// to show "This page isn't responding". Above this many entries we open only
// the outer container(s); the user can expand a record or use Expand all.
const AUTO_EXPAND_BUDGET = 800

function isLargePayload(value) {
  if (value == null || typeof value !== 'object') return false
  let remaining = AUTO_EXPAND_BUDGET
  const stack = [value]
  while (stack.length && remaining > 0) {
    const node = stack.pop()
    if (!node || typeof node !== 'object') continue
    const children = Array.isArray(node) ? node : Object.values(node)
    remaining -= children.length
    for (const child of children) {
      if (child && typeof child === 'object') stack.push(child)
    }
  }
  return remaining <= 0
}

function Node({ label, value, depth, search, path = '', forceOpen = null, defaultExpandDepth = 3, initialChunkLimit = CHUNK_SIZE, allowInsert = true }) {
  const [chunkLimit, setChunkLimit] = useState(initialChunkLimit)
  const [copiedPath, setCopiedPath] = useState(false)
  const [inserted, setInserted] = useState(false)
  const isObj = value && typeof value === 'object'
  const isArr = Array.isArray(value)
  useEffect(() => {
    setChunkLimit(initialChunkLimit)
  }, [initialChunkLimit, value])

  const entries = useMemo(() => {
    if (!isObj) return []
    return isArr ? value.map((v, i) => [String(i), v]) : Object.entries(value)
  }, [isObj, isArr, value])

  const currentPath = useMemo(() => {
    if (label == null) return '$json'
    // Numeric segments represent array indices ([0]); dictionary keys (including array-valued ones) use dot/quoted-bracket syntax.
    if (/^\d+$/.test(String(label))) return `${path}[${label}]`
    return /^[a-zA-Z_$][a-zA-Z0-9_$]*$/.test(label) ? `${path}.${label}` : `${path}['${String(label).replace(/'/g, "\\'")}']`
  }, [label, path])

  const expression = `{{ ${currentPath} }}`

  // Clicking a data node inserts its expression into the parameter field the
  // user focused last. Without a focused field, the existing copy behaviour
  // (copy path / scalar value) is left untouched.
  const tryInsert = (event) => {
    if (!allowInsert) return false
    if (!requestParameterInsert(expression)) return false
    event.preventDefault()
    event.stopPropagation()
    setInserted(true)
    setTimeout(() => setInserted(false), 1500)
    return true
  }

  const handleDragStart = (event) => {
    event.stopPropagation()
    event.dataTransfer.setData('text/plain', expression)
    event.dataTransfer.setData(
      'application/flowsmith-variable',
      JSON.stringify({ expr: expression, path: currentPath }),
    )
    event.dataTransfer.effectAllowed = 'copy'
    event.currentTarget.classList.add('is-dragging')
  }

  const handleDragEnd = (event) => {
    event.currentTarget.classList.remove('is-dragging')
  }

  const copyPath = (e) => {
    e.stopPropagation()
    navigator.clipboard?.writeText(currentPath)
    setCopiedPath(true)
    setTimeout(() => setCopiedPath(false), 1500)
  }

  // Hooks must run before the scalar early return so every Node keeps the
  // same hook order regardless of the value type. Never stringify a whole
  // subtree here: on large payloads that was itself a main-thread freeze.
  const searchLower = search ? String(search).toLowerCase() : ''
  const matchesSearch = Boolean(
    searchLower &&
      (String(label).toLowerCase().includes(searchLower) ||
        (!isObj && String(value ?? '').toLowerCase().includes(searchLower)))
  )

  // Smart initial openness: auto-open top levels unless forced or matched
  const defaultOpen = forceOpen !== null ? forceOpen : depth < defaultExpandDepth || Boolean(matchesSearch)
  // Closed native <details> still keeps its children mounted. For a 284-record
  // payload that meant thousands of hidden DOM nodes and a frozen main thread.
  // Track the real open state and only mount children while expanded.
  const [open, setOpen] = useState(defaultOpen)
  useEffect(() => {
    setOpen(forceOpen !== null ? forceOpen : defaultOpen)
  }, [defaultOpen, forceOpen])

  if (!isObj) {
    return (
      <div
        className={`jt-row ${allowInsert ? 'jt-draggable' : ''}`}
        style={{ paddingLeft: depth * 14 }}
        draggable={allowInsert}
        onClickCapture={allowInsert ? tryInsert : undefined}
        onDragStart={allowInsert ? handleDragStart : undefined}
        onDragEnd={allowInsert ? handleDragEnd : undefined}
        title={allowInsert ? `Focus a parameter field and click, or drag, to insert ${expression}` : `Path: ${currentPath}`}
      >
        {label != null && (
          <span className="jt-key" title={`Path: ${currentPath} (click to copy)`} onClick={copyPath}>
            <Highlight text={label} search={search} />:
            {copiedPath && <span className="jt-copied-pill">path copied</span>}
          </span>
        )}
        <Scalar value={value} search={search} />
        {inserted && <span className="jt-copied-pill">inserted</span>}
      </div>
    )
  }

  const visibleEntries = entries.slice(0, chunkLimit)
  const hasMore = entries.length > chunkLimit

  return (
    <details
      className={`jt-node ${matchesSearch ? 'jt-match' : ''}`}
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary
        style={{ paddingLeft: depth * 14 }}
        draggable={allowInsert}
        onClickCapture={allowInsert ? tryInsert : undefined}
        onDragStart={allowInsert ? handleDragStart : undefined}
        onDragEnd={allowInsert ? handleDragEnd : undefined}
        title={allowInsert ? `Focus a parameter field and click, or drag, to insert ${expression}` : `Path: ${currentPath}`}
      >
        {label != null && (
          <span
            className="jt-key"
            title={`Path: ${currentPath} (click to copy)`}
            onClick={copyPath}
          >
            <Highlight text={label} search={search} />:
            {copiedPath && <span className="jt-copied-pill">path copied</span>}
          </span>
        )}
        <span className="jt-brace">
          {isArr ? `[${entries.length}]` : `{${entries.length}}`}
        </span>
        {inserted && <span className="jt-copied-pill">inserted</span>}
      </summary>
      {open && (
        <div className="jt-children">
          {visibleEntries.map(([k, v]) => (
            isTruncationMarker(v) ? (
              <div
                key={k}
                className="jt-truncated-row"
                style={{ paddingLeft: (depth + 1) * 14 }}
                role="note"
              >
                <span className="jt-truncated-dots">…</span>
                <span>
                  {Number(v._omitted || 0).toLocaleString()} more items
                  {v._total_count != null ? ` (${Number(v._total_count).toLocaleString()} total)` : ''}
                </span>
              </div>
            ) : (
              <Node
                key={k}
                label={k}
                value={v}
                depth={depth + 1}
                search={search}
                path={currentPath}
                forceOpen={forceOpen}
                defaultExpandDepth={defaultExpandDepth}
                initialChunkLimit={initialChunkLimit}
                allowInsert={allowInsert}
              />
            )
          ))}
          {hasMore && (
            <div className="jt-chunk-more" style={{ paddingLeft: (depth + 1) * 14 }}>
              <span>
                Showing {chunkLimit} of {entries.length} items —{' '}
              </span>
              <button
                type="button"
                className="jt-chunk-btn"
                onClick={(e) => {
                  e.stopPropagation()
                  setChunkLimit((prev) => Math.min(prev + CHUNK_SIZE, entries.length))
                }}
              >
                + Show {Math.min(CHUNK_SIZE, entries.length - chunkLimit)} more
              </button>
              {entries.length <= 200 && (
                <button
                  type="button"
                  className="jt-chunk-btn text-accent"
                  onClick={(e) => {
                    e.stopPropagation()
                    setChunkLimit(entries.length)
                  }}
                >
                  Show all ({entries.length})
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </details>
  )
}

function JsonTree({ value, data, search, showToolbar = true, defaultExpandDepth = 3, initialChunkLimit = CHUNK_SIZE, allowInsert = true }) {
  const resolvedValue = value !== undefined ? value : data
  const [expandAll, setExpandAll] = useState(null)
  const [copiedAll, setCopiedAll] = useState(false)

  const handleCopyAll = useCallback(() => {
    try {
      const text = JSON.stringify(resolvedValue, null, 2)
      navigator.clipboard?.writeText(text)
      setCopiedAll(true)
      setTimeout(() => setCopiedAll(false), 1800)
    } catch {
      // ignore
    }
  }, [resolvedValue])

  const totalCount = useMemo(() => {
    if (resolvedValue == null) return 0
    if (Array.isArray(resolvedValue)) return resolvedValue.length
    if (typeof resolvedValue === 'object') return Object.keys(resolvedValue).length
    return 1
  }, [resolvedValue])

  const largePayload = useMemo(() => isLargePayload(resolvedValue), [resolvedValue])
  // Arrays: open the array itself only. Objects: open the object and its
  // immediate children (usually {main: [...]}) but stop before the records.
  const effectiveDepth = largePayload
    ? Math.min(defaultExpandDepth, Array.isArray(resolvedValue) ? 1 : 2)
    : defaultExpandDepth

  if (resolvedValue == null || (typeof resolvedValue === 'object' && !Object.keys(resolvedValue).length)) {
    return <p className="hint jt-empty">empty</p>
  }

  return (
    <div className="json-tree-container">
      {showToolbar && (
        <div className="jt-toolbar">
          <span
            className="jt-count-badge"
            title={largePayload ? 'Large payload auto-collapsed so the page stays responsive. Expand a record or use Expand all.' : undefined}
          >
            {totalCount} {Array.isArray(resolvedValue) ? (totalCount === 1 ? 'item' : 'items') : (totalCount === 1 ? 'key' : 'keys')}
            {largePayload && <span style={{ color: 'var(--muted)', fontWeight: 400 }}> · auto-collapsed</span>}
          </span>
          <div className="jt-toolbar-actions">
            <button
              type="button"
              className="jt-tool-btn"
              onClick={() => setExpandAll(true)}
              disabled={largePayload}
              title={largePayload ? 'Expand all is disabled for large payloads — use Browse data or Download' : 'Expand all nodes'}
            >
              Expand all
            </button>
            <button
              type="button"
              className="jt-tool-btn"
              onClick={() => setExpandAll(false)}
              title="Collapse all nodes"
            >
              Collapse all
            </button>
            <button
              type="button"
              className="jt-tool-btn"
              onClick={handleCopyAll}
              disabled={largePayload}
              title={largePayload ? 'Copy is disabled for large payloads - use Download instead' : 'Copy complete JSON'}
            >
              {copiedAll ? '✓ Copied' : 'Copy JSON'}
            </button>
          </div>
        </div>
      )}
      <div className="json-tree">
        <Node
          label={null}
          value={resolvedValue}
          depth={0}
          search={search}
          path="$json"
          forceOpen={expandAll}
          defaultExpandDepth={effectiveDepth}
          initialChunkLimit={largePayload ? Math.min(initialChunkLimit, 50) : initialChunkLimit}
          allowInsert={allowInsert}
        />
      </div>
    </div>
  )
}

export default memo(JsonTree)
