export type Channel = 'all' | 'red' | 'announcement' | 'watch' | 'hk_us' | 'fund' | 'remind'
export type Ref = { id: string, name: string }
export type Options = { subjects: Ref[], stocks: Ref[] }
export type CalendarMonth = { month: string, days: number[] }
export type Order = 'featured' | 'newest' | 'oldest'
export type Filters = {
  channel: Channel
  month: string
  day: number | null
  q: string
  subjects: Ref[]
  stock?: Ref
  order: Order
  saved: boolean
}

export type Headline = {
  id: string
  month: string
  day: number
  time: string
  title: string
  preview: string
  level: 'A' | 'B' | 'C'
  topic: string | null
  channels: Channel[]
  stocks: Ref[]
}
export type Page = { total: number, offset: number, counts: Partial<Record<Channel, number>>, items: Headline[] }
export type Detail = {
  article: Headline & { body: string, subjects: Ref[] }
  related: Headline[]
}

export const PAGE_SIZE = 50

export function newsUrl(filters: Filters, target: number | string, saved: string[]) {
  const { channel, month, day, q, order, subjects, stock } = filters
  const params = new URLSearchParams({ channel, month, order, limit: String(PAGE_SIZE) })
  params.set(typeof target === 'number' ? 'offset' : 'anchor', String(target))
  if (day) params.set('day', String(day))
  if (q.trim()) params.set('q', q.trim())
  for (const id of subjects.map(s => s.id).sort()) params.append('subject', id)
  if (stock) params.set('stock', stock.id)
  if (filters.saved) params.set('ids', saved.join(','))
  return '/api/news?' + params
}

export async function get<T>(url: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(url, { signal })
  if (!response.ok) {
    const result = await response.json().catch(() => null)
    throw new Error(typeof result?.detail === 'string' ? result.detail : '无法读取本地电报')
  }
  return response.json()
}

export const dayLabel = (month: string, day: number | null) =>
  Number(month.slice(5)) + '月' + (day ? day + '日' : '整月')
export const countLabel = (count: number) => count.toLocaleString('en-US')
