import { useEffect, useId, useRef, useState, type PointerEvent } from 'react'
import { Notice } from '../../components/ui/controls'
import { useSamples, type Point, type Quote } from './api'
import { clockLabel, sampleLabel, segments, tradingOffset } from './intraday'
import './intraday.css'

type Prices = { row: Quote, points: Point[] }
type TraceProps = {
  points: Point[], color: string, bottom: number, small?: boolean,
  x: (minute: number) => number, y: (price: number) => number
}

function colorFor(row: Quote, price: number) {
  const move = row.prev_price ? price - row.prev_price : row.price_change ?? 0
  return move > 0 ? 'var(--gain)' : move < 0 ? 'var(--loss)' : 'var(--slate)'
}

function Trace({ points, color, x, y, bottom, small }: TraceProps) {
  const id = useId()
  const last = points[points.length - 1]
  return <>
    <defs>
      <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
        <stop stopColor={color} stopOpacity={small ? 0.23 : 0.14}/>
        <stop offset="1" stopColor={color} stopOpacity={0.015}/>
      </linearGradient>
    </defs>
    {segments(points).map(run => {
      const start = x(run[0][0])
      if (run.length === 1) return <circle key={run[0][0]} cx={start} cy={y(run[0][1])} r={1.6} fill={color}/>
      const path = 'M' + run.map(([m, p]) => x(m).toFixed(2) + ' ' + y(p).toFixed(2)).join(' L')
      return <g key={run[0][0]}>
        <path d={path + ' V' + bottom + ' H' + start + ' Z'} fill={'url(#' + id + ')'}/>
        <path d={path} stroke={color} strokeWidth={small ? 1.45 : 1.9} fill="none"
          strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke"/>
      </g>
    })}
    {!small && <circle cx={x(last[0])} cy={y(last[1])} r={4} fill={color} stroke="var(--paper)" strokeWidth={1.5}/>}
  </>
}

export function Sparkline({ row, points }: Prices) {
  if (!points.length) return <span className="spark-empty" aria-hidden>—</span>
  const values = points.map(p => p[1])
  const min = Math.min(...values), range = Math.max(...values) - min
  const start = tradingOffset(points[0][0]), span = tradingOffset(points.at(-1)![0]) - start
  const x = (m: number) => span ? 3 + (tradingOffset(m) - start) / span * 104 : 55
  const y = (p: number) => range ? 29 - (p - min) / range * 25 : 18
  return <svg className="sparkline" viewBox="0 0 110 36" preserveAspectRatio="none" aria-hidden>
    <Trace points={points} color={colorFor(row, values.at(-1)!)} x={x} y={y} bottom={36} small/>
  </svg>
}

export function IntradayChart({ row, day, live }: { row: Quote, day: string, live: boolean }) {
  const query = useSamples(day, row.thscode, live)
  if (query.isPending) return <div className="loading">正在加载分时…</div>
  if (query.error && !query.data?.length) return <Notice error={query.error} retry={query.refetch}/>
  return <>
    <SampleChart row={row} day={day} points={query.data ?? []}/>
    {query.error && <div className="daily-note" role="status">分时更新暂时中断，已保留上次行情。</div>}
  </>
}

function SampleChart({ row, points, day }: Prices & { day: string }) {
  const svg = useRef<SVGSVGElement>(null)
  const [{ width, height }, resize] = useState({ width: 0, height: 0 })
  const [selected, select] = useState<number>()
  const hasPoints = points.length > 0
  useEffect(() => {
    if (!svg.current) return
    const observer = new ResizeObserver(([entry]) => resize(entry.contentRect))
    observer.observe(svg.current)
    return () => observer.disconnect()
  }, [hasPoints])
  if (!hasPoints) return <div className="loading">暂无当日分时数据</div>
  const digits = row.asset_type === 'fund-etf' ? 3 : 2
  const latest = points[points.length - 1]
  const index = selected == null ? points.length - 1 : Math.min(selected, points.length - 1)
  const [minute, price] = points[index]
  const prev = row.prev_price && row.prev_price > 0 ? row.prev_price : null
  const base = prev ?? points[0][1]
  const move = (p: number) => {
    if (!prev) return '—'
    const pct = (p / prev - 1) * 100
    return (pct > 0 ? '+' : '') + pct.toFixed(2) + '%'
  }
  const left = Math.max(45, base.toFixed(digits).length * 7 + 10)
  const right = width - (prev ? 59 : 8), bottom = height - 30, top = 14
  const half = height < 315 ? 2 : 3
  const tick = 10 ** -digits
  const extent = Math.max(...points.map(p => Math.abs(p[1] - base)))
  const step = Math.max(1, Math.ceil(extent * 1.09 / (half * tick))) * tick
  const x = (m: number) => left + tradingOffset(m) / 240 * (right - left)
  const y = (p: number) => top + (1 - (p - base) / (step * half)) * (bottom - top) / 2
  const ticks = right - left < 300 ? [570, 690, 900] : [570, 630, 690, 840, 900]
  const color = colorFor(row, price)
  function track(event: PointerEvent<SVGSVGElement>) {
    const px = event.clientX - event.currentTarget.getBoundingClientRect().left
    const distance = (p: Point) => Math.abs(x(p[0]) - px)
    const nearest = points.reduce((i, p, j) => distance(p) <= distance(points[i]) ? j : i, 0)
    select(distance(points[nearest]) <= Math.max(5, (right - left) / 240) ? nearest : undefined)
  }
  return <>
    <div className="intraday-stats">
      <strong style={{color}}>{price.toFixed(digits)}</strong>
      {prev && <b style={{color}}>{move(price)}</b>}
      <time>{sampleLabel(minute)}</time>
      {prev && <span>昨收 {prev.toFixed(digits)}</span>}
    </div>
    <svg className="daily-plot intraday-plot" ref={svg} tabIndex={0} role="slider" aria-label="分时逐点查看"
      aria-valuemin={1} aria-valuemax={points.length} aria-valuenow={index + 1}
      aria-valuetext={sampleLabel(minute) + ' 价格 ' + price.toFixed(digits) + ' ' + move(price)}
      onPointerMove={track} onPointerDown={track}
      onPointerLeave={e => { if (e.pointerType === 'mouse') select(undefined) }}
      onBlur={() => select(undefined)}
      onKeyDown={e => {
        if (!['ArrowLeft', 'ArrowRight', 'End', 'Home'].includes(e.key)) return
        e.preventDefault()
        if (e.key === 'Home') select(0)
        else if (e.key === 'End') select(undefined)
        else select(Math.max(0, Math.min(points.length - 1, index + (e.key === 'ArrowLeft' ? -1 : 1))))
      }}>
      {right > left && bottom > top && <>
        {Array.from({ length: half * 2 + 1 }, (_, i) => {
          const p = base + (half - i) * step
          const fill = !prev || i === half ? 'var(--slate)' : colorFor(row, p)
          return <g key={i}>
            <line x1={left} x2={right} y1={y(p)} y2={y(p)}
              stroke={i === half && prev ? 'var(--faint)' : 'var(--rule)'} strokeDasharray={i === half && prev ? '4 4' : undefined}/>
            <text x={left - 8} textAnchor="end" y={y(p) + 4} style={{fill}}>{p.toFixed(digits)}</text>
            {prev && <text x={width - 1} textAnchor="end" y={y(p) + 4} style={{fill}}>{move(p)}</text>}
          </g>
        })}
        {ticks.map(m => <g key={m}>
          <line x1={x(m)} x2={x(m)} y1={top} y2={bottom} stroke="var(--rule)" strokeDasharray="3 4"/>
          <text x={x(m)} y={bottom + 21} textAnchor="middle">{m === 690 ? '11:30 / 13:00' : clockLabel(m)}</text>
        </g>)}
        <Trace points={points} color={colorFor(row, latest[1])} x={x} y={y} bottom={bottom}/>
        {selected != null && <g>
          <line x1={x(minute)} x2={x(minute)} y1={top} y2={bottom} stroke="var(--slate)" strokeDasharray="3 3"/>
          <line x1={left} x2={right} y1={y(price)} y2={y(price)} stroke="var(--faint)" strokeDasharray="3 3"/>
          <circle cx={x(minute)} cy={y(price)} r={4.5} fill={color} stroke="var(--paper)" strokeWidth={1.5}/>
        </g>}
      </>}
    </svg>
    <div className="daily-caption">
      <span>{day} · {points.length.toLocaleString('zh-CN')} 个采样点</span>
      <span>{points[0][0] >= 571 ? sampleLabel(points[0][0]) + ' 起有数据' : '北京时间'}</span>
    </div>
  </>
}
