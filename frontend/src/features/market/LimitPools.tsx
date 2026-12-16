import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, Flag, Layers3, LogOut,
  Menu, PanelLeftOpen, RefreshCw, Search, Star, TrendingDown, TrendingUp, X } from 'lucide-react'
import { Button, Notice } from '../../components/ui/controls'
import { DatePicker } from '../news/Filters'
import type { CalendarProps } from '../news/Sidebar'
import { MarketLogin } from './Market'
import { MarketError, logout, needsLogin, normalizeCode, phases, request, save, useWatchlist } from './api'
import { PoolTable, type PoolRow } from './PoolTable'
import './pools.css'

type Pool = {
  item: PoolRow[], total: number | null, source: 'archive' | 'redis' | null,
  source_time: number | null, received_at: string | null,
  status: 'ok' | 'waiting' | 'missing' | 'offline' | 'error' | 'stale' | 'invalid'
}
type Pools = {
  day: string, today: string, public: boolean, phase: keyof typeof phases | 'closing' | 'history',
  limit_up: Pool, limit_down: Pool,
  summary: Record<'up' | 'down' | 'first' | 'highest', number | null>
}
type Dates = { today: string, dates: string[] }
type Props = {
  narrow: boolean, showSide: boolean, openMenu: () => void
  calendar: CalendarProps, dates: ReturnType<typeof usePoolDates>, today: { month: string, day: number }
}

function poolMonths({ today, dates }: Dates) {
  const grouped = new Map<string, number[]>()
  for (const date of [...new Set([...dates, today])].sort()) {
    const month = date.slice(0, 7)
    if (!grouped.has(month)) grouped.set(month, [])
    grouped.get(month)!.push(Number(date.slice(8)))
  }
  return Array.from(grouped, ([month, days]) => ({ month, days }))
}

export function usePoolDates(enabled: boolean) {
  return useQuery({
    queryKey: ['market', 'pool-dates'], queryFn: ({ signal }) => request<Dates>('limit-pools/dates', { signal }),
    enabled, select: poolMonths,
    staleTime: 30000, refetchInterval: q => needsLogin(q.state.error) ? false : 60000, retry: false,
  })
}

const cards = [
  ['up', '涨停家数', TrendingUp], ['down', '跌停家数', TrendingDown],
  ['first', '首板家数', Flag], ['highest', '最高连板', Layers3],
] as const
const errors = {
  offline: '行情服务暂不可用', error: '本轮采集异常', invalid: '数据校验未通过', stale: '已超过两轮未更新',
  waiting: '', missing: '', ok: '',
}
const shanghai = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
})
function stamp(value: string | number | null, day: string) {
  if (!value) return '—'
  const time = shanghai.format(new Date(value))
  return time.slice(0, 10) === day ? time.slice(11) : time.slice(5)
}

function useChanges(pool: Pool | undefined, day: string | undefined, live: boolean) {
  const last = useRef<{ day: string, time: number, codes: Set<string> }>(undefined)
  const [delta, update] = useState<{ entered: Set<string>, removed: number }>()
  useEffect(() => {
    if (!live || !day || pool?.source !== 'redis' || pool.status !== 'ok' || !pool.received_at) {
      last.current = undefined
      update(undefined)
      return
    }
    const time = Date.parse(pool.received_at)
    const codes = new Set(pool.item.map(r => r.thscode))
    const prev = last.current
    last.current = { day, time, codes }
    if (!prev || prev.day !== day || time <= prev.time || time - prev.time > 130000) {
      update(undefined)
      return
    }
    const entered = new Set([...codes].filter(c => !prev.codes.has(c)))
    const removed = [...prev.codes].filter(c => !codes.has(c)).length
    if (!removed && !entered.size) { update(undefined); return }
    update({ entered, removed })
    const timer = window.setTimeout(() => update(undefined), 20000)
    return () => clearTimeout(timer)
  }, [pool, day, live])
  return delta
}

function Filter({ label, checked, toggle }: { label: string, checked: boolean, toggle: () => void }) {
  return <button className="pool-check" aria-pressed={checked} onClick={toggle}>
    <i>{checked && <Check size={11} strokeWidth={3}/>}</i>{label}
  </button>
}

export function LimitPools({ narrow, showSide, openMenu, calendar, dates, today }: Props) {
  const client = useQueryClient()
  const { month, day: selected } = calendar.filters
  const day = selected ? month + '-' + String(selected).padStart(2, '0') : ''
  const history = month !== today.month || selected !== today.day
  const [up, setUp] = useState(true)
  const [board, setBoard] = useState('全部')
  const [skipST, setSkipST] = useState(false)
  const [skipNew, setSkipNew] = useState(false)
  const [mine, setMine] = useState(false)
  const [term, setTerm] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const watch = useWatchlist()
  const query = useQuery({
    queryKey: ['market', 'pools', day], enabled: !!day,
    queryFn: async ({ signal, queryKey }) => {
      // Explicit dates keep a holiday selection from falling back to another trading day.
      const data = await request<Pools>('limit-pools?date=' + day, { signal })
      const old = client.getQueryData<Pools>(queryKey)
      if (old?.day === data.day) {
        for (const side of ['limit_up', 'limit_down'] as const) {
          const next = data[side]
          if (next.total == null && old[side].total != null && (errors[next.status] || next.status === 'waiting')) {
            data[side] = { ...old[side], status: next.status === 'waiting' ? 'stale' : next.status }
            if (side === 'limit_up') Object.assign(data.summary, {
              up: old.summary.up, first: old.summary.first, highest: old.summary.highest,
            })
            else data.summary.down = old.summary.down
          }
        }
      }
      return data
    },
    staleTime: 0, retry: false, refetchOnWindowFocus: 'always',
    refetchInterval: q => {
      if (needsLogin(q.state.error) || history) return false
      const current = q.state.data
      if (current?.limit_up.source === 'archive' && current.limit_down.source === 'archive') return 60000
      return ['live', 'closing', 'closed'].includes(current?.phase ?? '') ? 10000 : 30000
    },
  })
  const locked = needsLogin(query.error) || needsLogin(dates.error) || needsLogin(watch.error)
  const data = locked ? undefined : query.data
  const side = up ? 'limit_up' : 'limit_down'
  const pool = data?.[side]
  const live = data?.phase === 'live' && !query.isError
  const upDelta = useChanges(data?.limit_up, data?.day, live)
  const downDelta = useChanges(data?.limit_down, data?.day, live)
  const delta = up ? upDelta : downDelta
  const starred = new Set(watch.data?.stocks)
  const needle = normalizeCode(term)
  const rows = pool?.item.filter(row => (!mine || starred.has(row.thscode)) &&
    (!up || ((!skipST || !row.is_st) && (!skipNew || !row.is_new) &&
      (board === '全部' || (board === '首板' ? row.continue_day_cnt === 1 : (row.continue_day_cnt ?? 0) > 1)))) &&
    (!needle || [row.thscode, row.name, row.limit_up_reason].some(v => v?.toUpperCase().includes(needle)))) ?? []
  const archived = pool?.source === 'archive'
  const warning = query.isError ? '刷新失败' : pool && errors[pool.status]
  const phase = !data ? '载入中' :
    archived ? '收盘归档' : data.phase === 'closing' || data.phase === 'closed' ? '等待归档' :
    data.phase === 'history' ? '历史归档' : phases[data.phase]

  useEffect(() => {
    if (!message) return
    const timer = window.setTimeout(() => setMessage(''), 3200)
    return () => clearTimeout(timer)
  }, [message])
  async function toggle(row: PoolRow) {
    if (!watch.data || busy) return
    const { stocks, version } = watch.data
    const code = row.thscode
    const remove = starred.has(code)
    setBusy(true)
    try {
      const next = await save({ version, stocks: remove ? stocks.filter(c => c !== code) : [...stocks, code] })
      client.setQueryData(['market', 'watchlist'], next)
      void client.invalidateQueries({ queryKey: ['market', 'quotes'] })
      setMessage(row.name + (remove ? ' 已移出自选' : ' 已加入自选'))
    } catch (e) {
      if (e instanceof MarketError && [401, 409].includes(e.status)) await watch.refetch()
      setMessage(e instanceof MarketError && e.status === 409 ? '自选已更新，请重试' : (e as Error).message)
    } finally { setBusy(false) }
  }
  async function resetSession() {
    await client.resetQueries({ queryKey: ['market'] })
  }

  return <section className="market-workspace pools" data-side={up ? 'up' : 'down'} aria-label="涨跌停池">
    <header className="market-header pool-header">
      {!showSide && <Button title="打开侧栏" onClick={openMenu}>
        {narrow ? <Menu size={19}/> : <PanelLeftOpen size={17}/>}</Button>}
      <h1>涨跌停池</h1>
      {!locked && history ? <button className="live-status" data-state="历史" title="返回今日涨跌停池"
        onClick={() => calendar.select(today)}>回到实时</button> : <div className="market-session">
        <span data-state={warning ? 'warning' : live ? 'live' : ''}><i/>{locked ? '待登录' : warning ? '数据异常' : phase}</span>
        {pool?.received_at && <time title="北京时间 · 采集完成时间">{stamp(pool.received_at, day)} 更新</time>}
      </div>}
      {!locked && <div className="pool-date">
        <DatePicker {...calendar}/>
        <Button title="刷新股票池" onClick={() => { if (day) void query.refetch(); void dates.refetch() }}>
          <RefreshCw size={15} className={query.isFetching ? 'animate-spin' : ''}/>
        </Button>
      </div>}
    </header>
    {locked ? <MarketLogin pools onLogin={resetSession}/> :
      !day && !dates.isPending ? dates.error ? <Notice error={dates.error} retry={dates.refetch}/> :
        <div className="pool-empty">{month} 暂无涨跌停池归档</div> :
      !data || !pool ? query.error ? <Notice error={query.error} retry={query.refetch}/> :
        <div className="loading">正在读取涨跌停池…</div> :
      <>
        <div className="pool-summary">
          {cards.map(([key, label, Icon]) => <div className={'pool-stat stat-' + key} key={key}>
            <span>{label}</span><b>{data.summary[key] ?? '—'}</b>
            <Icon size={22} strokeWidth={1.8} aria-hidden/>
          </div>)}
        </div>
        <div className="pool-bar">
          <div className="pool-tabs">
            {[true, false].map(isUp => {
              const sidePool = isUp ? data.limit_up : data.limit_down
              const issue = errors[sidePool.status]
              return <button key={String(isUp)} aria-pressed={isUp === up} title={issue || undefined}
                onClick={() => { setUp(isUp); setTerm('') }}>
                {isUp ? '涨停池' : '跌停池'}<b>{sidePool.total ?? '—'}</b>
                {issue && <span className="pool-alert" aria-label={issue}>!</span>}
              </button>
            })}
          </div>
          <label className="market-search">
            <Search size={16}/><input aria-label="搜索股票池" placeholder={up ? '搜索名称、代码或涨停原因' : '搜索名称或代码'}
              value={term} onChange={e => setTerm(e.target.value)}/>
            {term && <Button title="清空搜索" className="size-5" onClick={() => setTerm('')}><X size={14}/></Button>}
          </label>
          <button className="pool-mine" aria-pressed={mine} onClick={() => setMine(!mine)}>
            <Star size={15} fill={mine ? 'currentColor' : 'none'}/>仅看自选</button>
        </div>
        <div className="pool-filters">
          {up && <>
            <div className="segmented">
              {['全部', '首板', '连板'].map(item => <button key={item} aria-pressed={board === item}
                onClick={() => setBoard(item)}>{item}</button>)}
            </div>
            <Filter label="剔除 ST" checked={skipST} toggle={() => setSkipST(!skipST)}/>
            <Filter label="剔除新股" checked={skipNew} toggle={() => setSkipNew(!skipNew)}/>
          </>}
          {delta && <span role="status" className="pool-delta">新进 {delta.entered.size} · 移出 {delta.removed}</span>}
          <span className="pool-count">{pool.total == null ? '暂无数据' :
            rows.length === pool.total ? '共 ' + pool.total + ' 只' : '显示 ' + rows.length + ' / ' + pool.total + ' 只'}</span>
        </div>
        {warning && <div className="market-warning" role="status">{warning}{pool.total != null && '，保留最近有效数据'}</div>}
        {dates.isError && <div className="market-warning">归档日期暂不可用</div>}
        {watch.isError && <div className="market-warning">自选列表加载失败，请稍后重试</div>}
        {rows.length ? <PoolTable key={day + side} up={up} rows={rows} entered={delta?.entered ?? new Set()}
          starred={starred} disabled={busy || !watch.data || watch.isError} toggle={toggle}/> :
          <div className="pool-empty">{pool.total == null ? history ? '当日暂无可用归档' :
            data.phase === 'holiday' ? '今日休市' : '等待当日股票池数据' :
            pool.total === 0 ? '本轮暂无' + (up ? '涨停' : '跌停') + '股票' : '没有符合筛选条件的股票'}</div>}
        <footer className="market-source pool-source">
          <span>同花顺 · {history ? '归档日期 ' + day : archived ? '收盘归档' : '盘中快照'} · 北京时间</span>
          <span>上游时间 {stamp(pool.source_time, day)}　采集时间 {stamp(pool.received_at, day)}</span>
          {data.public && <Button size="sm" onClick={() => void logout().then(resetSession).catch(() => setMessage('退出失败，请重试'))}>
            <LogOut size={14}/>退出登录</Button>}
        </footer>
      </>}
    {message && <div className="market-toast" role="status">{message}</div>}
  </section>
}
