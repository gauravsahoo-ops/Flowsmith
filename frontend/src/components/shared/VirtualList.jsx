import { useLayoutEffect, useRef, useState } from 'react'
import { virtualRange } from '../../utils/virtualRange'

/**
 * Fixed-row virtual list. Only the visible rows are mounted, so lists with
 * thousands of steps keep a constant DOM size and a smooth scrollbar.
 */
export default function VirtualList({
  items = [],
  rowHeight = 48,
  height = '70vh',
  overscan = 6,
  getKey = (item, index) => index,
  renderRow,
  className = '',
  style,
  ariaLabel,
}) {
  const ref = useRef(null)
  const [scrollTop, setScrollTop] = useState(0)
  const [viewport, setViewport] = useState(0)

  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return undefined
    const measure = () => setViewport(el.clientHeight)
    measure()
    if (typeof ResizeObserver === 'undefined') return undefined
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    return () => observer.disconnect()
  }, [])

  const range = virtualRange({
    scrollTop,
    viewportHeight: viewport,
    rowHeight,
    count: items.length,
    overscan,
  })
  const visible = items.slice(range.start, range.end)

  return (
    <div
      ref={ref}
      className={className}
      style={{ height, overflowY: 'auto', overflowX: 'hidden', ...style }}
      onScroll={(event) => setScrollTop(event.currentTarget.scrollTop)}
      role="list"
      aria-label={ariaLabel}
    >
      <div style={{ paddingTop: range.topPad, paddingBottom: range.bottomPad }}>
        {visible.map((item, index) => {
          const absoluteIndex = range.start + index
          return (
            <div
              key={getKey(item, absoluteIndex)}
              role="listitem"
              style={{ height: rowHeight, overflow: 'hidden' }}
            >
              {renderRow(item, absoluteIndex)}
            </div>
          )
        })}
      </div>
    </div>
  )
}
