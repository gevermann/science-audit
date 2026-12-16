import { useEffect, useState } from 'react'
import { fetchPipeline, type PipelineStats, type Scanner } from './api'

const number = (value: number) => value.toLocaleString('en-US')
const percent = (value: number | null) => value == null ? '—' : value.toFixed(1) + '%'
const minutes = (value: number | null) => value == null ? '—' : value.toFixed(1) + ' min'

const columns = [
  ['total_hits', 'Total hits'], ['unique_papers', 'Papers'], ['unreviewed', 'Unreviewed'],
  ['promoted', 'Promoted'], ['dismissed', 'Dismissed'], ['promo_rate_pct', 'Promotion %'],
  ['fp_rate_pct', 'FP %'],
] as const
type Metric = typeof columns[number][0]

function Scanners({ rows }: { rows: Scanner[] }) {
  const [version, setVersion] = useState('All')
  const [sort, setSort] = useState<{ key: Metric | 'version'; descending: boolean }>({
    key: 'version', descending: true,
  })
  const versions = Array.from(new Set(rows.map(row => row.version)))
  const visible = rows.filter(row => version === 'All' || row.version === version)
    .sort((a, b) => {
      if (sort.key === 'version') {
        const difference = Number(a.version.slice(1)) - Number(b.version.slice(1))
        return (sort.descending ? -difference : difference) || b.total_hits - a.total_hits
      }
      const x = a[sort.key], y = b[sort.key]
      if (x == null || y == null) return Number(x == null) - Number(y == null)
      return sort.descending ? y - x : x - y
    })
  return <section>
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2>Scanner hits & precision</h2>
      <label>Version <select value={version} onChange={e => setVersion(e.target.value)}>
        {['All', ...versions].map(v => <option key={v}>{v}</option>)}
      </select></label>
    </div>
    <p>Promotion and false-positive rates use only promoted and dismissed hits. These are proxies for precision and false positives. A dash means no decisions yet.</p>
    <div className="overflow-auto max-h-[65vh]">
      <table>
        <thead className="sticky top-0 bg-(--paper)"><tr>
          <th aria-sort={sort.key !== 'version' ? 'none' : sort.descending ? 'descending' : 'ascending'}>
            <button onClick={() => setSort({ key: 'version', descending: sort.key !== 'version' || !sort.descending })}>
              Scanner version{sort.key === 'version' && (sort.descending ? ' ↓' : ' ↑')}
            </button>
          </th>
          {columns.map(([key, label]) => <th key={key}
            aria-sort={sort.key !== key ? 'none' : sort.descending ? 'descending' : 'ascending'}>
            <button onClick={() => setSort({ key, descending: key !== sort.key || !sort.descending })}>
              {label}{sort.key === key && (sort.descending ? ' ↓' : ' ↑')}
            </button>
          </th>)}
        </tr></thead>
        <tbody>{visible.map(row => <tr key={row.scanner_name}>
          <td className="font-mono text-xs">{row.scanner_name}</td>
          {columns.map(([key]) => {
            const value = row[key]
            const rate = key === 'promo_rate_pct' || key === 'fp_rate_pct'
            return <td key={key}>{value == null ? '—' : rate ? <>
              {percent(value)}
              <progress aria-label={key === 'fp_rate_pct' ? 'False positives' : 'Promotions'}
                className={key === 'fp_rate_pct' ? 'fp' : ''} max="100" value={value} />
            </> : number(value)}</td>
          })}
        </tr>)}</tbody>
      </table>
    </div>
  </section>
}

function Dashboard({ data }: { data: PipelineStats }) {
  const { totals: q, verdicts: v, timings: t } = data
  const confirmed = v.breakdown.filter(row => row.effective_verdict === 'confirmed')
  const progress = q.grade_s_total ? 100 * q.grade_s_v9_done / q.grade_s_total : null
  return <>
    <dl className="grid gap-px bg-(--line) sm:grid-cols-2 lg:grid-cols-3 border border-(--line)">
      <div><dt>Total scanned</dt><dd>{number(q.scanned_total)}</dd>
        of {number(q.total_candidates)} candidates</div>
      <div><dt>Pending queue</dt><dd>{number(q.pending_total)}</dd>
        {number(q.claimed_total)} claimed · {number(q.failed_total)} failed</div>
      <div><dt>batch_v9 · Grade S rescan</dt><dd>{percent(progress)}</dd>
        {number(q.grade_s_v9_done)} / {number(q.grade_s_total)} · ≈{number(t.v9_papers_per_hour_est)} papers/hr
        {progress != null && <progress aria-label="Grade S rescan" value={progress} max="100" />}</div>
      <div><dt>Confirmed findings</dt><dd>{number(confirmed.reduce((n, row) => n + row.n, 0))}</dd>
        {number(confirmed.find(row => row.effective_severity === 'critical')?.n ?? 0)} critical · {number(v.under_review)} under review</div>
      <div><dt>Stage 2 confirmation</dt><dd>{percent(v.s2_confirm_pct)}</dd>
        {number(v.s2_confirmed)} of {number(v.s2_reviewed)} cross-model checks</div>
      <div><dt>Stage 1 → 2 · median</dt><dd>{minutes(t.s1_to_s2_median_min)}</dd>
        {number(t.s1_to_s2_n)} reviews over seven days</div>
    </dl>
    <section>
      <h2>Corpus & queue sources</h2>
      <div className="overflow-x-auto">
        <table>
          <thead><tr>{['Source', 'Grade', 'Pending', 'Claimed', 'Flagged', 'Scanned clean', 'Failed', 'Total']
            .map(label => <th key={label}>{label}</th>)}</tr></thead>
          <tbody>{data.queue_by_source.map(row => <tr key={row.corpus_source + ':' + row.predicted_grade}>
            <td>{row.corpus_source}</td><td>{row.predicted_grade}</td>
            {(['pending','claimed','flagged','scanned_clean','failed','total'] as const)
              .map(key => <td key={key}>{number(row[key])}</td>)}
          </tr>)}</tbody>
        </table>
      </div>
      <h3 className="mt-6">Audited papers</h3>
      <ul className="flex flex-wrap gap-x-8 gap-y-2 mt-2">
        {data.audited_sources.map(row => <li key={row.source}>{row.source} <strong>{number(row.papers)}</strong></li>)}
      </ul>
    </section>
    <Scanners rows={data.scanners} />
    <section>
      <h2>Timing & throughput</h2>
      <p>Over 24 hours, scanners processed {number(q.scanned_last_24h)} papers and recorded {number(t.hits_last_24h)} hits.
        Auditors added {number(t.findings_last_24h)} findings and {number(t.reviews_last_24h)} reviews.</p>
      <p>{number(q.scanned_last_1h)} papers scanned in the past hour. The v9 hourly estimate uses {number(q.v9_last_10m)} v9-complete rows updated in the last ten minutes × 6. Later edits can inflate this estimate.</p>
      <div className="grid gap-8 md:grid-cols-2 mt-6">
        <div>
          <h3>Stage 1 → 2 · last seven days</h3>
          <p>Elapsed time from finding creation to review, including time in the queue.</p>
          <table><tbody>
            <tr><td>Mean</td><td>{minutes(t.s1_to_s2_avg_min)}</td></tr>
            <tr><td>Median</td><td>{minutes(t.s1_to_s2_median_min)}</td></tr>
            <tr><td>90th percentile</td><td>{minutes(t.s1_to_s2_p90_min)}</td></tr>
          </tbody></table>
        </div>
        <div>
          <h3>Benchmark references</h3>
          <p>Fixed per-step measurements from prior runs.</p>
          <table className="reference"><tbody>{t.benchmarks.map(([step,time]) =>
            <tr key={step}><td>{step}</td><td>{time}</td></tr>)}</tbody></table>
        </div>
      </div>
    </section>
  </>
}

export function Pipeline() {
  const [data, setData] = useState<PipelineStats>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function refresh() {
    setBusy(true)
    setError('')
    try {
      setData(await fetchPipeline())
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Unable to load telemetry.')
    } finally {
      setBusy(false)
    }
  }
  useEffect(() => {
    void refresh()
    const timer = window.setInterval(() => {
      if (!document.hidden) void refresh()
    }, 60_000)
    return () => window.clearInterval(timer)
  }, [])
  return <div className="pipeline tabular-nums py-8">
    <h1>Pipeline telemetry</h1>
    <div className="flex flex-wrap items-center gap-4 mb-6">
      <button className="refresh" disabled={busy} onClick={refresh}>{busy ? 'Refreshing…' : 'Refresh'}</button>
      {data && <span>Updated <time dateTime={data.generated_at}>{new Date(data.generated_at).toUTCString()}</time> · Refreshes every minute</span>}
    </div>
    {error && <p role="alert">{error}</p>}
    {data && <Dashboard data={data} />}
  </div>
}
