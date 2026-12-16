import { useEffect, useRef, useState, type PointerEvent } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { useQuery } from '@tanstack/react-query'
import { ArrowDown, ArrowUp, Check, GripVertical, ListPlus, MinusCircle, Plus, Search, X } from 'lucide-react'
import { Button } from '../../components/ui/controls'
import { MarketError, normalizeCode, save, search, type Quotes, type Stock } from './api'

type Props = {
  initial: Quotes
  mode: 'manage' | 'add'
  close: () => void
  reload: () => Promise<void>
  saved: (count: number) => Promise<void>
}

function rowAt(event: PointerEvent<HTMLSpanElement>) {
  const list = event.currentTarget.closest('ol')
  const row = document.elementFromPoint(event.clientX, event.clientY)?.closest('li')
  if (list && row?.parentElement === list) return Number(row.dataset.position)
}

function SearchStocks({ stocks, add }: { stocks: Stock[], add: (matches: Stock[]) => void }) {
  const [input, setInput] = useState('')
  const [query, setQuery] = useState('')
  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(input.trim()), 320)
    return () => window.clearTimeout(timer)
  }, [input])
  const matches = useQuery({
    queryKey: ['market', 'lookup', query], queryFn: ({ signal }) => search(query, signal),
    enabled: !!query, staleTime: 60000, retry: false,
  })
  return <>
    <label className="market-search">
      <Search size={17}/>
      <input placeholder="搜索股票或 ETF 名称、代码" aria-label="搜索股票或 ETF 名称、代码" maxLength={40}
        value={input} onChange={e => setInput(e.target.value)}/>
      {input && <Button title="清空搜索" onClick={() => setInput('')}><X size={15}/></Button>}
    </label>
    {input.trim() && <div className="stock-results">
      {query !== input.trim() || matches.isPending ? <p>搜索中…</p> :
        matches.error ? <p role="alert">{matches.error.message} <button onClick={() => void matches.refetch()}>重试</button></p> :
        !matches.data?.length ? <p>没有找到匹配的 A 股或 ETF</p> :
        matches.data.map(stock => {
          const included = stocks.some(row => row.thscode === stock.thscode)
          return <button key={stock.thscode} disabled={included} onClick={() => add([stock])}>
            <b title={stock.name ?? undefined}>{stock.name}</b><span>{stock.thscode}
              {stock.asset_type === 'fund-etf' && <em className="etf-tag">ETF</em>}</span>
            {included ? <><Check size={14}/>已添加</> : <><Plus size={14}/>添加</>}
          </button>
        })}
    </div>}
  </>
}

function Batch({ add, stocks, done }: { add: (matches: Stock[]) => void, stocks: Stock[], done: () => void }) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const abort = useRef<AbortController | null>(null)
  useEffect(() => () => abort.current?.abort(), [])
  async function importCodes() {
    const list = [...new Set(text.split(/[\s,，、;；]+/).filter(Boolean).map(normalizeCode))]
    const invalid = list.filter(code => !/^\d{6}(\.(SH|SZ|BJ))?$/.test(code))
    if (!list.length || invalid.length) {
      setMessage(invalid.length ? '格式有误：' + invalid.join('、') : '请粘贴股票或 ETF 代码')
      return
    }
    const controller = new AbortController()
    abort.current = controller
    setBusy(true)
    const codes = new Set(stocks.map(stock => stock.thscode))
    const found: Stock[] = []
    try {
      for (const [i, code] of list.entries()) {
        if (codes.has(code)) continue
        setMessage('校验中 ' + (i + 1) + ' / ' + list.length)
        if (i) await new Promise(resolve => setTimeout(resolve, 240))
        const matches = await search(code, controller.signal)
        if (matches.length !== 1) {
          setMessage('无法唯一匹配股票或 ETF ' + code + '，请核对后重试')
          return
        }
        if (!codes.has(matches[0].thscode)) found.push(matches[0])
        codes.add(matches[0].thscode)
      }
      if (!found.length) { setMessage('这些代码已在自选中'); return }
      add(found)
      done()
    } catch (e) {
      if (!controller.signal.aborted) setMessage((e as Error).message)
    } finally { setBusy(false) }
  }
  return <div className="stock-batch">
    <textarea aria-label="批量股票和 ETF 代码" value={text} disabled={busy}
      placeholder={'粘贴代码，用逗号、空格或换行分隔\n例如 600519, 000001.SZ, 588170.SH'}
      onChange={e => { setText(e.target.value); setMessage('') }}/>
    <div><span role="status">{message}</span>
      <Button size="sm" variant="soft" disabled={!text.trim() || busy} onClick={importCodes}>校验并添加</Button>
    </div>
  </div>
}

export function WatchlistEditor({ initial, mode, close, saved, reload }: Props) {
  const [base] = useState(initial)
  const [stocks, setStocks] = useState<Stock[]>(base.rows)
  const [batch, showBatch] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState(false)
  const [clear, confirmClear] = useState(false)
  const [drop, setDrop] = useState<number>()
  const modified = stocks.map(s => s.thscode).join(',') !== base.stocks.join(',')
  function update(next: Stock[] | ((current: Stock[]) => Stock[])) {
    setStocks(next)
    setError('')
    confirmClear(false)
  }
  function add(found: Stock[]) {
    update(current => [...current, ...found.filter(s => !current.some(row => row.thscode === s.thscode))])
  }
  function move(index: number, target: number) {
    if (index === target) return
    const next = [...stocks]
    const [item] = next.splice(index, 1)
    next.splice(target, 0, item)
    update(next)
  }
  async function submit() {
    if (!stocks.length && !clear) { confirmClear(true); return }
    setSaving(true)
    try {
      await save({ version: base.version, stocks: stocks.map(s => s.thscode) })
      await saved(stocks.length)
    } catch (e) {
      setConflict(e instanceof MarketError && e.status === 409)
      setError((e as Error).message)
    } finally { setSaving(false) }
  }
  return <Dialog.Root open onOpenChange={open => { if (!open && !saving) close() }}>
    <Dialog.Portal>
      <Dialog.Overlay className="watch-overlay"/>
      <Dialog.Content className="watch-editor" aria-describedby={undefined} onOpenAutoFocus={e => {
        e.preventDefault()
        const panel = e.currentTarget as HTMLElement
        panel.querySelector<HTMLElement>(mode === 'add' ? 'input' : 'h2')?.focus()
      }} onPointerDownOutside={e => { if (modified) e.preventDefault() }}>
        <header>
          <Dialog.Title tabIndex={-1}>{mode === 'add' ? '添加股票或 ETF' : '管理自选'}</Dialog.Title>
          <Button size="sm" onClick={() => showBatch(!batch)} disabled={saving}>
            {batch ? <Search size={15}/> : <ListPlus size={17}/>}{batch ? '返回搜索' : '批量导入'}
          </Button>
          <Dialog.Close asChild><Button title="关闭" disabled={saving}><X size={18}/></Button></Dialog.Close>
        </header>
        <fieldset disabled={saving} className="watch-find">
          {batch ? <Batch add={add} stocks={stocks} done={() => showBatch(false)}/> :
            <SearchStocks add={add} stocks={stocks}/>}
        </fieldset>
        <div className="watch-label">
          <strong>我的自选 · {stocks.length}</strong><span>拖动排序</span>
          <button disabled={!stocks.length || saving} onClick={() => update([])}>清空列表</button>
        </div>
        <ol>
          {stocks.map((row, i) => <li key={row.thscode} data-position={i} data-over={drop === i}>
            <span className="stock-handle" title="拖动排序" onPointerDown={e => {
              if (saving || !e.isPrimary || e.button !== 0) return
              e.preventDefault()
              e.currentTarget.setPointerCapture(e.pointerId)
              setDrop(i)
            }} onPointerMove={e => {
              if (!e.currentTarget.hasPointerCapture(e.pointerId)) return
              const list = e.currentTarget.closest('ol')!
              const box = list.getBoundingClientRect()
              if (e.clientY < box.top + 16) list.scrollTop -= 12
              if (e.clientY > box.bottom - 16) list.scrollTop += 12
              setDrop(rowAt(e))
            }} onPointerUp={e => {
              if (!e.currentTarget.hasPointerCapture(e.pointerId)) return
              const next = rowAt(e)
              setDrop(undefined)
              if (next != null && !saving) move(i, next)
            }} onLostPointerCapture={() => setDrop(undefined)}><GripVertical size={17}/></span>
            <b title={row.name ?? undefined}>{row.name || row.thscode.slice(0, 6)}</b><span>{row.thscode}
              {row.asset_type === 'fund-etf' && <em className="etf-tag">ETF</em>}</span>
            <Button title={'上移 ' + row.thscode} disabled={i === 0 || saving} onClick={() => move(i, i-1)}><ArrowUp size={15}/></Button>
            <Button title={'下移 ' + row.thscode} disabled={i === stocks.length-1 || saving} onClick={() => move(i, i+1)}><ArrowDown size={15}/></Button>
            <Button title={'移除 ' + row.thscode} disabled={saving} onClick={() => update(stocks.filter(s => s !== row))}>
              <MinusCircle size={16}/>
            </Button>
          </li>)}
          {!stocks.length && <li className="watch-none">列表为空，可搜索或批量添加股票和 ETF</li>}
        </ol>
        {clear && <p role="alert">清空后将停止采集自选行情，确认清空全部自选？</p>}
        {error && <p role="alert">{error}</p>}
        <footer>
          <span>{modified ? '有未保存的更改' : '保存后将在下一轮采集生效'}</span>
          <Button size="sm" variant="outline" onClick={close} disabled={saving}>取消</Button>
          {conflict ? <button className="market-primary" onClick={reload}>重新载入</button> :
            <button className="market-primary" disabled={saving || !modified} onClick={submit}>
              {saving ? '保存中…' : clear ? '确认清空' : '保存'}
            </button>}
        </footer>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}
