import { createRoot } from 'react-dom/client'
import { BrowserRouter, Link, NavLink, Route, Routes, useLocation } from 'react-router-dom'
import { useEffect } from 'react'
import { useRpc } from './api'
import { number } from './common'
import { Home } from './Home'
import { Explore } from './Explore'
import { FindingDetail, PaperDetail, Methodology } from './Details'
import './style.css'

function Brand() {
  return (
    <Link className="brand" to="/">
      <svg width="35" height="35" viewBox="0 0 36 36" aria-hidden="true">
        {Array.from({ length: 12 }, (_, i) => (
          <path
            key={i}
            d="M18 1 L22 1.7 19 13 17 13Z"
            fill="currentColor"
            transform={'rotate(' + i * 30 + ' 18 18)'}
          />
        ))}
      </svg>
      Science Audit
    </Link>
  )
}

function App() {
  const overview = useRpc('stats.overview', {})
  const { pathname, hash } = useLocation()
  useEffect(() => {
    window.scrollTo(0, 0)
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
            <NavLink to="/">Findings</NavLink>
            <NavLink to="/explore">Where It Concentrates</NavLink>
            <NavLink to="/methodology">Methodology</NavLink>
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
          <Route path="/explore" element={<Explore />} />
          <Route path="/methodology" element={<Methodology />} />
          <Route path="/finding/:id" element={<FindingDetail />} />
          <Route path="/paper/:pmcid" element={<PaperDetail />} />
          <Route
            path="*"
            element={
              <div className="status">
                Page not found. <Link to="/">View findings</Link>
              </div>
            }
          />
        </Routes>
      </main>
      <footer className="wrap flex flex-wrap items-center gap-5 justify-between">
        <Brand />
        <Link to="/methodology">How we verify findings ↗</Link>
      </footer>
    </>
  )
}
createRoot(document.getElementById('root')!).render(
  <BrowserRouter>
    <App />
  </BrowserRouter>,
)
