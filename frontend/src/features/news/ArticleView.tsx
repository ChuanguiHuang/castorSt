import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  ArrowLeft, ArrowUpRight, Bookmark, Check, ChevronDown, ChevronRight, ChevronUp, Copy,
  Hash, Link2, Maximize2, Minimize2, Newspaper, Type,
} from 'lucide-react'
import { SecurityLink, SecurityText, xueqiuSymbol } from '../../components/SecurityLink'
import { Button, Menu, MenuItem, Notice } from '../../components/ui/controls'
import { countLabel, dayLabel, get, type Detail, type Filters, type Ref } from './api'
import { NewsSummary, Priority } from './NewsList'
import { usePreference } from './preferences'

type Props = {
  id?: string
  month: string
  day: number | null
  index: number
  total: number
  isSaved: boolean
  toggleSave: () => void
  mobile: boolean
  focus: boolean
  toggleFocus: () => void
  linked: boolean
  back: () => void
  move: (step: number) => void
  follow: (id: string) => void
  change: (patch: Partial<Filters>) => void
  subjects: Ref[]
  addSubject: (subject: Ref) => void
}

function ReferenceList({ items, kind, onPick, selected }: {
  items: Ref[], kind: 'subject' | 'stock', onPick: (value: Ref) => void
  selected?: Ref[]
}) {
  const [expanded, expand] = useState(false)
  if (!items.length) return null
  return <div className="references">
    {(expanded ? items : items.slice(0, 6)).map((ref, index) => {
      const active = selected?.some(s => s.id === ref.id)
      if (kind === 'stock') return <span className="chip stock" key={ref.id + ref.name}>
        <button onClick={() => onPick(ref)} title={'筛选关联电报 · ' + ref.name}>{ref.name}</button>
        <SecurityLink code={ref.id}>
          {ref.id}{xueqiuSymbol(ref.id) && <ArrowUpRight size={13}/>}
        </SecurityLink>
      </span>
      const action = active ? '已选专题' : '添加专题'
      return <button className={'chip ' + kind + ' color-' + index % 5} key={ref.id + ref.name}
        aria-pressed={active} onClick={() => !active && onPick(ref)} title={action + ' · ' + ref.name}>
        <Hash size={13}/>{ref.name}
        {active && <Check size={12}/>}
      </button>
    })}
    {items.length > 6 && <button className="text-xs text-secondary" onClick={() => expand(!expanded)}>
      {expanded ? '收起' : '+' + (items.length - 6)}
    </button>}
  </div>
}

export function ArticleView(props: Props) {
  const { id, linked, index, total, mobile, focus, change } = props
  const [size, setSize] = usePreference('font', 17)
  const [copied, setCopied] = useState<'ok' | 'failed' | null>(null)
  const scroll = useRef<HTMLDivElement>(null)
  const query = useQuery({
    queryKey: ['article', props.month, props.day, id],
    queryFn: ({ signal }) => get<Detail>('/api/news/' + encodeURIComponent(id!) +
      '?month=' + props.month + (props.day ? '&day=' + props.day : ''), signal),
    enabled: Boolean(id),
  })
  const { article, related } = query.data ?? {}

  useEffect(() => {
    scroll.current?.scrollTo(0, 0)
    setCopied(null)
  }, [id])

  useEffect(() => {
    if (!copied) return
    const timer = setTimeout(() => setCopied(null), 1800)
    return () => clearTimeout(timer)
  }, [copied])

  async function copy() {
    if (!article) return
    try {
      await navigator.clipboard.writeText([article.title, article.body].filter(Boolean).join('\n\n'))
      setCopied('ok')
    } catch {
      setCopied('failed')
    }
  }

  function filterStock(stock: Ref) {
    change(props.subjects.length ? { stock } : { channel: 'all', saved: false, day: null, q: '', stock })
  }

  return <section className="article-pane" aria-label="电报详情">
    <header className="article-bar">
      {(mobile || linked) && <Button title="返回" onClick={props.back}><ArrowLeft size={18}/></Button>}
      {linked ? <span className="text-[13px] text-secondary">关联阅读</span> :
        <>
          <Button title="上一篇" disabled={!id || index <= 0} onClick={() => props.move(-1)}><ChevronUp size={18}/></Button>
          <Button title="下一篇" disabled={!id || index + 1 >= total} onClick={() => props.move(1)}><ChevronDown size={18}/></Button>
          {!!id && <span className="position">{countLabel(index + 1)} / {countLabel(total)}</span>}
        </>}
      <div className="ml-auto flex items-center gap-1">
        <Button title={props.isSaved ? '取消收藏' : '收藏电报'} aria-pressed={props.isSaved}
          className={props.isSaved ? 'text-primary' : ''} disabled={!id} onClick={props.toggleSave}>
          <Bookmark size={17} fill={props.isSaved ? 'currentColor' : 'none'}/>
        </Button>
        <Button title="复制全文" onClick={copy} disabled={!article}>
          {copied === 'ok' ? <Check size={17}/> : <Copy size={17}/>}
        </Button>
        <Menu label="正文字号" trigger={<Button title="正文字号"><Type size={18}/></Button>}>
          {[15, 17, 19, 21].map((v, i) => <MenuItem key={v} onClick={() => setSize(v)}>
            {['小', '标准', '大', '特大'][i]} · {v}px {size === v && <Check size={14}/>}
          </MenuItem>)}
        </Menu>
        {!mobile && <><span className="divider"/><Button title={focus ? '退出专注阅读' : '专注阅读'} onClick={props.toggleFocus}>
          {focus ? <Minimize2 size={17}/> : <Maximize2 size={17}/>}
        </Button></>}
      </div>
      {copied && <span className="toast" role="status">{copied === 'ok' ? '全文已复制' : '浏览器未允许复制'}</span>}
    </header>
    <div className="article-scroll" ref={scroll}>
      {query.error && !article ? <Notice error={query.error} retry={query.refetch}/> : article ?
        <article key={article.id}>
          <div className="byline">
            <Priority level={article.level}/>
            <span className="source">财联社</span><span>·</span>
            <time>{article.month.slice(0, 4)}年{dayLabel(article.month, article.day)}　{article.time}</time>
          </div>
          {article.title && <h1><SecurityText text={article.title} stocks={article.stocks}/></h1>}
          <div className="body-text" style={{ fontSize: size }}>
            {article.body.split(/\n+/).map((paragraph, i) =>
              <p key={i}><SecurityText text={paragraph} stocks={article.stocks}/></p>)}
          </div>
          <ReferenceList kind="subject" items={article.subjects} selected={props.subjects} onPick={props.addSubject}/>
          <ReferenceList kind="stock" items={article.stocks} onPick={filterStock}/>
          {!!related?.length && <section className="related">
            <h2><Link2 size={18}/>相关电报</h2>
            {related.map(item => <div className="related-item" key={item.id}>
              <time>{item.month !== article.month || item.day !== article.day
                ? item.month.slice(5) + '/' + String(item.day).padStart(2, '0') : item.time.slice(0, 5)}</time>
              <NewsSummary item={item} open={props.follow} related/>
              <ChevronRight size={15}/>
            </div>)}
          </section>}
        </article> :
        !id ? <div className="empty-state"><Newspaper size={30}/>选择一条电报阅读</div> :
          <div className="loading">载入正文…</div>}
    </div>
  </section>
}
