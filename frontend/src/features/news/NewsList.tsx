import { useEffect, useRef, useState } from 'react'
import { ArrowUp, Bookmark, ChevronLeft, ChevronRight, Flame, SearchX, Zap } from 'lucide-react'
import { SecurityText } from '../../components/SecurityLink'
import { Button } from '../../components/ui/controls'
import { countLabel, dayLabel, PAGE_SIZE, type Headline, type Page } from './api'

export function Priority({ level }: Pick<Headline, 'level'>) {
  if (level === 'C') return null
  const Icon = level === 'A' ? Zap : Flame
  return <span className={'priority level-' + level}>
    <Icon size={12} fill="currentColor"/>{level === 'A' ? '重大' : '重要'}
  </span>
}

export function NewsSummary({ item, open, related }: { item: Headline, open: (id: string) => void, related?: boolean }) {
  const text = item.title || item.preview
  return <>
    <button className="open-news" aria-label={'阅读电报 · ' + text} onClick={() => open(item.id)}/>
    <span className={related ? 'line-clamp-2' : 'summary line-clamp-2 level-' + item.level}>
      <SecurityText text={text} stocks={item.stocks}/>
    </span>
  </>
}

type Props = {
  page: Page
  offset: number
  current: string | undefined
  saved: string[]
  monthly: boolean
  pending: number
  onScrollAway: (away: boolean) => void
  select: (id: string) => void
  goTo: (offset: number) => void
  clear: () => void
}

export function NewsList({ page, offset, current, saved, monthly, pending, onScrollAway, select, goTo, clear }: Props) {
  const selected = useRef<HTMLDivElement>(null)
  const scroll = useRef<HTMLDivElement>(null)
  const previous = useRef(page)
  const [fresh, setFresh] = useState<string[]>([])
  useEffect(() => {
    const before = previous.current
    previous.current = page
    if (page.total <= before.total || offset) return
    const known = new Set(before.items.map(item => item.id))
    setFresh(page.items.filter(item => !known.has(item.id)).map(item => item.id))
  }, [page, offset])
  useEffect(() => {
    selected.current?.scrollIntoView({ block: 'nearest' })
  }, [current])
  if (!page.total) return <div className="empty-state">
    <SearchX size={28}/>
    <p>没有符合条件的电报</p>
    <Button variant="outline" size="sm" onClick={clear}>查看整月电报</Button>
  </div>
  return <>
    {!!pending && <div className="new-alert" aria-live="polite">
      <button onClick={() => {
        if (offset) goTo(0)
        else {
          scroll.current?.scrollTo({ top: 0 })
          onScrollAway(false)
        }
      }}><ArrowUp size={14}/>{countLabel(pending)} 条新电报</button>
    </div>}
    <div className="feed-scroll" aria-label="电报列表" ref={scroll}
      onScroll={e => onScrollAway(e.currentTarget.scrollTop > 12)}>
      {page.items.map(item => {
        const active = item.id === current
        return <div key={item.id} className="headline" data-new={fresh.includes(item.id)} ref={active ? selected : undefined}
          aria-current={active}>
          <span className="meta">
            <time>{monthly && dayLabel(item.month, item.day) + ' '}{item.time}</time>
            <Priority level={item.level}/>
            {item.topic && <span className="topic truncate"
              data-channel={item.channels.find(c => c !== 'all' && c !== 'red')}>{item.topic}</span>}
            {saved.includes(item.id) && <Bookmark className="ml-auto text-primary" size={13} fill="currentColor"/>}
          </span>
          <NewsSummary item={item} open={select}/>
        </div>
      })}
    </div>
    <footer className="pagination">
      <span>{countLabel(offset + 1)} – {countLabel(offset + page.items.length)} / {countLabel(page.total)} 条</span>
      <Button title="上一页" disabled={!offset} onClick={() => goTo(offset - PAGE_SIZE)}><ChevronLeft size={16}/></Button>
      <Button title="下一页" disabled={offset + PAGE_SIZE >= page.total} onClick={() => goTo(offset + PAGE_SIZE)}><ChevronRight size={16}/></Button>
    </footer>
  </>
}
