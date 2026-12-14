import type { Impact, ImpactGrade, Paper } from '../api'
import { evidenceLinks } from './impactEvidence'

export function ImpactBadge({ grade }: { grade: ImpactGrade | null }) {
  if (!grade) return null
  return (
    <span className="impact-grade" data-grade={grade} title="Real-world impact of this paper">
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
  ['impact_clinical', 'Clinical', 'Clinical & Patient Care'],
  ['impact_industry', 'Industry/R&D', 'Industry, Trials & R&D'],
  ['impact_academic', 'Academic', 'Academic Direction'],
  ['impact_public', 'Public', 'Public & Policy'],
] as const

export function ImpactMeters({
  paper,
  full = false,
  average = false,
}: {
  paper: Pick<Impact, (typeof axes)[number][0]>
  full?: boolean
  average?: boolean
}) {
  return (
    <dl className={full ? 'impact-meters full' : 'impact-meters'}>
      {axes.map(([key, short, name]) => {
        const value = paper[key]
        return (
          <div key={key}>
            <dt>{full ? name : short}</dt>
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

export function ImpactCard({ paper }: { paper: Paper }) {
  const links = evidenceLinks(paper.impact_evidence)
  return (
    <section className="brief">
      <div className="heading flex-wrap">
        <h2>Real-World Downstream Impact</h2>
        <ImpactScore paper={paper} />
      </div>
      {paper.impact_summary && <p>{paper.impact_summary}</p>}
      {paper.impact_grade || axes.some(([key]) => paper[key] != null) ? (
        <>
          <ImpactMeters paper={paper} full />
          <p className="sub">
            These scores describe the paper’s reach. They don’t establish that a discrepancy caused harm.
          </p>
        </>
      ) : (
        <p className="sub">This paper has no impact grade yet.</p>
      )}
      {links.length > 0 && (
        <div className="links">
          {links.map(([href, label]) => (
            <a key={href} href={href}>{label} ↗</a>
          ))}
        </div>
      )}
    </section>
  )
}
