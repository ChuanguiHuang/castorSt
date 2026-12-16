import {
  Activity, Bell, Bookmark, Building2, ChartPie, Check, ChevronLeft, ChevronRight, Flame,
  ChartNoAxesCombined, Globe2, Keyboard, Monitor, Moon, Newspaper, PanelLeftClose, Star, Sun,
} from 'lucide-react'
import { Button, Menu } from '../../components/ui/controls'
import { useWatchlist } from '../market/api'
import { countLabel, dayLabel, type CalendarMonth, type Channel, type Filters, type Page } from './api'

export const channels = [
  { value: 'all', label: '全部电报', icon: Newspaper },
  { value: 'red', label: '重要电报', icon: Flame },
  { value: 'announcement', label: '公司公告', icon: Building2 },
  { value: 'watch', label: '盘面直播', icon: Activity },
  { value: 'hk_us', label: '港美股', icon: Globe2 },
  { value: 'fund', label: '基金动态', icon: ChartPie },
  { value: 'remind', label: '提醒', icon: Bell },
] as const

const themes = [
  { value: 'light', label: '浅色模式', icon: Sun },
  { value: 'dark', label: '深色模式', icon: Moon },
  { value: 'system', label: '跟随系统', icon: Monitor },
] as const
export type Theme = typeof themes[number]['value']

export type CalendarProps = {
  filters: Pick<Filters, 'month' | 'day'>
  months: CalendarMonth[]
  select: (date: Pick<Filters, 'month' | 'day'>) => void
  singleDay?: boolean
}

export function Calendar({ filters: { month, day }, months, select, singleDay }: CalendarProps) {
  const current = months.find(m => m.month === month)
  // A date selected in another view can lie outside this archive's range.
  const previous = months.filter(m => m.month < month).at(-1)
  const next = months.find(m => m.month > month)
  const [year, number] = month.split('-').map(Number)
  const firstColumn = (new Date(year, number - 1, 1).getDay() + 6) % 7 + 1
  const length = new Date(year, number, 0).getDate()
  function switchMonth(target?: CalendarMonth) {
    if (target) select({ month: target.month, day: singleDay ? target.days.at(-1) ?? null : null })
  }

  return <section className="calendar" aria-label="归档日期">
    <div className="calendar-head">
      <Button title="上个月" className="size-6" disabled={!previous}
        onClick={() => switchMonth(previous)}><ChevronLeft size={16}/></Button>
      <select value={month} aria-label="选择年月" onChange={e => switchMonth(months.find(m => m.month === e.target.value))}>
        {!current && <option value={month}>{year}年{number}月</option>}
        {months.map(m => <option key={m.month} value={m.month}>
          {m.month.slice(0, 4)}年{Number(m.month.slice(5))}月
        </option>)}
      </select>
      <Button title="下个月" className="size-6" disabled={!next}
        onClick={() => switchMonth(next)}><ChevronRight size={16}/></Button>
      {!singleDay && <button className="month" aria-pressed={!day} onClick={() => select({ month, day: null })}>
        {!day && <Check size={12}/>}整月
      </button>}
    </div>
    <div className="days">
      {[...'一二三四五六日'].map(w => <span key={w}>{w}</span>)}
      {Array.from({ length }, (_, i) => i + 1).map(d =>
        <button key={d} aria-label={dayLabel(month, d)} aria-pressed={d === day}
          style={d === 1 ? { gridColumnStart: firstColumn } : undefined}
          disabled={!current?.days.includes(d)} onClick={() => select({ month, day: d })}>{d}</button>)}
    </div>
  </section>
}

function Shortcuts() {
  return <Menu label="键盘快捷键" trigger={<Button title="键盘快捷键"><Keyboard size={18}/></Button>}>
    <div className="w-52 p-2">
      <h3 className="mb-2 font-semibold">键盘快捷键</h3>
      {[['搜索电报', '⌘ / Ctrl + K'], ['上一篇 / 下一篇', '↑ / ↓'], ['收藏 / 取消收藏', 'B'],
        ['专注阅读', 'F'], ['返回', 'Esc']].map(([action, keys]) =>
        <div key={action} className="flex justify-between py-1 text-[13px] text-secondary">
          {action}<kbd>{keys}</kbd>
        </div>)}
    </div>
  </Menu>
}

type Props = {
  filters: Filters
  calendar?: CalendarProps
  counts: Page['counts']
  savedCount: number
  theme: Theme
  setTheme: (v: Theme) => void
  change: (patch: Partial<Filters>) => void
  close: () => void
  view: 'news' | 'watchlist' | 'limit-pools'
  showMarket: (next: 'watchlist' | 'limit-pools') => void
}

export function Sidebar({ filters, calendar, counts, savedCount, theme, setTheme, change, close, view, showMarket }: Props) {
  const market = view !== 'news'
  const watchlist = useWatchlist()
  function channel(value: Channel) {
    change({ channel: value, saved: false })
  }
  return <aside className="sidebar">
    <div className="brand">
      <img src="/castor-wordmark.svg" alt="CastorSt" width={137} height={32}/>
      <Button title="收起侧栏" className="ml-auto" onClick={close}><PanelLeftClose size={17}/></Button>
    </div>
    <div className="side-scroll">
      <nav aria-label="行情与财联社频道">
        <h2>市场行情</h2>
        <button className="nav-row" aria-pressed={view === 'watchlist'} onClick={() => showMarket('watchlist')}>
          <Star size={17} fill={view === 'watchlist' ? 'currentColor' : 'none'}/>我的自选<span>{!watchlist.isError && watchlist.data?.stocks.length}</span>
        </button>
        <button className="nav-row" aria-pressed={view === 'limit-pools'} onClick={() => showMarket('limit-pools')}>
          <ChartNoAxesCombined size={17}/>涨跌停池
        </button>
        <div className="side-rule"/>
        <h2>财联社频道</h2>
        {channels.map(({ value, icon: Icon, label }) =>
          <button className="nav-row" key={value} aria-pressed={!market && !filters.saved && filters.channel === value}
            onClick={() => channel(value)}>
            <Icon size={17} className={value === 'red' ? 'text-hot' : ''} />
            {label}
            {!filters.saved && <span>{countLabel(counts[value] ?? 0)}</span>}
          </button>)}
        <div className="side-rule"/>
        <button className="nav-row" aria-pressed={!market && filters.saved}
          onClick={() => change({ saved: true, channel: 'all', day: null, subjects: [], stock: undefined, q: '' })}>
          <Bookmark size={17}/>我的收藏<span>{savedCount}</span>
        </button>
      </nav>
      {calendar && <Calendar {...calendar}/>}
    </div>
    <div className="side-footer">
      <div className="segmented" aria-label="外观">
        {themes.map(({ icon: Icon, value, label }) =>
          <button key={value} aria-pressed={theme === value} title={label} aria-label={label}
            onClick={() => setTheme(value)}><Icon size={15}/></button>)}
      </div>
      {!market && <Shortcuts />}
    </div>
  </aside>
}
