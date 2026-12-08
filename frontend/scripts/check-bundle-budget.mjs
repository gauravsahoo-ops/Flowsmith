#!/usr/bin/env node
// Bundle-size regression guard. Runs automatically after `npm run build`
// (postbuild) and fails the build when initial assets exceed the budget.
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { gzipSync } from 'node:zlib'

const dist = new URL('../dist/', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1')
const assetsDir = join(dist, 'assets')
const html = readFileSync(join(dist, 'index.html'), 'utf8')
const referenced = [...new Set(
  [...html.matchAll(/\/assets\/([^"']+)/g)].map((match) => match[1]),
)]
const files = readdirSync(assetsDir).map((name) => ({
  name,
  bytes: statSync(join(assetsDir, name)).size,
}))

const initial = referenced
  .map((name) => files.find((file) => file.name === name))
  .filter(Boolean)
const isRuntime = (file) => !/monaco|worker/i.test(file.name)
const heavyJs = files.filter((file) => file.name.endsWith('.js') && isRuntime(file))
const css = files.filter((file) => file.name.endsWith('.css'))
const sum = (list) => list.reduce((total, file) => total + file.bytes, 0)
const gzip = (list) => list.reduce(
  (total, file) => total + gzipSync(readFileSync(join(assetsDir, file.name))).length,
  0,
)

const initialJs = initial.filter((file) => file.name.endsWith('.js'))
const initialCss = initial.filter((file) => file.name.endsWith('.css'))
const largestJs = Math.max(0, ...heavyJs.map((file) => file.bytes))
const largestCss = Math.max(0, ...css.map((file) => file.bytes))

const checks = [
  ['initial JS', sum(initialJs), 850_000],
  ['initial CSS', sum(initialCss), 450_000],
  ['all non-Monaco JS', sum(heavyJs), 2_600_000],
  ['all CSS', sum(css), 800_000],
  ['largest non-Monaco chunk', largestJs, 340_000],
  ['largest CSS chunk', largestCss, 405_000],
]

const kb = (bytes) => `${(bytes / 1024).toFixed(1)} KiB`
console.log('\nBundle budget')
console.log(`  initial transfer: ${kb(sum(initialJs) + sum(initialCss))} raw, ${kb(gzip(initial) )} gzip`)
for (const [label, actual, limit] of checks) {
  console.log(`  ${actual <= limit ? 'PASS' : 'FAIL'}  ${label}: ${kb(actual)} / ${kb(limit)}`)
}

const failures = checks.filter(([, actual, limit]) => actual > limit)
if (failures.length) {
  console.error(`\n${failures.length} bundle budget check(s) failed.`)
  process.exit(1)
}
