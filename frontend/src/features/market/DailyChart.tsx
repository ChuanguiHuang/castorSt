import { useEffect, useMemo, useRef, useState, type PointerEvent, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { RefreshCw, X } from 'lucide-react'
import { Button, Notice } from '../../components/ui/controls'
import { request, type Quote } from './api'
import { indicators, withQuote, type Bar, type Candle } from './daily'
import './daily.css'

type Line = 'ma5' | 'ma10' | 'ma20' | 'upper' | 'lower'
type Props = { row: Quote, day: string, offline: boolean, close: () => void, children: ReactNode }
type PlotProps = {
  bars: Candle[], digits: number, ma: boolean, boll: boolean,
  index: number | null, inspect: (index: number | null) => void
}

function Plot({ bars, digits, ma, boll, index, inspect }: PlotProps) {
  const svg = useRef<SVGSVGElement>(null)
  const [size, resize] = useState({ width: 0, height: 0 })
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => resize(entry.contentRect))
    observer.observe(svg.current!)
    return () => observer.disconnect()
  }, [])
  const { width, height } = size
  const right = width - (digits === 3 ? 52 : 66)
  const bottom = height - 30
  const step = (right - 6) / Math.max(12, bars.length)
  const x = (i: number) => right - (bars.length - i - 0.5) * step
  const lines: Line[] = []
  if (ma) lines.push('ma5', 'ma10')
  if (ma || boll) lines.push('ma20')
  if (boll) lines.push('upper', 'lower')
  const values = bars.flatMap(b => [b.low, b.high, ...lines.flatMap(k => b[k] ?? [])])
  const min = Math.min(...values), max = Math.max(...values)
  const padding = Math.max((max - min) * 0.08, 3 * 10 ** -digits)
  const top = max + padding, range = top - (min - padding)
  const y = (v: number) => 12 + (top - v) / range * (bottom - 12)
  const ticks = Math.max(2, Math.min(6, Math.floor((bottom - 12) / 55)))
  const every = Math.max(1, Math.ceil(76 / step))
  const current = bars[index ?? bars.length - 1] ?? bars[bars.length - 1]
  const [cursor, setCursor] = useState<number>()
  function track(event: PointerEvent<SVGSVGElement>) {
    const box = event.currentTarget.getBoundingClientRect()
    const n = Math.round((event.clientX - box.left - x(0)) / step)
    inspect(Math.max(0, Math.min(bars.length - 1, n)))
    setCursor(Math.max(12, Math.min(bottom, event.clientY - box.top)))
  }
  const guide = index != null && cursor != null ? cursor : y(current.close)
  const guidePrice = top - (guide - 12) / (bottom - 12) * range
  const guideColor = index != null ? 'var(--slate)' : current.close >= current.open ? 'var(--gain)' : 'var(--loss)'
  return <svg className="daily-plot" ref={svg} tabIndex={0} role="slider" aria-label="日 K 逐日查看"
    aria-valuemin={1} aria-valuemax={bars.length} aria-valuenow={(index ?? bars.length - 1) + 1}
    aria-valuetext={current.day + ' 收盘 ' + current.close.toFixed(digits)}
    onPointerDown={track} onPointerMove={track}
    onPointerLeave={e => { if (e.pointerType === 'mouse') inspect(null) }} onBlur={() => inspect(null)}
    onKeyDown={e => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
      e.preventDefault()
      setCursor(undefined)
      const next = (index ?? bars.length - 1) + (e.key === 'ArrowLeft' ? -1 : 1)
      inspect(Math.max(0, Math.min(bars.length - 1, next)))
    }}>
    {right > 100 && bottom > 80 && <>
      {Array.from({ length: ticks + 1 }, (_, i) => {
        const v = top - range * i / ticks
        return <g key={i}>
          <line x1={0} x2={right} y1={y(v)} y2={y(v)} stroke="var(--rule)"/>
          {Math.abs(guide - y(v)) > 16 && <text x={width - 4} y={y(v) + 4} textAnchor="end">{v.toFixed(digits)}</text>}
        </g>
      })}
      {bars.map((b, i) => (bars.length - 1 - i) % every === 0 && x(i) >= 24 &&
        <g key={b.day}>
          <line x1={x(i)} x2={x(i)} y1={12} y2={bottom} stroke="var(--rule)" strokeDasharray="3 4"/>
          <text x={x(i)} y={bottom + 20} textAnchor="middle">{b.day.slice(5).replace('-', '/')}</text>
        </g>)}
      {bars.map((b, i) => {
        const color = b.close >= b.open ? 'var(--gain)' : 'var(--loss)'
        const w = Math.max(1, Math.min(15, step * 0.65))
        return <g key={b.day} stroke={color}>
          <line x1={x(i)} x2={x(i)} y1={y(b.high)} y2={y(b.low)}/>
          <rect x={x(i) - w / 2} width={w} y={y(Math.max(b.open, b.close))}
            height={Math.max(0.65, Math.abs(y(b.close) - y(b.open)))}
            fill={b.close > b.open && w > 2 ? 'var(--paper)' : color}/>
        </g>
      })}
      {lines.map(k => <polyline key={k} fill="none" stroke={'var(--' + k + ')'}
        strokeWidth={k === 'upper' || k === 'lower' ? 1.15 : 1.45} strokeLinejoin="round"
        points={bars.map((b, i) => b[k] == null ? '' : x(i) + ',' + y(b[k])).join(' ')}/>)}
      {index != null && <g>
        <line x1={x(index)} x2={x(index)} y1={12} y2={bottom} stroke="var(--faint)" strokeDasharray="4 3"/>
        <circle cx={x(index)} cy={y(current.close)} r={3.5} fill="var(--ink)" stroke="var(--paper)"/>
      </g>}
      <line x2={right} y1={guide} y2={guide} stroke={guideColor} strokeDasharray="4 3" opacity={0.7}/>
      <rect x={right + 2} y={guide - 10} width={width - right - 2} height={20} rx={4} fill={guideColor}/>
      <text x={(right + width) / 2} y={guide + 4} textAnchor="middle" style={{fill:'var(--paper)'}}>
        {guidePrice.toFixed(digits)}
      </text>
    </>}
  </svg>
}

function DailySeries({ bars, digits }: { bars: Candle[], digits: number }) {
  const [count, setCount] = useState(() => matchMedia('(max-width: 760px)').matches ? 60 : 120)
  const [ma, showMa] = useState(true)
  const [boll, showBoll] = useState(true)
  const [index, inspect] = useState<number | null>(null)
  const visible = bars.slice(-count)
  const cursor = index != null && index < visible.length ? index : null
  const i = cursor ?? visible.length - 1
  const b = visible[i]
  const previous = bars[bars.length - visible.length + i - 1]?.close
  const change = previous ? (b.close / previous - 1) * 100 : null
  const price = useMemo(() => new Intl.NumberFormat('zh-CN', {
    useGrouping: false, minimumFractionDigits: digits, maximumFractionDigits: digits,
  }), [digits])
  const format = (v: number | null) => v == null ? '—' : price.format(Number(v.toPrecision(14)))
  function item(key: Line, label: string) {
    return <span style={{color:'var(--' + key + ')'}}>{label} <b>{format(b[key])}</b></span>
  }
  return <>
    <div className="daily-stats">
      <div>
        <time>{b.day}</time>
        <span>开 <b>{format(b.open)}</b></span><span>高 <b>{format(b.high)}</b></span>
        <span>低 <b>{format(b.low)}</b></span><span>收 <b>{format(b.close)}</b></span>
        {change != null && <b className={change > 0 ? 'up' : change < 0 ? 'down' : ''}>
          {change > 0 ? '+' : ''}{change.toFixed(2)}%</b>}
      </div>
      <div className="segmented" aria-label="日 K 显示范围">
        {[30, 60, 120].map(n => <button key={n} aria-pressed={count === n}
          onClick={() => { setCount(n); inspect(null) }}>{n}日</button>)}
      </div>
    </div>
    <div className="daily-legend">
      <div data-active={ma}>
        <button aria-pressed={ma} onClick={() => showMa(!ma)}>MA</button>
        {item('ma5', 'MA5')}{item('ma10', 'MA10')}{item('ma20', 'MA20')}
      </div>
      <div data-active={boll}>
        <button aria-pressed={boll} onClick={() => showBoll(!boll)}
          title="20 日收盘均价，上下轨为中轨加减两倍总体标准差">BOLL</button>
        {item('upper', '上轨')}{item('ma20', '中轨')}{item('lower', '下轨')}
      </div>
    </div>
    <Plot bars={visible} digits={digits} ma={ma} boll={boll} index={cursor} inspect={inspect}/>
    <div className="daily-caption">
      <span>{visible[0].day} 至 {visible.at(-1)!.day} · {visible.length} 根</span>
      <span>BOLL (20, 2)</span>
    </div>
  </>
}

export function QuoteChart({ row, day, offline, close, children }: Props) {
  const [daily, setDaily] = useState(false)
  const client = useQueryClient()
  const queryKey = useMemo(() => ['market', 'daily-bars', row.thscode, day], [row.thscode, day])
  const query = useQuery({
    queryKey, enabled: daily,
    queryFn: ({ signal }) => request<Bar[]>('daily-bars?thscode=' + encodeURIComponent(row.thscode), { signal }),
    gcTime: 0, retry: false, refetchOnWindowFocus: false,
  })
  // Update only the open chart. A failed poll must not roll back today's candle.
  const latest = useMemo(() => !query.data || offline ? query.data : withQuote(query.data, row, day),
    [query.data, row, day, offline])
  useEffect(() => {
    if (latest && latest !== query.data) client.setQueryData(queryKey, latest)
  }, [client, queryKey, latest, query.data])
  const bars = useMemo(() => indicators(latest ?? []), [latest])
  const last = bars.at(-1)
  const differs = last?.day === day && row.last_price != null && last.close !== row.last_price
  return <section className="daily-chart" aria-label={daily ? '日 K 线图' : '当日分时图'}>
    <header>
      <div><h2>{row.name || row.thscode}</h2><span>{row.thscode}</span>
        {daily && <span className="daily-label">前复权</span>}</div>
      <div className="segmented chart-select" aria-label="图表类型">
        <button aria-pressed={!daily} onClick={() => setDaily(false)}>分时</button>
        <button aria-pressed={daily} onClick={() => setDaily(true)}>日 K</button>
      </div>
      {daily && <Button title="刷新日 K" disabled={query.isFetching} onClick={() => void query.refetch()}>
        <RefreshCw size={14} className={query.isFetching ? 'animate-spin' : ''}/>
      </Button>}
      <Button title="关闭图表" onClick={close}><X size={18}/></Button>
    </header>
    {!daily ? children : query.error ? <Notice error={query.error} retry={query.refetch}/> :
      query.isPending ? <div className="loading">正在加载日 K…</div> :
      !bars.length ? <div className="loading">暂无日 K 数据</div> :
      <DailySeries key={row.thscode} bars={bars} digits={row.asset_type === 'fund-etf' ? 3 : 2}/>}
    {daily && !query.error && differs && <div className="daily-note" role="status">
      日 K 和自选列表分开更新，当前价格暂不一致。
    </div>}
  </section>
}
