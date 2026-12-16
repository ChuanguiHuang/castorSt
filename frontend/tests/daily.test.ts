import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { Quote } from '../src/features/market/api'
import { indicators, withQuote, type Bar } from '../src/features/market/daily'

function bar(close: number, day = '2026-12-16'): Bar {
  return { day, open: close, high: close, low: close, close, volume: 100 }
}

test('moving windows start at a full period and use the population standard deviation', () => {
  const series = indicators(Array.from({ length: 140 }, (_, i) => bar(i + 1)))
  assert.equal(series[3].ma5, null)
  assert.equal(series[8].ma10, null)
  assert.equal(series[18].ma20, null)
  assert.equal(series[18].upper, null)
  assert.equal(series[18].lower, null)
  const first = series[19]
  assert.deepEqual([first.ma5, first.ma10, first.ma20], [18, 15.5, 10.5])
  assert.equal(first.upper, 10.5 + Math.sqrt(133))
  assert.equal(first.lower, 10.5 - Math.sqrt(133))
  const visible = series.slice(-120)
  assert.equal(visible[0].ma20, 11.5)
  assert.equal(visible.at(-1)?.ma20, 130.5)
})

test('flat ETF prices give coincident Bollinger bands without rounding the input', () => {
  const last = indicators(Array(20).fill(bar(1.237))).at(-1)!
  for (const v of [last.ma5, last.ma10, last.ma20, last.upper, last.lower]) {
    assert.ok(v != null && Math.abs(v - 1.237) < 1e-12)
  }
})

test('a fresh Shanghai quote updates one candle and its indicators without mutating history', () => {
  const day = '2026-12-16'
  const quote: Quote = { thscode: '600519.SH', name: '贵州茅台', asset_type: 'a-share',
    source_time: Date.parse(day + 'T10:00:00+08:00'), stale: false, open_price: 10, high_price: 12,
    low_price: 9, last_price: 11, volume: 101 }
  const history = Array.from({ length: 19 }, (_, i) => bar(10,
    new Date(Date.UTC(2026, 11, i - 3)).toISOString().slice(0, 10)))
  const today = [...history, bar(10)]
  const merged = withQuote(today, quote, day)
  assert.deepEqual(withQuote(history, quote, day), merged)
  assert.equal(merged.length, 20)
  assert.equal(merged.at(-1)?.close, 11)
  assert.equal(today.at(-1)?.close, 10)
  assert.equal(indicators(merged).at(-1)?.ma20, 10.05)
  assert.equal(withQuote(merged, quote, day), merged)
  for (const patch of [{ stale: true }, { volume: 95 }, { volume: Infinity }, { high_price: 10 }, { source_time: undefined },
    { source_time: Date.parse(day + 'T16:05:00Z') }]) {
    assert.equal(withQuote(today, { ...quote, ...patch }, day), today)
  }
})
