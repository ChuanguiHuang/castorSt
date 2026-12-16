import { useEffect, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'

const shanghai = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
})

export function todayInShanghai() {
  const date = shanghai.format(new Date())
  return { month: date.slice(0, 7), day: Number(date.slice(8)) }
}

type Status = '连接中' | '实时' | '采集延迟' | '重连中'

export function useLiveNews() {
  const client = useQueryClient()
  const [today, setToday] = useState(todayInShanghai)
  const [status, setStatus] = useState<Status>('连接中')
  useEffect(() => {
    let stream: EventSource
    let connectedAt = 0
    let lastPulse = Date.now()
    let lastCheck = 0
    let interval = 15000
    function refresh() {
      lastCheck = Date.now()
      // The server applies the active filters. Reconcile after a disconnect
      // even if the next poll contains no new observations.
      void client.invalidateQueries({ predicate: ({ queryKey: [kind, month, day] }) =>
        month === today.month && (kind === 'options' ||
          ((kind === 'news' || kind === 'article') && (day === today.day || day === null))) })
    }
    function connect() {
      connectedAt = Date.now()
      stream = new EventSource('/api/events')
      stream.onmessage = event => {
        const pulse = JSON.parse(event.data)
        if (pulse.offline) { setStatus('重连中'); return }
        if (pulse.sync) { refresh(); return }
        interval = pulse.interval * 1000
        lastPulse = Date.now()
        setStatus(pulse.ok ? '实时' : '采集延迟')
        if (pulse.changed || lastPulse - lastCheck > 60000) refresh()
      }
      stream.onerror = () => setStatus('重连中')
    }
    connect()
    function check() {
      const now = todayInShanghai()
      if (now.day !== today.day || now.month !== today.month) {
        setToday(now)
        void client.invalidateQueries({ queryKey: ['calendar'] })
        return
      }
      const timeout = Math.max(30000, interval * 2 + 5000)
      const silent = Date.now() - lastPulse > timeout
      if (silent) {
        setStatus(stream.readyState === EventSource.OPEN ? '采集延迟' : '重连中')
      }
      // A proxy can keep the downstream socket open after an upstream restart.
      // EventSource also stops reconnecting after some HTTP error responses.
      if (stream.readyState === EventSource.CLOSED || (silent && Date.now() - connectedAt > timeout)) {
        stream.close()
        connect()
      }
      if (Date.now() - lastCheck > (!silent && stream.readyState === EventSource.OPEN ? 75000 : 15000)) refresh()
    }
    function resume() {
      if (document.visibilityState === 'visible') { check(); refresh() }
    }
    const timer = window.setInterval(check, 5000)
    document.addEventListener('visibilitychange', resume)
    return () => {
      stream.close()
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', resume)
    }
  }, [client, today])
  return { today, status }
}
