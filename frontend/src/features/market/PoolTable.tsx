import { useState } from 'react'
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronDown, Star } from 'lucide-react'
import { SecurityLink } from '../../components/SecurityLink'

export type PoolRow = {
  thscode: string
  name: string
  last_price?: number
  price_change_ratio_pct?: number
  is_st?: boolean
  is_new?: boolean
  limit_up_time?: string
  limit_up_reason?: string
  continue_day_text?: string
  continue_day_cnt?: number
  seal_money?: number
  max_seal_money?: number
  open_times?: number
  first_limit_time?: string
  last_limit_time?: string
  turnover_ratio_pct?: number
}

const common = [['name', '名称 / 代码'], ['last_price', '最新价'], ['price_change_ratio_pct', '涨跌幅']] as const
const upColumns = [...common, ['limit_up_time', '涨停时间'], ['continue_day_cnt', '连板'],
  ['seal_money', '封单额'], ['max_seal_money', '最大封单额'], ['open_times', '开板次数'],
  ['limit_up_reason', '涨停原因']] as const
const downColumns = [...common, ['first_limit_time', '首次跌停'], ['last_limit_time', '最后跌停'],
  ['turnover_ratio_pct', '换手率']] as const
type Field = (typeof upColumns | typeof downColumns)[number][0]
type Sort = { key: Field, asc: boolean }

function value(row: PoolRow, key: Field) {
  const n = row[key]
  if (key === 'continue_day_cnt' && (row.continue_day_text || n != null)) {
    return <span className="pool-board" data-multi={(row.continue_day_cnt ?? 0) > 1}>
      {row.continue_day_text || (n === 1 ? '首板' : n + '连板')}
    </span>
  }
  if (n == null || n === '') return <span className="pool-null">—</span>
  if (typeof n === 'string') return n
  if (key === 'seal_money' || key === 'max_seal_money') {
    return <span title={n.toLocaleString('zh-CN') + ' 元'}>{n >= 1e8 ? (n / 1e8).toFixed(2) + '亿' :
      n >= 1e4 ? (n / 1e4).toFixed(2) + '万' : n.toLocaleString('zh-CN')}</span>
  }
  if (key === 'price_change_ratio_pct') return (n > 0 ? '+' : '') + n.toFixed(2) + '%'
  if (key === 'turnover_ratio_pct') return n.toFixed(2) + '%'
  return key === 'last_price' ? n.toFixed(2) : n
}

type Props = {
  up: boolean, rows: PoolRow[], entered: Set<string>, starred: Set<string>, disabled: boolean,
  toggle: (row: PoolRow) => void
}

function Row({ row, up, entered, starred, disabled, toggle }: Omit<Props, 'rows'> & { row: PoolRow }) {
  const [expanded, expand] = useState(false)
  const selected = starred.has(row.thscode)
  const columns = up ? upColumns : downColumns
  const label = row.name || row.thscode
  return <>
    <tr className="pool-line" data-entered={entered.has(row.thscode)}>
      <td className="pool-star">
        <button disabled={disabled} aria-pressed={selected} onClick={() => toggle(row)}
          title={(selected ? '移出自选 · ' : '加入自选 · ') + label}>
          <Star size={15} fill={selected ? 'currentColor' : 'none'}/>
        </button>
      </td>
      <th scope="row"><div className="pool-name">
        <SecurityLink code={row.thscode}>
          <span><b>{label}{entered.has(row.thscode) && <i>新</i>}</b><small>{row.thscode}</small></span>
        </SecurityLink>
        <button aria-expanded={expanded} onClick={() => expand(!expanded)}
          title={(expanded ? '收起' : '展开') + '详情 · ' + label}>
          <ChevronDown size={15}/>
        </button>
      </div></th>
      {columns.map(([key]) => key === 'name' ? null :
        <td key={key} data-field={key}>
          {key === 'limit_up_reason' && row.limit_up_reason ?
            <button title={row.limit_up_reason} className="pool-reason" onClick={() => expand(!expanded)}
              aria-expanded={expanded}>{row.limit_up_reason}</button> : value(row, key)}
        </td>)}
    </tr>
    {expanded && <tr className="pool-details"><td colSpan={columns.length + 1}>
      <dl>{columns.map(([key, title]) => key === 'name' || key === 'last_price' || key === 'price_change_ratio_pct'
        ? null : <div key={key} data-field={key}><dt>{title}</dt><dd>{value(row, key)}</dd></div>)}</dl>
    </td></tr>}
  </>
}

export function PoolTable({ rows, ...props }: Props) {
  const { up } = props
  const columns = up ? upColumns : downColumns
  const [sort, setSort] = useState<Sort>({ key: up ? 'limit_up_time' : 'last_limit_time', asc: false })
  const list = [...rows].sort((a, b) => {
    const left = a[sort.key], right = b[sort.key]
    if (left == null || right == null) return Number(left == null) - Number(right == null)
    const order = typeof left === 'number' ? left - Number(right) : left.localeCompare(String(right), 'zh-CN')
    return (sort.asc ? order : -order) || a.thscode.localeCompare(b.thscode)
  })
  return <div className="pool-scroll">
    <table className="pool-table" aria-label={up ? '涨停股票' : '跌停股票'}>
      <thead><tr><th aria-label="自选" className="pool-star"/>
        {columns.map(([key, label]) => {
          const active = sort.key === key
          const Icon = active ? sort.asc ? ArrowUp : ArrowDown : ArrowUpDown
          return <th scope="col" data-field={key} key={key}
            aria-sort={active ? sort.asc ? 'ascending' : 'descending' : 'none'}>
            <button onClick={() => setSort({ key, asc: active ? !sort.asc : key === 'name' })}>
              {label}<Icon size={12}/>
            </button>
          </th>
        })}
      </tr></thead>
      <tbody>{list.map(row => <Row {...props} key={row.thscode} row={row}/>)}</tbody>
    </table>
  </div>
}
