import { useEffect } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { useRpc } from './api'
import { Home } from './Home'
import { Pipeline } from './Pipeline'
import { FindingDetail, PaperDetail, Methodology } from './Details'
import { ExternalLink } from './components/ExternalLink'
import { ForesightLink, ForesightNavLink, initForesight } from './components/ForesightLink'
import { Mark } from './components/Mark'
import { scrollToFindings } from './motion'
import './style.css'

initForesight()

function Brand() {
  return (
    <ForesightLink className="brand" to="/">
      <Mark />
      Audit Science
    </ForesightLink>
  )
}

function App() {
  const overview = useRpc('stats.overview', {})
  const { pathname, hash, key } = useLocation()
  useEffect(() => {
    if (pathname === '/') document.title = 'Audit Science — What peer review missed'
    else if (pathname === '/methodology') document.title = 'Methodology — Audit Science'
  }, [pathname])
  useEffect(() => {
    if (hash === '#findings') scrollToFindings()
  }, [key, hash])
  useEffect(() => {
    if (!window.location.hash) window.scrollTo(0, 0)
  }, [pathname])
  return (
    <>
      <header>
        <div className="wrap mast">
          <Brand />
          <nav>
            <ForesightNavLink to="/#findings">Findings</ForesightNavLink>
            <ForesightNavLink to="/methodology">Methodology</ForesightNavLink>
          </nav>
        </div>
      </header>
      <main className="wrap">
        <Routes>
          <Route path="/" element={<Home overview={overview} />} />
          <Route path="/pipeline" element={<Pipeline />} />
          <Route path="/explore" element={<Navigate to="/#findings" replace />} />
          <Route path="/methodology" element={<Methodology />} />
          <Route path="/finding/:id" element={<FindingDetail />} />
          <Route path="/paper/:pmcid" element={<PaperDetail />} />
          <Route
            path="*"
            element={
              <div className="status">
                Page not found. <ForesightLink to="/">View findings</ForesightLink>
              </div>
            }
          />
        </Routes>
      </main>
      <footer className="wrap flex flex-col items-start gap-5 md:flex-row md:items-center md:justify-between">
        <Brand />
        <div className="flex flex-col gap-3 sm:flex-row sm:gap-6">
          <ForesightLink to="/methodology">How we verify findings ↗</ForesightLink>
          <ExternalLink href="https://github.com/marcusbuffett/science-audit">
            Open-source audit code on GitHub
          </ExternalLink>
        </div>
      </footer>
    </>
  )
}
createRoot(document.getElementById('root')!).render(
  <BrowserRouter>
    <App />
  </BrowserRouter>,
)
