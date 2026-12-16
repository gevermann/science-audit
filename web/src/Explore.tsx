import { ImpactBadge, ImpactMeters, ImpactScore } from './components/ImpactBadge'
import { ForesightLink } from './components/ForesightLink'
import { ExploreSkeleton } from './components/Skeletons'
import { useState } from 'react'
import { ArrowUpRight } from 'lucide-react'
import { useRpc, type Analytics } from './api'
import { number, label, Status, Tier } from './common'

function Breakdown({
  heading,
  unit,
  rows,
}: {
  heading: string
  unit: string
  rows: [string, number][]
}) {
  const max = Math.max(1, ...rows.map((r) => r[1]))
  return (
    <section className="breakdown">
      <h2>{heading}</h2>
      <p className="sub">{unit}</p>
      {rows.map(([name, n]) => (
        <div className="measure" key={name}>
          <div className="flex gap-3 justify-between">
            <span>{name}</span>
            <b>{number(n)}</b>
          </div>
          <div className="track">
            <i style={{ width: (n / max) * 100 + '%' }} />
          </div>
        </div>
      ))}
    </section>
  )
}

function ImpactOverview({ data }: { data: Analytics }) {
  const grades = data.by_impact_grade
  const max = Math.max(1, ...grades.map((g) => g.papers))
  const leaders = data.top_real_world_impact_papers.filter((p) => p.impact_score != null)
  const rows = leaders.map((paper, index) => (
    <ForesightLink className="impact-leader" key={paper.pmcid} to={'/paper/' + paper.pmcid}>
      <span className="font-mono text-sm">{String(index + 1).padStart(2, '0')}</span>
      <div>
        <strong>{paper.title || paper.pmcid} <ArrowUpRight size={14} className="inline" /></strong>
        <p className="sub">
          {[paper.journal_canonical, paper.year, number(paper.citations) + ' citations']
            .filter(Boolean).join(' · ')}
          {' · '}{paper.critical_count} critical · {paper.high_count} high
        </p>
      </div>
      <ImpactScore paper={paper} />
    </ForesightLink>
  ))
  return (
    <section className="chart">
      <h2>Paper Influence × Verified Errors</h2>
      <p className="sub">
        Each paper counts once. Grades measure how widely cited and used the paper is, from S (highest) to D.
        The four scores are averages out of 10. A dash means there’s no score available.
      </p>
      <div className="impact-distribution">
        {grades.map((g) => (
          <div className="impact-row" key={g.grade}>
            <div className="flex items-center gap-3">
              <div className="w-20">
                {g.grade === 'Ungraded' ? <span className="sub">Ungraded</span> : <ImpactBadge grade={g.grade} />}
              </div>
              <div className="track" aria-hidden="true">
                <i style={{ width: (100 * g.papers) / max + '%' }} />
              </div>
              <span className="text-sm tabular-nums">{number(g.papers)} {g.papers === 1 ? 'paper' : 'papers'}</span>
            </div>
            <ImpactMeters
              average
              paper={{
                impact_clinical: g.avg_clinical,
                impact_industry: g.avg_industry,
                impact_academic: g.avg_academic,
                impact_public: g.avg_public,
              }}
            />
          </div>
        ))}
      </div>
      <h3>Most Influential Audited Papers</h3>
      <p className="sub">Papers with a confirmed critical or high finding, ranked by paper reach and influence.</p>
      {rows.length ? rows.slice(0, 4) : <p className="mt-4">No scored papers in this selection yet.</p>}
      {rows.length > 4 && (
        <details>
          <summary>Show {rows.length - 4} more papers</summary>
          {rows.slice(4)}
        </details>
      )}
    </section>
  )
}

function Charts({ data: d, all }: { data: Analytics; all: boolean }) {
  const max = Math.max(1, ...d.by_field.map((r) => r.high_count + r.critical_count + r.diagnostic_count))
  const link = (key: string, v: string) =>
    '/?' +
    new URLSearchParams({ [key]: v, ...(all ? { all: '1', legacy: '1' } : {}) }).toString() +
    '#findings'
  const n = d.novelty_summary
  const [top, second, ...rest] = d.by_citation_bucket
  const buckets = [{ bucket: '500+', papers: top.papers + second.papers }, ...rest]
  const rate = n.checked_papers
    ? Intl.NumberFormat('en', { style: 'percent', maximumFractionDigits: 1 }).format(
        n.novel_papers / n.checked_papers,
      )
    : null
  if (!d.by_field.length) return <div className="status">No confirmed findings in this selection.</div>
  return (
    <>
      <ImpactOverview data={d} />
      <section className="chart">
        <h2>By scientific field</h2>
        <div className="legend">
          <span>Critical</span>
          <span>High</span>
          {all && <span>Medium / low</span>}
          Findings by severity
        </div>
        <div className="chartrow axis">
          <span>Field</span>
          <span>Findings</span>
          <span>Papers</span>
          <span>Citations</span>
        </div>
        {d.by_field.map((f) => (
          <ForesightLink key={f.field} className="chartrow" to={link('field', f.field)}>
            <strong>
              {label(f.field)} <ArrowUpRight size={14} />
            </strong>
            <div className="stack">
              <div className="track">
                <i style={{ width: (100 * f.critical_count) / max + '%' }} />
                <i style={{ width: (100 * f.high_count) / max + '%' }} />
                {all && <i style={{ width: (100 * f.diagnostic_count) / max + '%' }} />}
              </div>
              <span>
                {number(f.critical_count)} / {number(f.high_count)}
                {all && ' / ' + number(f.diagnostic_count)}
              </span>
            </div>
            <span>{number(f.papers)}</span>
            <span>{number(f.total_citations)}</span>
          </ForesightLink>
        ))}
      </section>
      <section className="chart journals">
        <h2>By journal</h2>
        <p className="sub">
          Up to 20 journals with the most affected papers. Journal abbreviations are combined.
        </p>
        <div className="chartrow axis">
          <span>Journal</span>
          <span>Venue</span>
          <span>Papers</span>
          <span>Citations</span>
        </div>
        {d.by_journal.map((j) => (
          <ForesightLink className="chartrow" key={j.journal} to={link('journal', j.journal)}>
            <strong>
              {j.journal} <ArrowUpRight size={14} />
            </strong>
            <div>
              <Tier value={j.venue_tier} />
            </div>
            <span>{number(j.papers)}</span>
            <span>{number(j.total_citations)}</span>
          </ForesightLink>
        ))}
      </section>
      <div className="breakdowns">
        <Breakdown
          heading="Discrepancy type"
          unit="Confirmed findings"
          rows={d.by_issue_type.map((i) => [label(i.issue_type), i.findings])}
        />
        <Breakdown
          heading="Conclusion impact"
          unit="Confirmed findings"
          rows={d.by_conclusion_impact.map((i) => [label(i.conclusion_impact), i.findings])}
        />
        <Breakdown
          heading="Citation impact"
          unit="Papers by number of citations"
          rows={buckets.map((b) => [b.bucket.replace('-', '–'), b.papers])}
        />
        <div>
          <Breakdown
            heading="Novelty rate"
            unit={
              rate
                ? rate + ' of checked papers had no PubPeer listing and no retraction.'
                : 'No PubPeer checks recorded.'
            }
            rows={[
              ['Not on PubPeer', n.novel_papers],
              ['On PubPeer', n.on_pubpeer_papers],
              ['Retracted', n.retracted_papers],
              ['Unchecked', n.unchecked_papers],
            ]}
          />
          <p className="sub">Retractions may also appear among listed or unchecked papers.</p>
        </div>
      </div>
    </>
  )
}
export function Explore() {
  const [all, setAll] = useState(false)
  const { data, error, isFetching } = useRpc(
    'analytics.concentration',
    {
      severities: all ? ['critical', 'high', 'medium', 'low'] : undefined,
      exclude_legacy_cell_lines: !all,
    },
    { keepPreviousData: true },
  )
  return (
    <div className="inner">
      <span className="kicker">Concentration explorer</span>
      <h1>Where bad science concentrates</h1>
      <p className="lead">
        These counts describe the papers we checked. A larger number may reflect more papers audited in
        that field or journal. It doesn’t establish a higher error rate.
      </p>
      <div className="pills">
        <button aria-pressed={!all} onClick={() => setAll(false)}>
          Critical + high
        </button>
        <button aria-pressed={all} onClick={() => setAll(true)}>
          All findings
        </button>
      </div>
      {error ? (
        <Status error={error} />
      ) : data ? (
        <div className={isFetching ? 'feed-updating' : undefined}>
          <Charts data={data} all={all} />
        </div>
      ) : (
        <ExploreSkeleton />
      )}
    </div>
  )
}
