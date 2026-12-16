import { useState, type RefObject } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ArrowDownWideNarrow, CalendarDays, Check, ChevronDown, Search, SlidersHorizontal, X } from 'lucide-react'
import { Button, Menu, MenuItem, Notice } from '../../components/ui/controls'
import { dayLabel, get, type CalendarMonth, type Filters, type Options, type Order, type Ref } from './api'
import { Calendar } from './Sidebar'

type Props = {
  filters: Filters
  change: (patch: Partial<Filters>) => void
}

const sorting: Record<Order, string> = { featured: '重大置顶', newest: '时间倒序', oldest: '时间正序' }

export function DatePicker({ filters, months, change }: Props & { months: CalendarMonth[] }) {
  const [open, setOpen] = useState(false)
  const sample = months.find(m => m.month === filters.month)?.sample
  return <Menu label="选择日期" open={open} onOpenChange={setOpen}
    trigger={<Button size="sm" title="选择日期" className="px-1">
      {sample ? <span className="sample-tag">示例</span> : <CalendarDays size={15}/>}
      {dayLabel(filters.month, filters.day)}<ChevronDown size={14}/>
    </Button>}>
    <Calendar filters={filters} months={months} select={date => {
      change(date)
      if (date.month === filters.month) setOpen(false)
    }}/>
  </Menu>
}

function ReferencePicker({ filters, change }: Props) {
  const [kind, setKind] = useState<'subject' | 'stock'>('subject')
  const [term, setTerm] = useState('')
  const { data, error, refetch } = useQuery({
    queryKey: ['options', filters.month],
    queryFn: ({ signal }) => get<Options>('/api/options?month=' + filters.month, signal),
  })
  if (error) return <Notice error={error} retry={refetch}/>
  const source = kind === 'subject' ? data?.subjects : data?.stocks
  const choices = source?.filter(r => (r.name + ' ' + r.id).toLowerCase().includes(term.trim().toLowerCase()))
  return <div className="w-64 p-1">
    <div className="segmented mb-2">
      {(['subject', 'stock'] as const).map(k =>
        <button className="flex-1 text-[13px]" key={k} aria-pressed={kind === k}
          onClick={() => { setKind(k); setTerm('') }}>{k === 'subject' ? '专题' : '股票'}</button>)}
    </div>
    <input className="mb-1 w-full rounded-lg border border-line px-2 py-1.5 text-[13px]"
      value={term} onChange={e => setTerm(e.target.value)} aria-label="搜索筛选项"
      placeholder={kind === 'subject' ? '输入专题名称' : '输入股票名称或代码'}/>
    <div className="max-h-60 overflow-y-auto">
      {choices?.slice(0, 100).map(opt => {
        if (kind === 'stock') return <MenuItem key={opt.id} onClick={() => change({ stock: opt })}>
          {opt.name}<span className="text-xs text-secondary">{opt.id}</span>
          {filters.stock?.id === opt.id && <Check size={14}/>}
        </MenuItem>
        const active = filters.subjects.some(s => s.id === opt.id)
        return <button className="menu-item" key={opt.id} aria-pressed={active}
          onClick={() => change({ subjects: active
            ? filters.subjects.filter(s => s.id !== opt.id) : [...filters.subjects, opt] })}>
          {opt.name}{active && <Check size={14}/>}
        </button>
      })}
      {choices && choices.length > 100 && <p className="p-2 text-xs text-secondary">输入关键词查找更多</p>}
      {!choices?.length && <p className="p-3 text-secondary">{data ? '没有匹配项' : '载入中…'}</p>}
    </div>
  </div>
}

export function FilterBar({ filters, change, searchRef, term, setTerm }: Props & {
  searchRef: RefObject<HTMLInputElement | null>
  term: string
  setTerm: (v: string) => void
}) {
  const active = (kind: 'subject' | 'stock', ref?: Ref) => ref &&
    <span key={kind + ref.id} className="chip filter-chip">
      {kind === 'subject' ? '#' : ''}{ref.name}
      <button aria-label={'移除筛选 ' + ref.name} title={'移除筛选 ' + ref.name}
        onClick={() => change(kind === 'stock' ? { stock: undefined } :
          { subjects: filters.subjects.filter(s => s.id !== ref.id) })}><X size={13}/></button>
    </span>
  return <div className="filter-bar">
    <div className="flex items-center gap-2">
      <label className="search-box">
        <Search size={16}/>
        <input placeholder="搜索电报、股票或专题" aria-label="搜索电报、股票或专题"
          ref={searchRef} maxLength={120} value={term} onChange={e => setTerm(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Escape') e.currentTarget.blur()
            if (e.key === 'Enter' && !e.nativeEvent.isComposing) change({ q: term })
          }}/>
        {term ? <button aria-label="清空搜索" onClick={() => change({ q: '' })}><X size={15}/></button> :
          <kbd>{navigator.platform.includes('Mac') ? '⌘K' : 'Ctrl K'}</kbd>}
      </label>
      <Menu label="专题与股票筛选" trigger={<Button title="专题与股票筛选" variant="outline" className="size-9">
        <SlidersHorizontal size={16}/>
      </Button>}>
        <ReferencePicker filters={filters} change={change}/>
      </Menu>
      <Menu label="排序方式" trigger={<Button title={'排序方式 · ' + sorting[filters.order]} variant="outline" className="size-9">
        <ArrowDownWideNarrow size={17}/>
      </Button>}>
        {(Object.keys(sorting) as Order[]).map(key =>
          <MenuItem key={key} onClick={() => change({ order: key })}>
            {sorting[key]}{key === filters.order && <Check size={15}/>}
          </MenuItem>)}
      </Menu>
    </div>
    {(filters.subjects.length > 0 || filters.stock) && <div className="active-filters" aria-label="已选筛选条件">
      {filters.subjects.map(s => active('subject', s))}{active('stock', filters.stock)}
    </div>}
  </div>
}
