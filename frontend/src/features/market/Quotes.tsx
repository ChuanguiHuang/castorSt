import { useEffect, useRef, useState } from 'react'
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronDown } from 'lucide-react'
import * as Dialog from '@radix-ui/react-dialog'
import { useMedia } from '../news/preferences'
import { useIntraday, type Point, type Quote } from './api'
import { QuoteChart } from './DailyChart'
import { IntradayChart, Sparkline } from './IntradayChart'
import { withLatest } from './intraday'

const columns = [
  ['name', '名称 / 代码'], ['last_price', '最新价'], ['price_change_ratio_pct', '涨跌幅'],
  ['turnover', '成交额'], ['price_change', '涨跌额'], ['volume', '成交量'],
  ['open_price', '今开'], ['high_price', '最高'], ['low_price', '最低'], ['prev_price', '昨收'],
] as const
type Key = typeof columns[number][0]
type Sort = { key: Key, asc: boolean }

function compare(a: Quote, b: Quote, { key, asc }: Sort) {
  const l = a[key], r = b[key]
  if (l == null || r == null) return Number(l == null) - Number(r == null)
  return (asc ? 1 : -1) * (typeof l === 'number' ? l - Number(r) : l.localeCompare(String(r), 'zh-CN'))
}

function display(key: Key, value: number | undefined, etf: boolean) {
  if (value == null) return '—'
  if (key === 'turnover' || key === 'volume') {
    const unit = key === 'volume' ? (etf ? '份' : '股') : ''
    return (value >= 1e8 ? (value / 1e8).toFixed(2) + '亿' :
      value >= 1e4 ? (value / 1e4).toFixed(2) + '万' : value.toLocaleString('zh-CN')) + unit
  }
  const plus = (key === 'price_change' || key === 'price_change_ratio_pct') && value > 0
  const percent = key === 'price_change_ratio_pct'
  return (plus ? '+' : '') + value.toFixed(etf && !percent ? 3 : 2) + (percent ? '%' : '')
}

function Value({ row, field }: { row: Quote, field: Exclude<Key, 'name'> }) {
  const value = row[field]
  const last = useRef(value)
  const node = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    const previous = last.current
    last.current = value
    if (field !== 'last_price' || previous == null || value == null || previous === value ||
        matchMedia('(prefers-reduced-motion: reduce)').matches) return
    node.current?.animate([{ background: value > previous ? '#de29342e' : '#05966930' },
      { background: 'transparent' }], { duration: 750 })
  }, [value, field])
  const sign = (row.price_change_ratio_pct ?? 0)
  const color = ['last_price', 'price_change', 'price_change_ratio_pct'].includes(field) ?
    sign > 0 ? 'up' : sign < 0 ? 'down' : '' : ''
  return <span ref={node} className={color} title={value == null ? undefined : String(value)}>
    {display(field, value, row.asset_type === 'fund-etf')}
  </span>
}

function QuoteRow({ row, points, selected, show }: {
  row: Quote, points: Point[], selected: boolean, show: () => void
}) {
  const [expanded, setExpanded] = useState(false)
  const name = <><strong title={row.name ?? undefined}>{row.name || row.thscode.slice(0, 6)}</strong>
    {row.stale && <small>延迟</small>}<span>{row.thscode}
      {row.asset_type === 'fund-etf' && <em className="etf-tag">ETF</em>}</span></>
  return <>
    <tr data-selected={selected}>
      <th scope="row">
        <div className="stock-link">
          <button className="full-stock" onClick={show} aria-pressed={selected}
            title={'查看分时和日 K · ' + (row.name || row.thscode)}>
            <span className="stock-copy">{name}</span>
            <Sparkline row={row} points={points}/>
          </button>
          <button className="compact-stock" onClick={() => setExpanded(!expanded)} aria-expanded={expanded}
            aria-label={'展开行情 · ' + (row.name || row.thscode)}><ChevronDown size={15}/></button>
        </div>
      </th>
      {columns.map(([field]) => field === 'name' ? null :
        <td key={field}>{field === 'last_price' && row.last_price == null ?
          <small>等待行情</small> : <Value field={field} row={row}/>}</td>)}
    </tr>
    {expanded && <tr className="compact-detail"><td colSpan={4}>
      <dl>{columns.slice(3).map(([field, title]) => field === 'name' ? null :
        <div key={field} className={field === 'turnover' ? 'compact-turnover' : undefined}>
          <dt>{title}</dt><dd><Value field={field} row={row}/></dd></div>)}</dl>
    </td></tr>}
  </>
}

export function QuotesTable({ rows, day, version, live, offline }: {
  rows: Quote[], day: string, version: string, live: boolean, offline: boolean
}) {
  const [sort, setSort] = useState<Sort>()
  const [code, setCode] = useState('')
  const mobile = useMedia('(max-width: 760px)')
  const lines = useIntraday(day, version, rows)
  const series = lines.data?.day === day ? lines.data.series : {}
  const points = (row: Quote) => withLatest(series[row.thscode] ?? [], row)
  const active = rows.find(row => row.thscode === code)
  const close = () => setCode('')
  useEffect(() => {
    if (!active && code) setCode('')
  }, [active, code])
  useEffect(() => {
    if (!code || mobile) return
    function escape(e: KeyboardEvent) {
      if (e.key === 'Escape' && !e.defaultPrevented && !document.querySelector('[role="dialog"]')) setCode('')
    }
    window.addEventListener('keydown', escape)
    return () => window.removeEventListener('keydown', escape)
  }, [code, mobile])
  function order(key: Key) {
    const asc = key === 'name'
    setSort(sort?.key !== key ? { key, asc } : sort.asc === asc ? { key, asc: !asc } : undefined)
  }
  const list = sort ? [...rows].sort((a, b) => compare(a, b, sort)) : rows
  const chart = active && <QuoteChart key={day + code} row={active} day={day} offline={offline} close={close}>
    <IntradayChart row={active} day={day} live={live}/>
  </QuoteChart>
  const table = <div className="quotes-scroll">
    <table aria-label="自选股票和 ETF 行情" className="quotes-table">
      <thead><tr>{columns.map(([field, label]) => {
        const active = sort?.key === field
        const Icon = !active ? ArrowUpDown : sort.asc ? ArrowUp : ArrowDown
        return <th key={field} scope="col" aria-sort={active ? sort.asc ? 'ascending' : 'descending' : 'none'}>
          <button onClick={() => order(field)} title={active ? '再次点击切换排序或恢复自选顺序' : '按' + label + '排序'}>
            {label}<Icon size={12}/>
          </button>
        </th>
      })}</tr></thead>
      <tbody>{list.map(row => <QuoteRow key={row.thscode} row={row} points={points(row)} selected={code === row.thscode}
        show={() => setCode(code === row.thscode ? '' : row.thscode)}/>)}</tbody>
    </table>
  </div>
  return <div className="quote-layout" data-split={!!active && !mobile}>
    {table}
    {mobile ? <Dialog.Root open={!!active} onOpenChange={open => { if (!open) close() }}>
      <Dialog.Portal>
        <Dialog.Content className="market-workspace daily-mobile" aria-describedby={undefined}>
          <Dialog.Title className="sr-only">{active?.name} 分时和日 K</Dialog.Title>
          {chart}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root> : chart}
  </div>
}
