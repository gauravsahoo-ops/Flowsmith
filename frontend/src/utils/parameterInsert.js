// Shared bridge between data viewers (Input/Output/JSON trees) and the generic
// node parameter fields. Clicking or dragging a data path dispatches an event;
// the node editor inserts the resulting expression into the last-focused field.

export const PARAM_INSERT_EVENT = 'flowsmith:insert-parameter-variable'

const NON_TEXT_INPUT_TYPES = new Set([
  'checkbox',
  'radio',
  'file',
  'color',
  'range',
  'number',
  'date',
  'datetime-local',
  'month',
  'week',
  'time',
])

export function isEditableParameterField(el) {
  if (!el || typeof el !== 'object') return false
  if (el.isContentEditable) return true
  const tag = el.tagName
  if (tag !== 'INPUT' && tag !== 'TEXTAREA') return false
  if (el.disabled || el.readOnly) return false
  if (tag === 'INPUT' && NON_TEXT_INPUT_TYPES.has((el.type || '').toLowerCase())) return false
  return true
}

export function requestParameterInsert(expression) {
  if (typeof window === 'undefined' || !expression) return false
  const event = new CustomEvent(PARAM_INSERT_EVENT, {
    detail: { expression: String(expression) },
    bubbles: true,
    cancelable: true,
  })
  window.dispatchEvent(event)
  return event.defaultPrevented
}

export function insertExpressionIntoField(field, expression) {
  if (!isEditableParameterField(field) || !expression) return false
  const text = String(expression)

  if (field.isContentEditable) {
    field.focus()
    const selection = window.getSelection()
    if (selection && selection.rangeCount > 0) {
      const range = selection.getRangeAt(0)
      range.deleteContents()
      range.insertNode(document.createTextNode(text))
      range.collapse(false)
      selection.removeAllRanges()
      selection.addRange(range)
    } else {
      field.textContent = (field.textContent || '') + text
    }
    field.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: text }))
    return true
  }

  const tag = field.tagName
  const proto = tag === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype
  const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set
  if (!setter) return false

  const value = String(field.value ?? '')
  const start = typeof field.selectionStart === 'number' ? field.selectionStart : value.length
  const end = typeof field.selectionEnd === 'number' ? field.selectionEnd : value.length
  const next = value.slice(0, start) + text + value.slice(end)

  field.focus()
  setter.call(field, next)
  field.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: text }))
  field.dispatchEvent(new Event('change', { bubbles: true }))

  const caret = start + text.length
  window.requestAnimationFrame(() => {
    try {
      field.setSelectionRange(caret, caret)
    } catch {
      // Some input types do not expose setSelectionRange.
    }
  })
  return true
}
