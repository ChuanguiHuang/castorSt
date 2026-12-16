import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDownRight, ArrowUpRight, ListFilter, LockKeyhole, LogOut, Menu, Minus, PanelLeftOpen, Plus, RefreshCw, Search, Star, X } from 'lucide-react'
import { Button, Notice } from '../../components/ui/controls'
import { getQuotes, login, logout, needsLogin, normalizeCode, phases, type Quotes } from './api'
import { QuotesTable } from './Quotes'
import { WatchlistEditor } from './WatchlistEditor'
import './market.css'

const quoteKey = ['market', 'quotes']
const dateInShanghai = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' })
const timeInShanghai = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false,
  hour: '2-digit', minute: '2-digit', second: '2-digit' })

function Breadth({ rows }: Pick<Quotes, 'rows'>) {
  const moves = rows.flatMap(row => row.price_change_ratio_pct == null ? [] : [row.price_change_ratio_pct])
  const up = moves.filter(n => n > 0).length
  const down = moves.filter(n => n < 0).length
  const flat = moves.length - up - down
  return <div className="market-breadth">
    <div className="up"><ArrowUpRight size={16}/>上涨 <b>{up}</b></div>
    <div><Minus size={14}/>平盘 <b>{flat}</b></div>
    <div className="down"><ArrowDownRight size={16}/>下跌 <b>{down}</b></div>
    {moves.length > 0 && <span className="market-distribution" aria-hidden>
      {up > 0 && <i className="up" style={{flex: up}}/>}
      {flat > 0 && <i style={{flex: flat}}/>}
      {down > 0 && <i className="down" style={{flex: down}}/>}
    </span>}
  </div>
}

type Props = { narrow: boolean, showSide: boolean, openMenu: () => void }

export function MarketLogin({ onLogin, pools = false }: { onLogin: () => Promise<void>, pools?: boolean }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  return <form className="market-login" onSubmit={async event => {
    event.preventDefault()
    const code = String(new FormData(event.currentTarget).get('code')).trim()
    if (!/^[A-Za-z0-9_-]{43}$/.test(code)) {
      setError('请粘贴完整的自选访问码')
      return
    }
    setBusy(true)
    setError('')
    try {
      await login(code)
      await onLogin()
    } catch (e) {
      setError(e instanceof Error ? e.message : '暂时无法登录，请重试')
    } finally { setBusy(false) }
  }}>
    <LockKeyhole size={25} className="text-primary"/>
    <h2>{pools ? '登录查看涨跌停池' : '登录我的自选'}</h2>
    <p>{pools ? '使用自选访问码，查看盘中和历史涨跌停池。' : '输入访问码，查看并管理自选股票和 ETF。'}</p>
    <label className="market-search">
      <input type="password" name="code" aria-label="自选访问码" placeholder="自选访问码"
        autoComplete="current-password" required disabled={busy}/>
    </label>
    {error && <span role="alert" className="text-hot">{error}</span>}
    <button className="market-primary" disabled={busy}>{busy ? '正在登录…' : '登录'}</button>
  </form>
}

export function Market({ narrow, showSide, openMenu }: Props) {
  const client = useQueryClient()
  const [term, setTerm] = useState('')
  const [edit, setEdit] = useState<'add' | 'manage'>()
  const [message, setMessage] = useState('')
  const last = useRef<Quotes>(undefined)
  const query = useQuery({
    queryKey: quoteKey, queryFn: ({ signal }) => getQuotes(signal), staleTime: 0,
    retry: false, refetchOnWindowFocus: 'always',
    refetchInterval: q => needsLogin(q.state.error) ? false : q.state.data?.phase === 'live' ? 2000 : 15000,
  })
  const locked = needsLogin(query.error)
  const data = locked ? undefined : query.data
  useEffect(() => {
    if (!data) return
    if (data.state !== 'offline') last.current = data
    client.setQueryData(['market', 'watchlist'], { version: data.version, stocks: data.stocks })
  }, [client, data])
  useEffect(() => {
    if (!message) return
    const timer = setTimeout(() => setMessage(''), 3200)
    return () => clearTimeout(timer)
  }, [message])
  async function reload() {
    await query.refetch()
    setEdit(undefined)
    setTerm('')
  }
  async function resetSession() {
    last.current = undefined
    setTerm('')
    setEdit(undefined)
    await client.resetQueries({ queryKey: ['market'] })
  }
  async function signOut() {
    try {
      await logout()
      await resetSession()
    } catch { setMessage('退出失败，请稍后重试') }
  }
  const offline = data?.state === 'offline' || query.isError
  const oldDay = data && data.day !== dateInShanghai.format(Date.now())
  const cached = last.current
  const rows = oldDay ? [] : data?.rows.map(row => offline && cached?.day === data.day ?
    cached.rows.find(item => item.thscode === row.thscode) ?? row : row) ?? []
  const needle = normalizeCode(term)
  const visible = rows.filter(row => !needle || (needle === 'ETF' ? row.asset_type === 'fund-etf' :
    (row.thscode + ' ' + (row.name ?? '')).toUpperCase().includes(needle)))
  const source = Math.max(0, ...rows.map(row => row.source_time ?? 0))
  const late = data?.state === 'error' || rows.some(row => row.stale)
  const phase = oldDay ? 'unknown' : data?.phase ?? 'unknown'
  const status = locked ? '待登录' : offline ? '连接异常' : late ? '行情延迟' : phases[phase]
  const add = <button className="market-primary" disabled={!data} onClick={() => setEdit('add')}>
    <Plus size={17}/>添加自选
  </button>
  return <section className="market-workspace" aria-label="我的自选">
    <header className="market-header">
      {!showSide && <Button title="打开侧栏" onClick={openMenu}>
        {narrow ? <Menu size={19}/> : <PanelLeftOpen size={17}/>}</Button>}
      <h1>我的自选</h1>
      <div className="market-session">
        <span data-state={offline || late ? 'warning' : phase}><i/>{status}</span>
        <time title="同花顺最新行情批次时间 · 北京时间">{data && !oldDay && data.day.slice(5).replace('-', '/')}
          {source > 0 && ' ' + timeInShanghai.format(source)}</time>
        <Button title="刷新行情" className="size-6" onClick={() => void query.refetch()}><RefreshCw size={13}/></Button>
      </div>
      {!locked && <div className="market-actions">
        <Button variant="outline" size="sm" disabled={!data} onClick={() => setEdit('manage')}>
          <ListFilter size={16}/>管理自选</Button>
        {add}
      </div>}
    </header>
    {locked ? <MarketLogin onLogin={resetSession}/> :
      !data ? query.error ? <Notice error={query.error} retry={query.refetch}/> :
      <div className="loading">正在读取自选…</div> :
      <>
        <div className="market-toolbar">
          <Breadth rows={rows}/>
          <label className="market-search">
            <Search size={15}/>
            <input aria-label="筛选自选" placeholder="筛选名称或代码" value={term} onChange={e => setTerm(e.target.value)}/>
            {term && <Button className="size-5" title="清除筛选" onClick={() => setTerm('')}><X size={13}/></Button>}
          </label>
        </div>
        {(offline || late) && <div role="status" className="market-warning">
          {offline ? '行情服务暂不可用' : '部分行情未及时更新'}，请留意数据时间。<button onClick={() => void query.refetch()}>重试</button>
        </div>}
        {visible.length ? <QuotesTable rows={visible} day={data.day} version={data.version}
          live={phase === 'live'} offline={offline}/> :
          <div className="market-empty">
            <Star size={32} strokeWidth={1.35}/>
            <h2>{oldDay ? '等待今日行情' : rows.length ? '未找到匹配的自选' : '还没有自选'}</h2>
            {rows.length ? <button onClick={() => setTerm('')}>清除筛选</button> : !oldDay && add}
          </div>}
        {(!!rows.length || data.public) && <footer className="market-source">
          <span>{term && '匹配 ' + visible.length + ' 只 · '}共 {rows.length} 只</span>
          <span>同花顺行情 · 北京时间</span>
          {data.public && <Button size="sm" onClick={() => void signOut()}><LogOut size={14}/>退出登录</Button>}
        </footer>}
        {edit && <WatchlistEditor initial={data} mode={edit} close={() => setEdit(undefined)}
          reload={reload} saved={async count => {
            await reload()
            setMessage('已保存 ' + count + ' 只自选')
          }}/>}
      </>}
    {message && <div className="market-toast" role="status">{message}</div>}
  </section>
}
