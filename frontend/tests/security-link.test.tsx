import assert from 'node:assert/strict'
import { test } from 'node:test'
import { renderToStaticMarkup } from 'react-dom/server'
import { SecurityText, xueqiuSymbol } from '../src/components/SecurityLink'
import { PoolTable } from '../src/features/market/PoolTable'

const index = { id: 'sh000001', name: '上证指数' }
const bank = { id: 'sz000001', name: '平安银行' }
const links = (html: string) => Array.from(html.matchAll(/href="https:\/\/www\.xueqiu\.com\/S\/(\w+)"/g), m => m[1])

test('CLS and pool formats preserve exchange and leading zeroes', () => {
  assert.deepEqual(['sz300916', '300916.SZ', '920010.BJ', 'sh000001', '000001.SZ'].map(xueqiuSymbol),
    ['SZ300916', 'SZ300916', 'BJ920010', 'SH000001', 'SZ000001'])
  for (const code of ['000001', 'sh00001', 'SZ300916?x', 'https://example.org', '000001.HK']) {
    assert.equal(xueqiuSymbol(code), undefined)
  }
})

test('only this article’s supplied names and qualified codes become links', () => {
  const text = '沪指、上证指数、平安银行（000001.SZ）、上证指数 SH000001，创业板指 SZ399006，000001'
  const html = renderToStaticMarkup(<SecurityText text={text} stocks={[index, bank, bank]}/>)
  assert.deepEqual(links(html), ['SH000001', 'SZ000001', 'SZ000001', 'SH000001', 'SH000001'])
  assert.equal(html.replace(/<[^>]+>/g, ''), text)
  assert.ok(html.includes('target="_blank" rel="noopener noreferrer"'))
  assert.equal(renderToStaticMarkup(<SecurityText text={text} stocks={[]}/>), text)
})

test('literal names, overlaps, ambiguous labels and invalid IDs', () => {
  const stocks = [
    { id: 'sz000001', name: '重名' }, { id: 'sh000001', name: '重名' },
    { id: 'sz000002', name: '*ST样例' }, { id: 'sz000003', name: '样例' },
    { id: 'invalid', name: '无效' },
  ]
  const html = renderToStaticMarkup(<SecurityText text="重名、*ST样例、样例、无效 <b>" stocks={stocks}/>)
  assert.deepEqual(links(html), ['SZ000002', 'SZ000003'])
  assert.ok(html.endsWith('无效 &lt;b&gt;'))
})

test('both pools separate external navigation from details and the watchlist', () => {
  for (const up of [true, false]) {
    const html = renderToStaticMarkup(<PoolTable up={up} rows={[{ thscode: '300916.SZ', name: '示例' }]}
      entered={new Set()} starred={new Set()} disabled={false} toggle={() => {}}/>)
    assert.deepEqual(links(html), ['SZ300916'])
    assert.match(html, /<a [^>]+><span><b>示例<\/b><small>300916\.SZ<\/small><\/span><\/a><button aria-expanded="false"/)
    assert.ok(html.includes('加入自选 · 示例'))
  }
})
