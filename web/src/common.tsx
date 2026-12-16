import { ArrowUpRight, ZoomIn, X, Minus, Plus, Expand } from 'lucide-react'
import { useRef, useState } from 'react'
import { ForesightLink } from './components/ForesightLink'
import { Tag } from './components/Tag'
import { ListScene } from './components/featured/ListScene'
import { ImpactPreview } from './components/ImpactBadge'
import type { Item, Proof } from './api'

export const number = (n: number) => n.toLocaleString('en-US')
export const title = (f: Item) => f.lay_title || f.title
export const summary = (f: Item) => f.lay_summary || f.summary
const labels: Record<string, string> = {
  unexplained_image_duplication: 'Unexplained image duplication',
  cross_paper_image_reuse: 'Cross-paper image reuse',
  vector_or_data_duplication: 'Vector or data duplication',
  synthetic_or_prng_data: 'Synthetic or PRNG data',
  impossible_statistics: 'Impossible statistics',
  miscalculation_or_reporting: 'Miscalculation or reporting error',
  wrong_target_reagent: 'Wrong-target reagent',
  retracted_source_dependency: 'Retracted source',
  legacy_cell_line: 'Legacy cell line',
  changes_or_invalidates_outcome: 'Changes outcome',
  undermines_key_figure: 'Undermines a key figure',
  methodological_concern: 'Methodological concern',
  minor_reporting_error: 'Minor reporting error',
  unknown: 'Impact unknown',
  preprint_or_other: 'Preprint or other',
}
export function label(value: string) {
  return labels[value] || value.replaceAll('_', ' ').replace(/^./, (s) => s.toUpperCase())
}

export function Status({ error }: { error?: string }) {
  return (
    <div className="status" role="status">
      {error || 'Loading…'}{' '}
      {error && (
        <button className="underline" onClick={() => location.reload()}>
          Reload
        </button>
      )}
    </div>
  )
}

export function ProofImage({ proof, full = false }: { proof: Proof; full?: boolean }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [zoom, setZoom] = useState(1)
  const [failed, setFailed] = useState(false)
  const caption = proof.caption || 'Visual comparison from the audit'
  if (failed) return <p className="status">Image unavailable</p>
  return (
    <>
      <button
        className={'proof ' + (full ? 'large' : '')}
        onClick={() => dialog.current?.showModal()}
        aria-label={'Enlarge image. ' + caption}
      >
        <img loading="lazy" src={proof.url} alt={caption} onError={() => setFailed(true)} />
        <span>
          <ZoomIn size={16} />
        </span>
      </button>
      <dialog ref={dialog} aria-label="Inspect visual evidence" onClose={() => setZoom(1)}>
        <div className="lightbar">
          <button aria-label="Zoom out" disabled={zoom === 1} onClick={() => setZoom(zoom - 0.5)}>
            <Minus />
          </button>
          <span>{zoom * 100}%</span>
          <button aria-label="Zoom in" disabled={zoom >= 5} onClick={() => setZoom(zoom + 0.5)}>
            <Plus />
          </button>
          <button aria-label="Fit image" onClick={() => setZoom(1)}>
            <Expand />
          </button>
          <button className="ml-auto" aria-label="Close" onClick={() => dialog.current?.close()}>
            <X />
          </button>
        </div>
        <div className="viewport">
          <img
            style={{ width: zoom * 100 + '%', height: zoom * 100 + '%' }}
            src={proof.url}
            alt={caption}
            loading="lazy"
          />
        </div>
        <p>{caption}</p>
      </dialog>
    </>
  )
}

export function Tier({ value }: { value: string }) {
  return <Tag className={value}>{label(value)}</Tag>
}

export function Badges({ item: f, children }: { item: Item; children?: React.ReactNode }) {
  const count = f.pubpeer_comment_count
  const isHeadline = f.effective_severity === 'critical' || f.effective_severity === 'high'
  return (
    <div className="badges">
      {f.effective_verdict !== 'confirmed' && (
        <Tag className="dark">{label(f.effective_verdict)}</Tag>
      )}
      {isHeadline ? (
        <Tag className={f.effective_severity}>{label(f.issue_type)}</Tag>
      ) : (
        <>
          <Tag className={f.effective_severity}>{label(f.effective_severity)}</Tag>
          <Tag>{label(f.issue_type)}</Tag>
        </>
      )}
      <Tag>{label(f.conclusion_impact)}</Tag>
      {f.is_retracted ? (
        <Tag className="critical">Retracted</Tag>
      ) : f.is_on_pubpeer ? (
        <Tag>
          On PubPeer{count != null && ' (' + number(count) + (count === 1 ? ' comment)' : ' comments)')}
        </Tag>
      ) : null}
      {f.has_expression_of_concern && <Tag>Expression of concern</Tag>}
      {f.has_correction && <Tag>{f.correction_status === 'separate_issue' ? 'Separate correction' : 'Correction published'}</Tag>}
      {children}
    </div>
  )
}

export function Card({ item: f }: { item: Item }) {
  return (
    <article className="record">
      <div className="record-copy">
        <Badges item={f} />
        <h3>
          <ForesightLink to={'/finding/' + f.id}>
            {title(f)} <ArrowUpRight size={20} />
          </ForesightLink>
        </h3>
        <p>{summary(f)}</p>
        <ImpactPreview paper={f} />
        <div className="meta">
          <ForesightLink to={'/paper/' + f.paper_id}>{f.journal_canonical || f.paper_id}</ForesightLink>
          <Tier value={f.venue_tier} />
          {f.year && <span>{f.year}</span>}
          <span>{number(f.citations)} citations</span>
        </div>
      </div>
      <ListScene item={f} fallback={f.visual_proofs[0] && <ProofImage proof={f.visual_proofs[0]} />} />
    </article>
  )
}

export function Related({
  headline,
  diagnostics,
  other,
}: {
  headline: Item[]
  diagnostics: Item[]
  other: Item[]
}) {
  return (
    <>
      {headline.map((f) => (
        <Card item={f} key={f.id} />
      ))}
      {diagnostics.length > 0 && (
        <details>
          <summary>Author diagnostics ({diagnostics.length})</summary>
          {diagnostics.map((f) => (
            <Card item={f} key={f.id} />
          ))}
        </details>
      )}
      {other.length > 0 && (
        <details>
          <summary>Inconsequential findings ({other.length})</summary>
          {other.map((f) => (
            <Card item={f} key={f.id} />
          ))}
        </details>
      )}
      {!headline.length && !diagnostics.length && !other.length && (
        <p className="status">No other findings on this paper.</p>
      )}
    </>
  )
}
