import {
  ArrowLeft,
  ArrowRight,
  ChevronDown,
  Search,
  Eye,
  Globe,
  Landmark,
  Quote,
  Target,
  Orbit,
  ChartNoAxesCombined,
  FileWarning,
} from 'lucide-react'
import { ImpactPreview } from './components/ImpactBadge'
import { ForesightLink } from './components/ForesightLink'
import { FeedSkeleton } from './components/Skeletons'
import { useRef } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useRpc, type Overview, type Result, type Filters, type Facet, type Item } from './api'
import { number, title, label, Status, Card, ProofImage } from './common'

function Hero({ overview }: { overview: Result<Overview> }) {
  const { data: s } = overview
  const metrics = [
    [
      s?.confirmed_critical,
      'Critical findings',
      s
        ? number(s.outcome_changing_critical) + ' outcome-changing'
        : 'Outcome-changing or core evidence',
      'critical',
      Target,
    ],
    [s?.confirmed_high, 'High severity', 'Verified serious flaws', 'high', FileWarning],
    [s?.novel_high_crit_papers, 'Novel papers', 'No listing at the PubPeer check', 'novel', Orbit],
    [
      s?.flagship_or_high_cite_papers,
      'Flagship or highly cited',
      'Flagship venue or ≥200 citations',
      'flagship',
      Landmark,
    ],
  ] as const
  return (
    <section className="hero">
      <div>
        <span className="kicker">Research integrity index</span>
        <h1>
          The evidence,
          <br />
          <em>re-examined.</em>
        </h1>
        <p>
          We check the images, calculations and data behind published research. Explore the discrepancies
          and see which ones could change a paper’s conclusions.
        </p>
      </div>
      <div className="metrics">
        {metrics.map(([value, name, desc, color, Icon]) => (
          <div key={name} className={color}>
            <div className="flex items-center justify-between">
              <strong>
                {value === undefined ? (
                  <span className="skel skel-metric" aria-label="Loading" />
                ) : (
                  number(value)
                )}
              </strong>
              <Icon size={23} />
            </div>
            <b>{name}</b>
            <small>{desc}</small>
          </div>
        ))}
      </div>
    </section>
  )
}

function Spotlight({ items }: { items: Item[] }) {
  const rail = useRef<HTMLDivElement>(null)
  const visuals = items.filter((f) => f.visual_proofs.length)
  const move = (direction: number) => {
    const el = rail.current!
    const offset = (el.firstElementChild!.clientWidth + 20) * direction
    const max = el.scrollWidth - el.clientWidth
    const next = el.scrollLeft + offset
    el.scrollTo({ left: next < -1 ? max : next > max + 1 ? 0 : next, behavior: 'smooth' })
  }
  if (!visuals.length) return null
  return (
    <section className="spotlight">
      <div className="heading">
        <h2>3-second visual proof</h2>
        {visuals.length > 1 && (
          <div className={'flex gap-2 arrows count-' + visuals.length}>
            <button className="round" aria-label="Previous proof" onClick={() => move(-1)}>
              <ArrowLeft />
            </button>
            <button className="round" aria-label="Next proof" onClick={() => move(1)}>
              <ArrowRight />
            </button>
          </div>
        )}
      </div>
      <div className="rail" ref={rail}>
        {visuals.map((f) => (
          <article key={f.id}>
            <ProofImage proof={f.visual_proofs[0]} />
            <div className="caption">
              <span>Critical</span> · {f.journal_canonical} {f.year}
            </div>
            <h3>
              <ForesightLink to={'/finding/' + f.id}>{title(f)}</ForesightLink>
            </h3>
            <ImpactPreview paper={f} />
          </article>
        ))}
      </div>
    </section>
  )
}

function Select({
  name,
  value,
  options,
  change,
}: {
  name: string
  value: string
  options?: Facet[]
  change: (s: string) => void
}) {
  return (
    <label className="select">
      <select aria-label={name} value={value} onChange={(e) => change(e.target.value)}>
        <option value="">{name}</option>
        {value && !options?.some((o) => o.value === value) && (
          <option value={value}>{label(value)}</option>
        )}
        {options?.map((o) => (
          <option key={o.value} value={o.value}>
            {label(o.value)} ({number(o.count)})
          </option>
        ))}
      </select>
      <ChevronDown size={15} />
    </label>
  )
}

function Feed({ overview }: { overview?: Overview }) {
  const [params, setParams] = useSearchParams()
  const get = (key: string) => params.get(key) || ''
  const on = (key: string) => get(key) === '1'
  const array = (key: string) => (get(key) ? [get(key)] : undefined)
  const sort = get('sort')
  const request: Filters = {
    page: Math.max(1, Math.min(1e7, parseInt(get('page'), 10) || 1)),
    q: get('q'),
    sort: sort === 'newest' || sort === 'citations' || sort === 'real_world_impact' ? sort : 'impact',
    include_author_diagnostics: on('all'),
    exclude_legacy_cell_lines: !on('legacy'),
    impact_grades: on('impact') ? ['S', 'A'] : undefined,
    only_novel: on('novel'),
    only_with_visuals: on('visuals'),
    only_outcome_changing: on('outcome'),
    severities: on('outcome') ? ['critical'] : undefined,
    venue_tiers: on('flagship') ? ['flagship'] : undefined,
    min_citations: on('cited') ? 200 : undefined,
    fields: array('field'),
    journals: array('journal'),
    issue_types: array('issue'),
  }
  const { data, error, isFetching } = useRpc('findings.list', request, { keepPreviousData: true })
  const facets = useRpc('filters.options', {})
  const change = (key: string, value: string) => {
    const next = new URLSearchParams(params)
    next.delete('page')
    if (value) next.set(key, value)
    else next.delete(key)
    if (key === 'issue' && value === 'legacy_cell_line') next.set('legacy', '1')
    if (key === 'legacy' && !value && get('issue') === 'legacy_cell_line') next.delete('issue')
    setParams(next)
    if (key === 'page') document.getElementById('findings')?.scrollIntoView()
  }
  const toggle = (key: string) => change(key, on(key) ? '' : '1')
  const pills = [
    ['outcome', 'Outcome-changing (critical)', Target],
    ['impact', 'Grade S & A Impact', Globe],
    ['novel', 'Not on PubPeer', Orbit],
    ['visuals', 'Has visual proof', Eye],
    ['flagship', 'Flagship venues', Landmark],
    ['cited', '≥200 citations', Quote],
  ] as const
  const start = data && data.total ? (data.page - 1) * data.page_size + 1 : 0
  const first = data ? Math.max(1, Math.min(data.page - 2, data.total_pages - 4)) : 1
  return (
    <section id="findings">
      <div className="heading">
        <h2>Verified findings</h2>
        <ForesightLink className="text-link" to="/explore">
          <ChartNoAxesCombined size={17} /> Explore patterns
        </ForesightLink>
      </div>
      <div className="controls">
        <form
          className="search"
          onSubmit={(e) => {
            e.preventDefault()
            change('q', String(new FormData(e.currentTarget).get('q')).trim())
          }}
        >
          <Search size={19} />
          <input
            key={get('q')}
            type="search"
            aria-label="Search findings"
            placeholder="Search findings, papers, journals or PMC IDs"
            name="q"
            defaultValue={get('q')}
            onChange={(e) => {
              if (!e.target.value && get('q')) change('q', '')
            }}
          />
          <button>Search</button>
        </form>
        <Select
          name="Field"
          value={get('field')}
          options={facets.data?.fields}
          change={(v) => change('field', v)}
        />
        <Select
          name="Journal"
          value={get('journal')}
          options={facets.data?.journals}
          change={(v) => change('journal', v)}
        />
        <Select
          name="Issue type"
          value={get('issue')}
          options={facets.data?.issue_types}
          change={(v) => change('issue', v)}
        />
      </div>
      {facets.error && <Status error={facets.error} />}
      <div className="pills">
        {pills.map(([key, name, Icon]) => (
          <button key={key} aria-pressed={on(key)} onClick={() => toggle(key)}>
            <Icon size={15} />
            {name}
            {key === 'impact' && overview && (
              <span className="text-xs">({number(overview.grade_s_a_papers)} papers)</span>
            )}
          </button>
        ))}
        {params.size > 0 && (
          <button className="reset" onClick={() => setParams({})}>
            Reset all
          </button>
        )}
      </div>
      <div className="switches">
        <label>
          <input type="checkbox" checked={on('all')} onChange={() => toggle('all')} /> Include minor
          author diagnostics (medium/low)
        </label>
        <label>
          <input type="checkbox" checked={!on('legacy')} onChange={() => toggle('legacy')} /> Hide legacy
          cell-line warnings
        </label>
      </div>
      <div className="results">
        <span aria-live="polite">
          {data?.items.length
            ? 'Showing ' +
              number(start) +
              '–' +
              number(start + data.items.length - 1) +
              ' of ' +
              number(data.total) +
              ' verified findings'
            : data
              ? 'No results'
              : <span className="skel skel-line-sm inline-block align-middle" style={{ width: '180px' }} />}
        </span>
        <label className="select">
          Sort
          <select value={request.sort} onChange={(e) => change('sort', e.target.value)}>
            <option value="impact">Severity &amp; impact</option>
            <option value="real_world_impact">Paper influence</option>
            <option value="citations">Most cited</option>
            <option value="newest">Newest</option>
          </select>
          <ChevronDown size={15} />
        </label>
      </div>
      {error ? (
        <Status error={error} />
      ) : !data ? (
        <FeedSkeleton count={6} />
      ) : (
        <div className={isFetching ? 'feed-updating' : undefined}>
          {data.items.length === 0 && (
            <div className="status">
              No findings on this page.{' '}
              <button className="underline" onClick={() => setParams({})}>
                Clear filters
              </button>
            </div>
          )}
          {data.items.map((f) => (
            <Card key={f.id} item={f} />
          ))}
          {data.total_pages > 1 && (
            <nav aria-label="Pages" className="pages">
              <button
                aria-label="Previous page"
                disabled={data.page <= 1}
                onClick={() => change('page', String(data.page - 1))}
              >
                <ArrowLeft /> <span>Previous</span>
              </button>
              {Array.from({ length: Math.min(5, data.total_pages) }, (_, i) => first + i).map((n) => (
                <button
                  aria-current={n === data.page ? 'page' : undefined}
                  key={n}
                  onClick={() => change('page', String(n))}
                >
                  {n}
                </button>
              ))}
              <button
                aria-label="Next page"
                disabled={data.page >= data.total_pages}
                onClick={() => change('page', String(data.page + 1))}
              >
                <span>Next</span> <ArrowRight />
              </button>
            </nav>
          )}
        </div>
      )}
    </section>
  )
}
export function Home({ overview }: { overview: Result<Overview> }) {
  return (
    <>
      <Hero overview={overview} />
      {overview.error && <Status error={overview.error} />}
      {overview.data && <Spotlight items={overview.data.featured_findings} />}
      <Feed overview={overview.data} />
    </>
  )
}
