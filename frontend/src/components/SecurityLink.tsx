import type { ReactNode } from 'react'

// CLS uses sh600000 / 920010.BJ. The pools use 600000.SH.
export function xueqiuSymbol(code: string) {
  const value = code.trim().toUpperCase()
  if (/^(SH|SZ|BJ)\d{6}$/.test(value)) return value
  const match = /^(\d{6})\.(SH|SZ|BJ)$/.exec(value)
  return match ? match[2] + match[1] : undefined
}

export function SecurityLink({ code, children }: { code: string, children: ReactNode }) {
  const symbol = xueqiuSymbol(code)
  if (!symbol) return children
  return <a className="security-link" href={'https://www.xueqiu.com/S/' + symbol}
    target="_blank" rel="noopener noreferrer" title={'在雪球查看 ' + symbol + '（新标签页）'}>
    {children}
  </a>
}

type TextProps = { text: string, stocks: { id: string, name: string }[] }

export function SecurityText({ text, stocks = [] }: TextProps) {
  if (!stocks.length) return text
  const symbols = new Set<string>()
  const names = new Map<string, string | null>()
  for (const { id, name } of stocks) {
    const symbol = xueqiuSymbol(id)
    if (!symbol) continue
    symbols.add(symbol)
    const label = name.trim().toUpperCase()
    if (!label || label === id.toUpperCase()) continue
    // A shared name cannot identify an exchange. Explicit tickers still work.
    names.set(label, names.has(label) && names.get(label) !== symbol ? null : symbol)
  }
  if (!symbols.size) return text
  const labels = [...names.keys()].sort((a, b) => b.length - a.length)
    .map(name => name.replace(/[.*+?^$()|[\]{}\\]/g, '\\$&'))
  const code = /\b(?:(?:SH|SZ|BJ)\d{6}|\d{6}\.(?:SH|SZ|BJ))\b/
  const pattern = new RegExp('(' + [code.source, ...labels].join('|') + ')', 'i')
  return text.split(pattern).map((part, index) => {
    if (index % 2 === 0) return part
    const symbol = xueqiuSymbol(part) ?? names.get(part.toUpperCase())
    return symbol && symbols.has(symbol) ? <SecurityLink key={index} code={symbol}>{part}</SecurityLink> : part
  })
}
