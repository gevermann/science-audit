import { useEffect } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { useRpc } from './api'
import { number } from './common'
import { Home } from './Home'
import { FindingDetail, PaperDetail, Methodology } from './Details'
import { ForesightLink, ForesightNavLink, initForesight } from './components/ForesightLink'
import { Mark } from './components/Mark'
import './style.css'

initForesight()

function Brand() {
  return (
    <ForesightLink className="brand" to="/">
      <Mark />
      Science Audit
    </ForesightLink>
  )
}

function App() {
  const overview = useRpc('stats.overview', {})
  const { pathname, hash } = useLocation()
  useEffect(() => {
    window.scrollTo(0, 0)
    if (pathname === '/') document.title = 'Science Audit — Reproducible Checks of Published Research'
    else if (pathname === '/methodology') document.title = 'Methodology — Science Audit'
  }, [pathname])
  useEffect(() => {
    if (hash === '#findings') document.getElementById('findings')?.scrollIntoView()
  }, [pathname, hash, overview.data])
  return (
    <>
      <header>
        <div className="wrap mast">
          <Brand />
          <nav>
            <ForesightNavLink to="/">Findings</ForesightNavLink>
            <ForesightNavLink to="/methodology">Methodology</ForesightNavLink>
          </nav>
          {overview.data && (
            <span className="live">
              <i />
              {number(overview.data.total_papers)} papers audited
            </span>
          )}
        </div>
      </header>
      <main className="wrap">
        <Routes>
          <Route path="/" element={<Home overview={overview} />} />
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
      <footer className="wrap flex flex-wrap items-center gap-5 justify-between">
        <Brand />
        <ForesightLink to="/methodology">How we verify findings ↗</ForesightLink>
      </footer>
    </>
  )
}
createRoot(document.getElementById('root')!).render(
  <BrowserRouter>
    <App />
  </BrowserRouter>,
)
