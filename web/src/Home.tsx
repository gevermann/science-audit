import { ArrowDownRight, ArrowLeft, ArrowRight, ChevronDown, Search, Eye, Globe, Landmark, Quote, Target } from 'lucide-react'
import { useSearchParams } from 'react-router-dom'
import { FeedSkeleton } from './components/Skeletons'
import { ForesightLink } from './components/ForesightLink'
import { useRpc, type Overview, type Result, type Filters, type Facet } from './api'
import { FeaturedFindings } from './components/featured/FeaturedFindings'
import { number, label, Status, Card } from './common'

function Hero({ overview }: { overview?: Overview }) {
  return (
    <section className="hero">
      <div>
        <h1>
          <span className="correction">
            <del aria-hidden="true">Peer</del>
            <ins>AI</ins>
          </span>{' '}
          review
        </h1>
        <p>
          We recheck the images, data and calculations behind published research.
        </p>
      </div>
      <div className="audit-totals">
        <div>
          <strong>{overview ? number(overview.total_papers) : '—'}</strong>
          <span>Papers audited</span>
        </div>
        <ForesightLink to="/#findings">
          <strong>{overview ? number(overview.confirmed_critical + overview.confirmed_high) : '—'}</strong>
          <span>Findings <ArrowDownRight size={19} aria-hidden="true" /></span>
        </ForesightLink>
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
    exclude_legacy_cell_lines: get('issue') !== 'legacy_cell_line',
    impact_grades: on('impact') ? ['S', 'A'] : undefined,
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
    setParams(next)
    if (key === 'page') document.getElementById('findings')?.scrollIntoView()
  }
  const toggle = (key: string) => change(key, on(key) ? '' : '1')
  const pills = [
    ['outcome', 'Outcome-changing (critical)', Target],
    ['impact', 'Grade S & A Impact', Globe],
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
      <Hero overview={overview.data} />
      {overview.error && <Status error={overview.error} />}
      <FeaturedFindings />
      <Feed overview={overview.data} />
    </>
  )
}
