import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Reader } from './features/news/Reader'
import './style.css'

const client = new QueryClient({
  defaultOptions: { queries: { staleTime: Infinity, retry: 1 } },
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={client}>
      <Reader />
    </QueryClientProvider>
  </StrictMode>,
)
