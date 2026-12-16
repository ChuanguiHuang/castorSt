import type { Quote } from './api'

export type Bar = {
  day: string, open: number, high: number, low: number, close: number, volume: number
}

const tradingDate = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' })

// A daily response can be newer than Redis. Never replace it with a smaller
// cumulative volume or append a stale quote from a different trading day.
export function withQuote(bars: Bar[], row: Quote, day: string) {
  const { open_price: open, high_price: high, low_price: low, last_price: close, volume } = row
  if (row.stale || !row.source_time || !Number.isFinite(row.source_time) || tradingDate.format(row.source_time) !== day ||
    !open || !high || !low || !close || !volume || volume <= 0 || low <= 0 ||
    ![open, high, low, close, volume].every(Number.isFinite) ||
    low > Math.min(open, close) || high < Math.max(open, close)) return bars
  const last = bars.at(-1)
  if (last && (last.day > day || (last.day === day && volume <= last.volume))) return bars
  return [...(last?.day === day ? bars.slice(0, -1) : bars), { day, open, high, low, close, volume }]
}

// Compute before cropping the visible range. The middle Bollinger band is MA20.
export function indicators(bars: Bar[]) {
  return bars.map((bar, i) => {
    const closes = bars.slice(Math.max(0, i - 19), i + 1).map(b => b.close)
    const ma = (n: number) => closes.length < n ? null : closes.slice(-n).reduce((s, x) => s + x, 0) / n
    const ma20 = ma(20)
    const width = ma20 == null ? 0 : 2 * Math.sqrt(closes.reduce((s, x) => s + (x - ma20) ** 2, 0) / 20)
    return { ...bar, ma5: ma(5), ma10: ma(10), ma20,
      upper: ma20 == null ? null : ma20 + width, lower: ma20 == null ? null : ma20 - width }
  })
}

export type Candle = ReturnType<typeof indicators>[number]
