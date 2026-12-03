# Accessibility Audit - 2026-11-23

**Scope:** automated axe-core audit, keyboard-focus check, and authenticated tab-order pass
and nine authenticated surfaces (overview, workflows, integrations, AI,
executions, approvals, credentials, monitoring, help).

**Tooling:** `@axe-core/playwright` with tags `wcag2a`, `wcag2aa`, `wcag21a`,
`wcag21aa`, `wcag22aa`; Chromium; Playwright.

## Result

- **0 critical or serious violations** on the login page.
- **0 critical or serious violations** across all nine authenticated surfaces.
- Keyboard Tab from the login page moves focus to an interactive control with a
  visible focus indicator.

The repeatable check is `frontend/tests/e2e/accessibility.spec.ts`.

## Tab-order pass (201-25)
26-1
The accessibility spec now has **5/5 passing tests**, including an 8-step
keyboard Tab pass on all nine authenticated surfaces (overview, workflows,
integrations, AI, executions, approvals, credentials, monitoring, help). Each
surface exposes at least three distinct focusable controls and focus does not
fall back to the document body in the first three steps. This is a page-level
smoke check; modal/drawer focus traps and screen-reader announcements still
need the manual review below.

## Fixes applied

- Raised muted text and table-header contrast; replaced the low-contrast primary
  gradient with the accessible accent color.
- Fixed the sidebar brand mark’s ARIA role so `aria-label` is permitted.
- Made the topbar search accessible name include its visible text.
- Added accessible names to AI model/RAG/credential selects.
- Added explicit contrast for the sidebar account email and connector metadata.

## Modal focus trap (2026-11-25)

The OpenAPI import modal previously let keyboard focus escape on the first Tab.
The modal now has `role="dialog"`, `aria-modal="true"`, an accessible title,
autofocus on the close control, and a Tab/Shift+Tab focus loop. The new test
opens the modal, presses Tab eight times, asserts focus stays inside, and closes
with Escape. This test caught the original defect and passes after the fix.

## Remaining manual checks

This is **not** a WCAG 2.2 AA certification. Still required:

- screen-reader walkthrough (NVDA on Windows, VoiceOver on macOS);
- focus-trap review for modals/drawers (page-level tab order is now automated);
- 200% zoom/reflow and reduced-motion review;
- review of dynamic state announcements (execution status, queue changes);
- independent accessibility review if the client requires one.

The gate remains **IN PROGRESS** until those manual checks are completed.
