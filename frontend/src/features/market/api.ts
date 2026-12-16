import { useQuery, useQueryClient } from '@tanstack/react-query'
import { appendSamples, type SampleBatch } from './intraday'

export type Stock = { thscode: string, name: string | null, asset_type: 'a-share' | 'fund-etf' }
export const normalizeCode = (input: string) =>
  input.trim().toUpperCase().replace(/^(SH|SZ|BJ)[:：](\d{6})$/, '$2.$1')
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
  minute?: number | null
}
export type Point = [minute: number, price: number]
type Intraday = { day: string, series: Record<string, Point[]> }
export const phases = {
  before: '等待开盘', live: '交易中', break: '午间休市', closed: '已收盘', holiday: '休市', unknown: '等待采集',
}
export type Quotes = Watchlist & {
  public: boolean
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

export function needsLogin(error: unknown) {
  return error instanceof MarketError && error.status === 401
}

export async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const res = await fetch('/api/market/' + path, {
    ...options, cache: 'no-store', mode: 'same-origin', redirect: 'error',
    headers: { 'X-CastorSt': 'watchlist', ...options.headers },
  })
  const data = await res.json().catch(() => null)
  if (!res.ok || data == null) {
    throw new MarketError(res.status, typeof data?.detail === 'string' ? data.detail : '行情服务暂不可用')
  }
  return data
}

export const login = (password: string) =>
  request('session', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ password }) })
export const logout = () => request('session', { method: 'DELETE' })
export const getQuotes = (signal: AbortSignal) => request<Quotes>('quotes', { signal })
export function useIntraday(day: string, version: string, rows: Quote[]) {
  // One batch per new minute. Live quotes move the endpoint between batches.
  const minute = rows.reduce((m, r) => Math.max(m, r.minute ?? -1), -1)
  return useQuery({
    queryKey: ['market', 'intraday', day, version, minute],
    queryFn: ({ signal }) => request<Intraday>('intraday', { signal }),
    placeholderData: prev => prev?.day === day ? prev : undefined,
    gcTime: 0, retry: false, refetchOnWindowFocus: 'always',
    refetchInterval: q => q.state.error && !needsLogin(q.state.error) ? 15000 : false,
  })
}

export function useSamples(day: string, code: string, live: boolean) {
  const client = useQueryClient()
  const queryKey = ['market', 'samples', day, code]
  return useQuery<Point[]>({
    queryKey, gcTime: 0, staleTime: 0, retry: false,
    refetchInterval: q => needsLogin(q.state.error) ? false : live ? 3000 : 15000,
    queryFn: async ({ signal }) => {
      const previous = client.getQueryData<Point[]>(queryKey) ?? []
      const path = 'intraday/samples?thscode=' + encodeURIComponent(code) + '&offset=' + previous.length
      const batch = await request<SampleBatch>(path, { signal })
      return appendSamples(previous, batch, day)
    },
  })
}
export const search = (q: string, signal: AbortSignal) =>
  request<Stock[]>('search?q=' + encodeURIComponent(q), { signal })
export const save = (list: Watchlist) => request<Watchlist>('watchlist', {
  method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(list),
})
export function useWatchlist() {
  return useQuery({
    queryKey: ['market', 'watchlist'], queryFn: ({ signal }) => request<Watchlist>('watchlist', { signal }),
    staleTime: 15000, refetchInterval: q => needsLogin(q.state.error) ? false : 30000, retry: false,
  })
}
