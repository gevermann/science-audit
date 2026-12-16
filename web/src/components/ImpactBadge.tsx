import { ArrowUpRight } from 'lucide-react'
import type { Impact, ImpactGrade, Paper } from '../api'
import { extractStructuredRefs, type RichRef } from './impactEvidence'

export function ImpactBadge({ grade }: { grade: ImpactGrade | null }) {
  if (!grade) return null
  return (
    <span className="impact-grade" data-grade={grade} title="How influential and widely used this paper is">
      Grade {grade}
    </span>
  )
}

export function ImpactScore({ paper }: { paper: Impact }) {
  return (
    <div className="flex items-center gap-2">
      <ImpactBadge grade={paper.impact_grade} />
      {paper.impact_score != null && (
        <span className="font-mono text-sm">{Number(paper.impact_score.toFixed(1))}/100</span>
      )}
    </div>
  )
}

const axes = [
  ['impact_clinical', 'Clinical', 'Clinical care & guidelines'],
  ['impact_industry', 'Industry/R&D', 'Trials & industry R&D'],
  ['impact_academic', 'Academic', 'Academic citations & venue'],
  ['impact_public', 'Public', 'Public & Wikipedia visibility'],
] as const

export type AxisNotes = Partial<Record<(typeof axes)[number][0], string>>

export function ImpactMeters({
  paper,
  full = false,
  average = false,
  notes,
}: {
  paper: Pick<Impact, (typeof axes)[number][0]>
  full?: boolean
  average?: boolean
  notes?: AxisNotes
}) {
  return (
    <dl className={full ? 'impact-meters full' : 'impact-meters'}>
      {axes.map(([key, short, name]) => {
        const value = paper[key]
        const note = notes?.[key]
        return (
          <div key={key}>
            <dt>
              <span>{full ? name : short}</span>
              {full && note && <span className="axis-note">{note}</span>}
            </dt>
            <dd>
              <span className="track" aria-hidden="true">
                {value != null && <i style={{ width: value * 10 + '%' }} />}
              </span>
              {value == null ? '—' : (average ? value.toFixed(1) : value) + '/10'}
            </dd>
          </div>
        )
      })}
    </dl>
  )
}

export function ImpactPreview({ paper }: { paper: Impact }) {
  if (!paper.impact_grade && !paper.impact_summary) return null
  return (
    <div className="impact-preview">
      <div className="flex items-center gap-2">
        <ImpactBadge grade={paper.impact_grade} />
        {paper.impact_summary && (
          <span className="truncate" title={paper.impact_summary}>
            {paper.impact_summary}
          </span>
        )}
      </div>
      {paper.impact_grade && <ImpactMeters paper={paper} />}
    </div>
  )
}

const GROUP_LABELS: Record<RichRef['group'], string> = {
  guidelines: 'Clinical guidelines & consensus',
  trials: 'Clinical trials',
  citing: 'Notable citing studies',
  wikipedia: 'Wikipedia coverage',
}

function ReferenceGroup({
  title,
  items,
}: {
  title: string
  items: RichRef[]
}) {
  if (!items.length) return null
  const preview = items.slice(0, 3)
  const rest = items.slice(3)

  const renderRow = (r: RichRef) => (
    <li key={r.href}>
      <a href={r.href} target="_blank" rel="noreferrer" className="ref-row">
        <span className="ref-title">
          {r.title} <ArrowUpRight size={13} className="inline opacity-60" />
        </span>
        {r.meta && <span className="ref-meta">{r.meta}</span>}
      </a>
    </li>
  )

  return (
    <div className="ref-group">
      <div className="ref-group-head">
        <span>{title}</span>
        <span className="ref-count">{items.length}</span>
      </div>
      <ul className="ref-list">{preview.map(renderRow)}</ul>
      {rest.length > 0 && (
        <details className="ref-more">
          <summary>Show {rest.length} more</summary>
          <ul className="ref-list">{rest.map(renderRow)}</ul>
        </details>
      )}
    </div>
  )
}

function buildDefaultNotes(paper: Paper, grouped: Record<RichRef['group'], RichRef[]>): AxisNotes {
  const cites = paper.citations ? paper.citations.toLocaleString('en-US') + ' citations' : null
  const venue = [paper.journal_canonical, paper.year].filter(Boolean).join(' ')
  const gCount = grouped.guidelines.length
  const tCount = grouped.trials.length
  const wCount = grouped.wikipedia.length

  return {
    impact_clinical:
      gCount > 0
        ? `${gCount} ${gCount === 1 ? 'guideline or consensus reference' : 'guideline & consensus references'}`
        : paper.impact_clinical
          ? 'Cited in clinical literature'
          : 'No clinical guideline citations verified',
    impact_industry:
      tCount > 0
        ? `${tCount} ${tCount === 1 ? 'registered clinical trial reference' : 'registered clinical trial references'}`
        : paper.impact_industry
          ? 'Linked to drug, device, or trial R&D'
          : 'No trial or FDA citations verified',
    impact_academic: [cites, venue].filter(Boolean).join(' · ') || undefined,
    impact_public:
      wCount > 0
        ? `${wCount} Wikipedia ${wCount === 1 ? 'article' : 'articles'}`
        : paper.impact_public
          ? 'Referenced in public or policy sources'
          : 'No Wikipedia or policy coverage verified',
  }
}

export function ImpactCard({
  paper,
  extraRefs,
  axisNotes,
  kicker = 'Paper importance & reach',
}: {
  paper: Paper
  extraRefs?: RichRef[]
  axisNotes?: AxisNotes
  kicker?: string
}) {
  const extracted = extractStructuredRefs(paper.impact_evidence, { pmcid: paper.pmcid })
  const mergedMap = new Map<string, RichRef>()
  // Prefer curated extraRefs first (rich human titles), then extracted refs
  for (const r of extraRefs || []) mergedMap.set(r.href, r)
  for (const r of extracted) {
    if (!mergedMap.has(r.href)) mergedMap.set(r.href, r)
  }
  const allRefs = Array.from(mergedMap.values())

  const grouped: Record<RichRef['group'], RichRef[]> = {
    guidelines: allRefs.filter((r) => r.group === 'guidelines'),
    trials: allRefs.filter((r) => r.group === 'trials'),
    citing: allRefs.filter((r) => r.group === 'citing'),
    wikipedia: allRefs.filter((r) => r.group === 'wikipedia'),
  }

  const defaults = buildDefaultNotes(paper, grouped)
  const resolvedNotes: AxisNotes = { ...defaults, ...(axisNotes || {}) }

  const pills: string[] = []
  if (paper.citations > 0) pills.push(`${paper.citations.toLocaleString('en-US')} citations`)
  if (grouped.guidelines.length > 0)
    pills.push(
      `${grouped.guidelines.length} ${grouped.guidelines.length === 1 ? 'guideline' : 'guidelines'}`,
    )
  if (grouped.trials.length > 0)
    pills.push(`${grouped.trials.length} ${grouped.trials.length === 1 ? 'clinical trial' : 'clinical trials'}`)
  if (grouped.wikipedia.length > 0)
    pills.push(`${grouped.wikipedia.length} Wikipedia`)

  return (
    <section className="fd-card influence-card">
      <div className="fd-card-head">
        <div>
          <div className="fd-kicker">{kicker}</div>
          <h2>How influential this paper is</h2>
        </div>
        <ImpactScore paper={paper} />
      </div>

      {pills.length > 0 && (
        <div className="reach-pills">
          {pills.map((p) => (
            <span key={p} className="tag">
              {p}
            </span>
          ))}
        </div>
      )}

      {paper.impact_summary && <p className="mt-3">{paper.impact_summary}</p>}

      {paper.impact_grade || axes.some(([key]) => paper[key] != null) ? (
        <ImpactMeters paper={paper} full notes={resolvedNotes} />
      ) : (
        <p className="sub">This paper has no reach grade yet.</p>
      )}

      {(grouped.guidelines.length > 0 ||
        grouped.trials.length > 0 ||
        grouped.citing.length > 0 ||
        grouped.wikipedia.length > 0) && (
        <div className="ref-groups">
          {(['guidelines', 'trials', 'citing', 'wikipedia'] as const).map((g) => (
            <ReferenceGroup key={g} title={GROUP_LABELS[g]} items={grouped[g]} />
          ))}
        </div>
      )}
    </section>
  )
}
