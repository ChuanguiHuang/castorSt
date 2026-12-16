import { useQuery } from '@tanstack/react-query'

export type Stock = { thscode: string, name: string | null }
export type Watchlist = { version: string, stocks: string[] }
export type Quote = Stock & {
  stale: boolean
  last_price?: number
  price_change?: number
  price_change_ratio_pct?: number
  open_price?: number
  high_price?: number
  low_price?: number
  prev_price?: number
  turnover?: number
  volume?: number
  source_time?: number
}
export const phases = {
  before: '等待开盘', live: '交易中', break: '午间休市', closed: '已收盘', holiday: '休市', unknown: '等待采集',
}
export type Quotes = Watchlist & {
  day: string
  phase: keyof typeof phases
  state: 'ok' | 'partial' | 'offline' | 'error' | null
  received_at: string | null
  rows: Quote[]
}

export class MarketError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, signal?: AbortSignal, body?: Watchlist): Promise<T> {
  const res = await fetch('/api/market/' + path, {
    signal, method: body ? 'PUT' : 'GET', cache: 'no-store',
    headers: { 'X-CastorSt': 'watchlist', ...(body && { 'Content-Type': 'application/json' }) },
    body: body && JSON.stringify(body),
  })
  const data = await res.json().catch(() => null)
  if (!res.ok || data == null) {
    throw new MarketError(res.status, typeof data?.detail === 'string' ? data.detail : '行情服务暂不可用')
  }
  return data
}

export const getQuotes = (signal: AbortSignal) => request<Quotes>('quotes', signal)
export const search = (q: string, signal: AbortSignal) =>
  request<Stock[]>('search?q=' + encodeURIComponent(q), signal)
export const save = (list: Watchlist) => request<Watchlist>('watchlist', undefined, list)
export function useWatchlist() {
  return useQuery({
    queryKey: ['market', 'watchlist'], queryFn: ({ signal }) => request<Watchlist>('watchlist', signal),
    staleTime: 15000, refetchInterval: 30000, retry: false,
  })
}
