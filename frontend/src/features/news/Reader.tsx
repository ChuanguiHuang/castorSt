import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import * as Dialog from '@radix-ui/react-dialog'
import { Panel, PanelGroup, PanelResizeHandle } from 'react-resizable-panels'
import { Menu as MenuIcon, PanelLeftOpen } from 'lucide-react'
import { Button, Notice } from '../../components/ui/controls'
import { get, newsUrl, PAGE_SIZE, type CalendarMonth, type Filters, type Page, type Ref } from './api'
import { useMedia, usePreference } from './preferences'
import { Sidebar, channels, type CalendarProps, type Theme } from './Sidebar'
import { DatePicker, FilterBar } from './Filters'
import { NewsList } from './NewsList'
import { ArticleView } from './ArticleView'
import { todayInShanghai, useLiveNews } from './live'
import { Market } from '../market/Market'
import { LimitPools, usePoolDates } from '../market/LimitPools'
import { needsLogin } from '../market/api'

const initial: Filters = { channel: 'all', ...todayInShanghai(), q: '', order: 'newest', saved: false, subjects: [] }
const titles = { news: '财联社电报', watchlist: '我的自选', 'limit-pools': '涨跌停池' }
type View = keyof typeof titles

function route(): View {
  return location.hash === '#/limit-pools' ? 'limit-pools' : location.hash === '#/watchlist' ? 'watchlist' : 'news'
}

export function Reader() {
  const [lastView, rememberView] = usePreference<View>('view', 'news')
  const [view, setView] = useState(() => location.hash ? route() : lastView)
  const market = view !== 'news'
  const [theme, setTheme] = usePreference<Theme>('theme', 'light')
  const archiveSaved = usePreference<string[]>('saved.202601', [])
  const liveSaved = usePreference<string[]>('saved.live', [])
  const { today, status } = useLiveNews()
  const lastDay = useRef(today)
  const systemDark = useMedia('(prefers-color-scheme: dark)')
  const narrow = useMedia('(max-width: 1050px)')
  const mobile = useMedia('(max-width: 760px)')
  const [collapsed, collapse] = useState(false)
  const [drawer, setDrawer] = useState(false)
  const [focus, setFocus] = useState(false)
  const [reading, setReading] = useState(false)
  const [filters, setFilters] = useState(initial)
  const [term, setTerm] = useState('')
  // A page offset for normal navigation, or an article ID when adding its topics.
  const [target, setTarget] = useState<number | string>(0)
  const [selection, select] = useState<number | string | null>(0)
  const [held, hold] = useState<Page>()
  const [links, setLinks] = useState<string[]>([])
  const searchRef = useRef<HTMLInputElement>(null)
  const [find, setFind] = useState(false)

  const calendar = useQuery({
    queryKey: ['calendar'], queryFn: ({ signal }) => get<CalendarMonth[]>('/api/calendar', signal),
    staleTime: 60000, refetchInterval: 60000,
  })
  const pools = view === 'limit-pools'
  const poolDates = usePoolDates(pools)
  const months = (pools ? poolDates.data : calendar.data) ?? []
  // Keep an explicit day even when the other view has no data for it.
  // A whole news month only needs a default day while viewing pools.
  const calendarProps: CalendarProps = {
    filters: pools && !filters.day ? {
      month: filters.month,
      day: filters.month === today.month ? today.day : months.find(m => m.month === filters.month)?.days.at(-1) ?? null,
    } : filters,
    months, select: change, singleDay: pools,
  }
  const [saved, setSaved] = filters.month === '2026-01' ? archiveSaved : liveSaved
  const isToday = filters.month === today.month && filters.day === today.day && !filters.saved
  const updating = isToday || (filters.month === today.month && !filters.day && !filters.saved)
  const url = newsUrl(filters, target, saved)
  const query = useQuery({
    queryKey: ['news', filters.month, filters.day, url],
    queryFn: ({ signal }) => get<Page>(url, signal),
    staleTime: 60000,
  })
  const pending = held && query.data ? Math.max(0, query.data.total - held.total) : 0
  const page = pending ? held : query.data
  const total = page?.total ?? 0
  const offset = page?.offset ?? 0
  const anchor = typeof target === 'string' ? target : undefined
  const pinned = typeof selection === 'string' ? selection : anchor
  const position = typeof selection === 'number' ? selection : page?.items.findIndex(item => item.id === pinned) ?? 0
  const index = Math.max(0, Math.min(position, (page?.items.length ?? 0) - 1))
  const id = links.at(-1) ?? (query.isPending ? anchor :
    updating && typeof selection === 'string' ? selection : page?.items[index]?.id)
  const isSaved = !!id && saved.includes(id)
  const title = filters.saved ? '我的收藏' : channels.find(c => c.value === filters.channel)?.label
  const showSide = !narrow && !collapsed && (market || !focus)

  useEffect(() => {
    function navigate() {
      setView(route())
      setDrawer(false)
    }
    window.addEventListener('hashchange', navigate)
    return () => window.removeEventListener('hashchange', navigate)
  }, [])

  useEffect(() => {
    rememberView(view)
    document.title = 'CastorSt · ' + titles[view]
  }, [view, rememberView])

  function goTo(next: number, item = 0) {
    hold(undefined)
    setTarget(next)
    select(item)
    setLinks([])
  }

  function addSubject(subject: Ref) {
    if (!id) return
    hold(undefined)
    setFilters(prev => prev.subjects.some(s => s.id === subject.id)
      ? prev : { ...prev, subjects: [...prev.subjects, subject] })
    setTarget(id)
    select(null)
  }

  function change(patch: Partial<Filters>) {
    setFilters(prev => ({ ...prev, ...patch }))
    if (patch.q !== undefined) setTerm(patch.q)
    setFocus(false)
    setReading(false)
    // Keep the calendar available while paging through months in the drawer.
    if (!patch.month || patch.month === filters.month) setDrawer(false)
    goTo(0)
  }

  function move(step: number) {
    const next = offset + index + step
    if (links.length || next < 0 || next >= total) return
    if (next >= offset && next < offset + PAGE_SIZE) select(next - offset)
    else goTo(next - next % PAGE_SIZE, next % PAGE_SIZE)
  }

  function back() {
    if (links.length) setLinks(links.slice(0, -1))
    else if (focus) setFocus(false)
    else setReading(false)
  }

  function toggleSave() {
    if (!id) return
    setSaved(isSaved ? saved.filter(key => key !== id) : [...saved, id])
    if (filters.saved && !links.length && isSaved && page?.items.length === 1) {
      if (offset) goTo(offset - PAGE_SIZE, PAGE_SIZE - 1)
      else { setReading(false); setFocus(false) }
    }
  }

  useEffect(() => {
    // A page revisited from cache may still have its pre-notification first row.
    if (!updating || !page || query.isFetching) return
    // Pin by identity, not row number, when headlines are prepended.
    if (typeof selection === 'number' && page.items[index]) select(page.items[index].id)
    if (page.offset && !held) hold(page)
  }, [page, index, selection, updating, held, query.isFetching])

  useEffect(() => {
    const previous = lastDay.current
    if (previous === today) return
    lastDay.current = today
    if ((!filters.saved || pools) && filters.month === previous.month && filters.day === previous.day) change(today)
  }, [today])

  useEffect(() => {
    const dark = theme === 'system' ? systemDark : theme === 'dark'
    document.documentElement.dataset.theme = dark ? 'dark' : 'light'
  }, [theme, systemDark])

  useEffect(() => {
    if (term === filters.q) return
    const timer = setTimeout(() => change({ q: term }), 250)
    return () => clearTimeout(timer)
  }, [term, filters.q])

  useEffect(() => {
    if (find) { searchRef.current?.select(); setFind(false) }
  }, [find])

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (market) return
      if (e.defaultPrevented || e.isComposing || drawer || document.querySelector('[role="dialog"]')) return
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setReading(false)
        setFocus(false)
        setFind(true)
        return
      }
      if (e.target instanceof HTMLInputElement || e.altKey || e.ctrlKey || e.metaKey) return
      if (e.key === 'Escape') back()
      if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
        if (e.target instanceof HTMLElement && e.target.getAttribute('role') === 'separator') return
        e.preventDefault()
        move(e.key === 'ArrowDown' ? 1 : -1)
      }
      if (e.key.toLowerCase() === 'b' && (!mobile || reading)) toggleSave()
      if (!mobile && e.key.toLowerCase() === 'f') setFocus(!focus)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  const marketProps = { showSide, narrow, openMenu: () => narrow ? setDrawer(true) : collapse(false) }
  const showCalendar = !market || (pools && !needsLogin(poolDates.error))
  const side = <Sidebar filters={filters} calendar={showCalendar ? calendarProps : undefined}
    counts={page?.counts ?? {}} savedCount={saved.length}
    theme={theme} setTheme={setTheme} view={view}
    showMarket={next => { location.hash = '/' + next; setDrawer(false) }}
    change={patch => {
      if (market) location.hash = '/news'
      change(patch)
    }} close={() => narrow ? setDrawer(false) : collapse(true)}/>

  const list = <section className="list-pane" aria-label="频道内容">
    <header className="feed-bar">
      {!showSide && <Button title="打开侧栏" onClick={() => narrow ? setDrawer(true) : collapse(false)}>
        {narrow ? <MenuIcon size={19}/> : <PanelLeftOpen size={17}/>}
      </Button>}
      {mobile && <img src="/castor.svg" width={25} height={25} alt="CastorSt"/>}
      <h2>{mobile && !filters.saved ? '财联社电报' : title}</h2>
      <button className="live-status" data-state={isToday ? status : '历史'}
        title={isToday ? '北京时间 · 今日实时电报' : '返回今日实时电报'}
        onClick={() => change({ ...today, saved: false, order: 'newest' })}>
        <span/>{isToday ? status : '回到实时'}
      </button>
      <div className="ml-auto"><DatePicker {...calendarProps}/></div>
    </header>
    <FilterBar filters={filters} change={change} searchRef={searchRef} term={term} setTerm={setTerm}/>
    {mobile && !filters.saved && <nav className="channel-tabs" aria-label="频道切换">
      {channels.map(({ value, label }) =>
        <button key={value} aria-pressed={filters.channel === value} onClick={() => change({ channel: value })}>
          {label.replace('电报', '')}
        </button>)}
    </nav>}
    {query.error && page && <p className="refresh-error" role="status">刷新失败，保留上次结果</p>}
    {page ?
      <NewsList key={url} page={page} offset={offset} current={links.length ? page.items[index]?.id : id}
        pending={pending} onScrollAway={away => {
          if (updating && !offset) hold(away ? page : undefined)
        }}
        saved={saved} monthly={!filters.day} select={key => {
          select(key)
          setLinks([])
          setReading(true)
        }} goTo={goTo} clear={() => change({ ...initial, month: filters.month, day: null, stock: undefined })}/> :
      query.error ? <Notice error={query.error} retry={query.refetch}/> : <div className="loading">载入电报…</div>}
  </section>

  const detail = <ArticleView id={id} month={filters.month} day={filters.day}
    index={offset + index} total={total} isSaved={isSaved} toggleSave={toggleSave}
    mobile={mobile} linked={links.length > 0} back={back} focus={focus} toggleFocus={() => setFocus(!focus)}
    move={move} follow={key => setLinks([...links, key])} change={change}
    subjects={filters.subjects} addSubject={addSubject}/>

  return <main className="reader">
    {showSide && side}
    {narrow && <Dialog.Root open={drawer} onOpenChange={setDrawer}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-30 bg-black/25"/>
        <Dialog.Content className="fixed inset-y-0 left-0 z-40" aria-describedby={undefined}>
          <Dialog.Title className="sr-only">频道与日期</Dialog.Title>{side}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>}
    {pools ? <LimitPools {...marketProps} calendar={calendarProps} dates={poolDates} today={today}/> :
      market ? <Market {...marketProps}/> :
      calendar.error && !calendar.data ? <Notice error={calendar.error} retry={calendar.refetch}/> :
      mobile ? <><div hidden={reading} className="size-full">{list}</div>{reading && detail}</> :
      <PanelGroup direction="horizontal" autoSaveId="castorst.reader.layout">
        <Panel id="feed" order={1} defaultSize={38} minSize={31} maxSize={52} className={focus ? 'hidden' : ''}>{list}</Panel>
        {!focus && <PanelResizeHandle className="splitter" aria-label="调整列表宽度"/>}
        <Panel id="detail" order={2} minSize={48}>{detail}</Panel>
      </PanelGroup>}
  </main>
}
