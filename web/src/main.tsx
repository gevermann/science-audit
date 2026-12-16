import { lazy, Suspense, useEffect } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Route, Routes, useLocation } from 'react-router-dom'
import { registerRouteChunk, useRpc } from './api'
import { number } from './common'
import { Home } from './Home'
import { FindingDetail, PaperDetail, Methodology } from './Details'
import { ForesightLink, ForesightNavLink, initForesight } from './components/ForesightLink'
import { ExploreSkeleton } from './components/Skeletons'
import './style.css'

const loadExplore = () => import('./Explore').then((m) => ({ default: m.Explore }))
const Explore = lazy(loadExplore)
registerRouteChunk('/explore', () => {
  void loadExplore()
})

initForesight()

function Brand() {
  return (
    <ForesightLink className="brand" to="/">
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
    </ForesightLink>
  )
}

function App() {
  const overview = useRpc('stats.overview', {})
  const { pathname, hash } = useLocation()
  useEffect(() => {
    window.scrollTo(0, 0)
    if (pathname === '/') document.title = 'Science Audit — Reproducible Checks of Published Research'
    else if (pathname === '/explore') document.title = 'Where Bad Science Concentrates — Science Audit'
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
            <ForesightNavLink to="/explore">Where It Concentrates</ForesightNavLink>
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
          <Route
            path="/explore"
            element={
              <Suspense
                fallback={
                  <div className="inner">
                    <ExploreSkeleton />
                  </div>
                }
              >
                <Explore />
              </Suspense>
            }
          />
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
