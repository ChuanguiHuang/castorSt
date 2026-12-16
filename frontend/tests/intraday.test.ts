import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { Point, Quote } from '../src/features/market/api'
import { appendSamples, clockLabel, sampleLabel, segments, tradingOffset, withLatest } from '../src/features/market/intraday'

const row: Quote = { thscode: '588170.SH', name: '科创半导体ETF华夏', asset_type: 'fund-etf',
  stale: false, minute: 780, last_price: 0.815 }

test('Shanghai session coordinates omit the lunch break and preserve both clock labels', () => {
  assert.deepEqual([570, 630, 690, 780, 840, 900].map(tradingOffset), [0, 60, 120, 120, 180, 240])
  assert.deepEqual([570, 690, 780, 900].map(clockLabel), ['09:30', '11:30', '13:00', '15:00'])
})

test('missing minutes, lunch and a single isolated point are separate paths', () => {
  assert.deepEqual(segments([]), [])
  const data: Point[] = [[651, 12], [652, 13], [690, 14], [780, 11], [781, 11], [900, 12]]
  assert.deepEqual(segments(data).map(run => run.length), [2, 1, 2, 1])
})

test('detail keeps duplicate timestamps, millisecond resolution and the closing refresh', () => {
  const day = '2026-12-16'
  const t = Date.parse(day + 'T09:30:07.123+08:00')
  const first = appendSamples([], { day, offset: 0, points: [[t, 0.81], [t, 0.81]] }, day)
  const next = appendSamples(first, { day, offset: 2, points: [
    [t + 3000, 0.812], [Date.parse(day + 'T15:04:58+08:00'), 0.815],
  ] }, day)
  assert.deepEqual(next.map(([m]) => sampleLabel(m)), ['09:30:07', '09:30:07', '09:30:10', '15:00:00'])
  assert.equal(Math.round((first[0][0] - 570) * 60000), 7123)
  assert.equal(appendSamples(next, { day, offset: 4, points: [] }, day), next)
  assert.deepEqual(appendSamples(next, { day, offset: 0, points: [[t, 0.81]] }, day), first.slice(0, 1))
  assert.deepEqual(appendSamples(next, { day, offset: 4, points: [] }, '2026-12-17'), [])
})

test('quotes update the live endpoint without mutating the batch or backfilling gaps', () => {
  const data: Point[] = [[690, 0.809], [780, 0.810]]
  assert.deepEqual(withLatest(data, row), [[690, 0.809], [780, 0.815]])
  assert.equal(data[1][1], 0.810)
  assert.deepEqual(withLatest(data, { ...row, minute: 900 }), [...data, [900, 0.815]])
  assert.deepEqual(withLatest([], row), [[780, 0.815]])
  for (const change of [{ stale: true }, { minute: null }, { minute: 690 }, { last_price: -1 }]) {
    assert.equal(withLatest(data, { ...row, ...change }), data)
  }
})
