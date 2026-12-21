import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { applyTheme, DEFAULT_THEME } from './lib/theme.ts'

// Light by default, set before the first render (no inline script: strict CSP).
applyTheme(DEFAULT_THEME, document.documentElement)

const root = document.getElementById('root')
if (root === null) throw new Error('Missing #root element in index.html')

createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
