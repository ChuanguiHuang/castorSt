import type { Point, Quote } from './api'

// Shanghai clock minutes. The ends of the two sessions meet at x = 120.
export const tradingOffset = (minute: number) => minute < 780 ? minute - 570 : minute - 660
const pad = (value: number) => String(value).padStart(2, '0')
export function clockLabel(minute: number) {
  return pad(Math.floor(minute / 60)) + ':' + pad(Math.floor(minute) % 60)
}

export const sampleLabel = (minute: number) =>
  clockLabel(minute) + ':' + pad(Math.floor(Math.round(minute * 60000) / 1000) % 60)

export type SampleBatch = { day: string, offset: number, points: [sourceMs: number, price: number][] }

export function appendSamples(previous: Point[], batch: SampleBatch, day: string): Point[] {
  if (batch.day !== day) return []
  const prefix = batch.offset === 0 ? [] : previous
  if (!batch.points.length) return prefix
  const added = batch.points.map(([stamp, price]): Point => {
    // Fractional Shanghai minutes retain milliseconds. Plot the closing refresh at 15:00.
    const minute = ((stamp + 8 * 3600000) % 86400000) / 60000
    return [Math.min(minute, 900), price]
  })
  return prefix.concat(added)
}

export function withLatest(points: Point[], row: Quote): Point[] {
  const { minute, last_price: price } = row
  if (row.stale || minute == null || !price || !Number.isFinite(price) || price <= 0) return points
  const last = points.at(-1)
  if (last && (minute < last[0] || (minute === last[0] && price === last[1]))) return points
  return [...(last?.[0] === minute ? points.slice(0, -1) : points), [minute, price]]
}

// An outage must not look like a trade between two distant samples.
export function segments(points: Point[]) {
  const runs: Point[][] = []
  for (const point of points) {
    const run = runs.at(-1)
    if (!run || point[0] - run[run.length - 1][0] > 1) runs.push([point])
    else run.push(point)
  }
  return runs
}
