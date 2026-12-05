/**
 * Compute the visible slice for a fixed-row virtual list.
 *
 * Returns a range plus the vertical padding needed to preserve scroll height.
 * Kept pure so the scroll math is testable without a DOM.
 */
export function virtualRange({
  scrollTop = 0,
  viewportHeight = 0,
  rowHeight = 1,
  count = 0,
  overscan = 6,
}) {
  const height = Math.max(1, rowHeight)
  const total = Math.max(0, count)
  const visible = Math.max(1, Math.ceil(viewportHeight / height))
  const start = Math.min(
    Math.max(0, total - 1),
    Math.max(0, Math.floor(scrollTop / height) - overscan),
  )
  const end = Math.min(total, start + visible + overscan * 2)
  return {
    start,
    end,
    visibleCount: Math.max(0, end - start),
    topPad: start * height,
    bottomPad: Math.max(0, total - end) * height,
  }
}
