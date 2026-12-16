import { ImpactCard, type AxisNotes } from './components/ImpactBadge'
import { AnnotatedText } from './components/AnnotatedText'
import { StructuredVisual, type StructuredVisualData } from './components/StructuredVisual'
import { ImageComparator, type ImageCompareData } from './components/ImageComparator'
import { ForesightLink } from './components/ForesightLink'
import { FindingDetailSkeleton, PaperDetailSkeleton } from './components/Skeletons'
import type { RichRef } from './components/impactEvidence'
import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import { ArrowLeft, ArrowUpRight, Copy } from 'lucide-react'
import { useRpc, type Paper } from './api'
import { title, summary, label, number, Status, ProofImage, Related, Tier } from './common'

interface ExperimentStep {
  step: string
  title: string
  detail: string
}

interface EvidenceMapItem {
  name: string
  detail?: string
  status: 'unaffected' | 'independent' | 'affected' | 'compromised'
  label: string
}

interface ReaderBrief {
  study_type?: string
  paper_overview?: string
  experiment_context?: string
  experiment_steps?: ExperimentStep[]
  what_we_found_title?: string
  what_we_found?: string
  image_compare?: ImageCompareData
  visual?: StructuredVisualData
  hide_static_proof?: boolean
  scope_verdict?: string
  scope_badge?: string
  scope_tone?: 'crimson' | 'amber' | 'teal' | 'neutral'
  scope_explanation?: string
  evidence_map?: EvidenceMapItem[]
  innocent_explanation?: string
  why_it_still_matters?: string
  changes_main_conclusion?: string
  rest_of_paper?: string
  what_would_resolve?: string
  correction_status?: 'separate_issue' | 'addresses_this_finding' | 'partial'
  correction_summary?: string
  correction_url?: string
  glossary?: Record<string, string>
  influence_notes?: AxisNotes
  key_references?: RichRef[]
}

function getReaderBrief(evidence: unknown): ReaderBrief | null {
  if (!evidence || typeof evidence !== 'object' || Array.isArray(evidence)) return null
  const rb = (evidence as Record<string, unknown>).reader_brief
  if (!rb || typeof rb !== 'object' || Array.isArray(rb)) return null
  return rb as ReaderBrief
}

function parseCorrectionNotice(paper: Paper, brief: ReaderBrief | null) {
  if (!paper.has_correction && !brief?.correction_status) return null
  const nd =
    paper.notice_details && typeof paper.notice_details === 'object'
      ? (paper.notice_details as Record<string, unknown>)
      : {}
  const url =
    brief?.correction_url ||
    (typeof nd.url === 'string' && /^https?:\/\//.test(nd.url) ? nd.url : undefined)
  const rawDetail =
    brief?.correction_summary ||
    (typeof nd.pubmed === 'string' ? nd.pubmed : typeof nd.summary === 'string' ? nd.summary : '')

  // Detect separate-issue notices automatically if not explicitly tagged
  let status = brief?.correction_status
  if (!status && rawDetail) {
    if (/\bonly\b|unrelated|separate|other panel|authorship|affiliation|funding/i.test(rawDetail)) {
      status = 'separate_issue'
    }
  }

  return { status, detail: rawDetail, url }
}

function NoticeBanners({
  paper,
  brief,
  placement = 'all',
}: {
  paper: Paper
  brief: ReaderBrief | null
  placement?: 'all' | 'top' | 'source'
}) {
  const corr = parseCorrectionNotice(paper, brief)
  const corrAddressesFinding = corr?.status === 'addresses_this_finding'
  const showRetracted = paper.is_retracted && placement !== 'source'
  const showEoc = paper.has_expression_of_concern && placement !== 'source'
  const showCorr =
    Boolean(corr) &&
    (placement === 'all' ||
      (placement === 'top' && corrAddressesFinding) ||
      (placement === 'source' && !corrAddressesFinding))

  if (!showRetracted && !showEoc && !showCorr) return null

  return (
    <div className={placement === 'source' ? 'notices-stack notices-inline' : 'notices-stack'}>
      {showRetracted && (
        <div className="notice notice-retracted">
          <strong>Retracted paper.</strong> The journal has retracted this article.
        </div>
      )}
      {showEoc && (
        <div className="notice notice-separate">
          <strong>Expression of concern.</strong> The journal has issued an editorial expression of concern for this paper.
        </div>
      )}
      {showCorr && corr && (
        <div
          className={
            corrAddressesFinding ? 'notice notice-resolved' : 'notice notice-separate'
          }
        >
          <strong>
            {corrAddressesFinding
              ? 'Correction published — addresses this finding.'
              : corr.status === 'separate_issue'
                ? 'Correction published for a separate issue — does not address this finding.'
                : 'A correction has been published for this paper.'}
          </strong>{' '}
          {corr.detail && <span>{corr.detail}</span>}{' '}
          {corr.url && (
            <a href={corr.url} target="_blank" rel="noreferrer" className="notice-link">
              Read correction notice ↗
            </a>
          )}
        </div>
      )}
    </div>
  )
}

function PaperContext({
  paper: p,
  brief = null,
  dossier = false,
  kicker,
}: {
  paper: Paper
  brief?: ReaderBrief | null
  dossier?: boolean
  kicker?: string
}) {
  const authors = p.authors
    .map((a) => (typeof a === 'string' ? a : a.name || [a.given, a.family].filter(Boolean).join(' ')))
    .filter(Boolean)
  const Heading = dossier ? 'h1' : 'h2'
  return (
    <section className={dossier ? 'paper' : 'fd-card fd-source-card'}>
      <div className={dossier ? 'kicker' : 'fd-kicker'}>
        {kicker || (dossier ? 'Paper dossier' : 'Source paper')}
      </div>
      <Heading>
        {dossier ? (
          p.title
        ) : (
          <ForesightLink to={'/paper/' + p.pmcid}>
            {p.title} <ArrowUpRight size={19} className="inline opacity-60" />
          </ForesightLink>
        )}
      </Heading>
      {authors.length > 0 && <p className="fd-authors">{authors.join(', ')}</p>}
      <div className="meta">
        <b>{p.journal_canonical}</b>
        <Tier value={p.venue_tier} />
        {p.year && <span>{p.year}</span>}
        <span>{number(p.citations)} citations</span>
        <span className="font-mono">{p.pmcid}</span>
      </div>
      <NoticeBanners paper={p} brief={brief} placement={dossier ? 'all' : 'source'} />
      <div className="links">
        <a href={'https://pmc.ncbi.nlm.nih.gov/articles/' + encodeURIComponent(p.pmcid) + '/'}>
          PubMed Central ↗
        </a>
        {p.doi && (
          <a href={'https://doi.org/' + p.doi.replace(/^https?:\/\/(dx\.)?doi\.org\//, '')}>DOI ↗</a>
        )}
        {p.pubpeer_url && /^https?:\/\//.test(p.pubpeer_url) && <a href={p.pubpeer_url}>PubPeer ↗</a>}
        {!dossier && <ForesightLink to={'/paper/' + p.pmcid}>Full dossier →</ForesightLink>}
      </div>
    </section>
  )
}

function Script({ script, hash }: { script: string; hash: string | null }) {
  const [message, setMessage] = useState('Copy script')
  async function copy() {
    try {
      await navigator.clipboard.writeText(script)
      setMessage('Copied')
    } catch {
      setMessage('Select the code to copy manually')
    }
  }
  return (
    <>
      <div className="heading">
        <h3>Verification script</h3>
        <button className="text-link" onClick={copy}>
          <Copy size={15} />
          {message}
        </button>
      </div>
      {hash && <p className="hash">SHA-256 · {hash}</p>}
      <pre>{script}</pre>
    </>
  )
}

function Back() {
  return (
    <ForesightLink className="text-link mb-8" to="/#findings">
      <ArrowLeft size={16} /> All findings
    </ForesightLink>
  )
}

export function FindingDetail() {
  const { id } = useParams()
  const { data, error } = useRpc('findings.get', { id: Number(id) })
  useEffect(() => {
    if (data?.finding) {
      document.title = `${title(data.finding)} — Science Audit`
    }
  }, [data])
  if (error) return <Status error={error} />
  if (!data) return <FindingDetailSkeleton />
  const { finding: f, paper, reviews, sibling_findings: siblings } = data
  const brief = getReaderBrief(f.evidence_json)
  const glossary = brief?.glossary
  // Track annotated terms per reading flow so each term gets a tooltip on its first appearance
  const seenTerms = new Set<string>()
  const showStaticProofs =
    f.visual_proofs.length > 0 && !brief?.hide_static_proof && !brief?.image_compare
  const severityTone =
    f.effective_severity === 'critical'
      ? 'crimson'
      : f.effective_severity === 'high'
        ? 'amber'
        : 'neutral'
  const pubpeerCount = f.pubpeer_comment_count
  const hasStudySection = Boolean(brief?.paper_overview)
  const foundText = brief?.what_we_found || f.lay_what_happened || summary(f)

  return (
    <div className="inner reading fd-stack">
      <Back />

      {/* 0. UNIFIED HEADER CARD: Paper first, issue callout paired cleanly underneath */}
      <section className="fd-card fd-hero-card">
        <div className="fd-meta-row">
          <strong>{paper.journal_canonical}</strong>
          {paper.year && <span>{paper.year}</span>}
          <span>{number(paper.citations)} citations</span>
          {brief?.study_type && <span>{brief.study_type}</span>}
          <span className="font-mono">{paper.pmcid}</span>
        </div>
        <h1 className="fd-paper-title">
          <ForesightLink to={'/paper/' + paper.pmcid}>
            {paper.title} <ArrowUpRight size={18} className="inline opacity-55" />
          </ForesightLink>
        </h1>

        <div className={'fd-issue-strip fd-issue-' + severityTone}>
          <div className="fd-issue-pills">
            {f.effective_verdict !== 'confirmed' && (
              <span className="fd-pill fd-pill-dark">{label(f.effective_verdict)}</span>
            )}
            <span className={'fd-pill fd-pill-' + severityTone}>
              {label(f.effective_severity)} · {label(f.issue_type)}
            </span>
            {f.is_retracted ? (
              <span className="fd-pill fd-pill-crimson">Retracted</span>
            ) : f.is_novel_discovery ? (
              <span className="fd-pill fd-pill-subtle">Not on PubPeer</span>
            ) : f.is_on_pubpeer ? (
              <span className="fd-pill fd-pill-subtle">
                On PubPeer
                {pubpeerCount != null &&
                  ` (${number(pubpeerCount)} ${pubpeerCount === 1 ? 'comment' : 'comments'})`}
              </span>
            ) : null}
            {paper.impact_grade && (
              <span className="fd-pill fd-pill-subtle">Paper influence: Grade {paper.impact_grade}</span>
            )}
          </div>
          <div className="fd-issue-headline">{title(f)}</div>
        </div>

        {f.effective_verdict !== 'confirmed' && (
          <div className="notice notice-separate mt-4 mb-0">
            <strong>Outside the verified feed.</strong> Review status — {label(f.effective_verdict)}.
          </div>
        )}

        {/* Top notices: only Retracted, Expression of Concern, or corrections addressing THIS finding */}
        <NoticeBanners paper={paper} brief={brief} placement="top" />
      </section>

      {/* 1. THE STUDY: What the paper tried to show + 3-step visual experiment map */}
      {hasStudySection && brief && (
        <section className="fd-card">
          <div className="fd-kicker">1 · The study</div>
          <h2>What the paper tried to show</h2>
          <p>
            <AnnotatedText text={brief.paper_overview!} glossary={glossary} seen={seenTerms} />
          </p>
          {!brief.experiment_steps?.length && brief.experiment_context && (
            <p className="mt-3">
              <AnnotatedText text={brief.experiment_context} glossary={glossary} seen={seenTerms} />
            </p>
          )}
          {brief.experiment_steps && brief.experiment_steps.length > 0 && (
            <div className="fd-steps">
              {brief.experiment_steps.map((s, i) => (
                <div key={i} className="fd-step-box">
                  <div className="fd-step-num">{s.step}</div>
                  <div className="fd-step-title">{s.title}</div>
                  <div className="fd-step-desc">
                    <AnnotatedText text={s.detail} glossary={glossary} seen={seenTerms} />
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      {/* 2. WHAT WE FOUND + VISUAL EVIDENCE INSIDE THE EXACT SAME UNIFIED CARD */}
      <section className="fd-card">
        <div className="fd-kicker">{hasStudySection ? '2 · What we found' : '1 · What we found'}</div>
        <h2>{brief?.what_we_found_title || 'What we found'}</h2>
        <p>
          <AnnotatedText text={foundText} glossary={glossary} seen={seenTerms} />
        </p>

        {brief?.image_compare && <ImageComparator data={brief.image_compare} />}

        {brief?.visual && <StructuredVisual data={brief.visual} embedded />}

        {showStaticProofs && (
          <div className="fd-static-proofs">
            {f.visual_proofs.map((proof, i) => (
              <figure key={i} className="ic-box">
                <div className="fd-static-img-wrap">
                  <ProofImage proof={proof} full />
                </div>
                {proof.caption && <figcaption className="ic-caption">{proof.caption}</figcaption>}
              </figure>
            ))}
          </div>
        )}
      </section>

      {/* 3. SCOPE & LIMITS: How much does this actually matter? */}
      <section className="fd-card">
        <div className="fd-kicker">{hasStudySection ? '3 · Scope & limits' : '2 · Scope & limits'}</div>
        <h2>How much does this actually matter?</h2>

        {brief?.scope_explanation ? (
          <div className="fd-scope-prose">
            {brief.scope_explanation.split(/\n\n+/).map((para, i) => (
              <p key={i}>
                <AnnotatedText text={para} glossary={glossary} seen={seenTerms} />
              </p>
            ))}
          </div>
        ) : brief?.innocent_explanation || brief?.why_it_still_matters || brief?.changes_main_conclusion ? (
          <div className="fd-scope-prose">
            {brief.scope_verdict && (
              <p>
                <strong>{brief.scope_verdict}</strong>
              </p>
            )}
            {brief.innocent_explanation && (
              <p>
                <AnnotatedText text={brief.innocent_explanation} glossary={glossary} seen={seenTerms} />
              </p>
            )}
            {brief.why_it_still_matters && (
              <p>
                <AnnotatedText text={brief.why_it_still_matters} glossary={glossary} seen={seenTerms} />
              </p>
            )}
            {!brief.innocent_explanation && brief.changes_main_conclusion && (
              <p>
                <AnnotatedText text={brief.changes_main_conclusion} glossary={glossary} seen={seenTerms} />
              </p>
            )}
            {!brief.why_it_still_matters && brief.rest_of_paper && (
              <p>
                <AnnotatedText text={brief.rest_of_paper} glossary={glossary} seen={seenTerms} />
              </p>
            )}
          </div>
        ) : (
          <div className="fd-scope-prose">
            <p>
              <strong>{label(f.conclusion_impact)}.</strong>{' '}
              <AnnotatedText
                text={
                  f.lay_why_it_matters ||
                  (f.conclusion_impact === 'unknown'
                    ? 'The effect on the overall conclusion has yet to be established.'
                    : '')
                }
                glossary={glossary}
                seen={seenTerms}
              />
            </p>
          </div>
        )}

        {brief?.evidence_map && brief.evidence_map.length > 0 && (
          <div className="fd-evidence-list">
            {brief.evidence_map.map((ev, i) => {
              const isProblem = ev.status === 'affected' || ev.status === 'compromised'
              return (
                <div
                  key={i}
                  className={
                    'fd-ev-row ' +
                    (ev.status === 'compromised'
                      ? 'fd-ev-crimson'
                      : ev.status === 'affected'
                        ? 'fd-ev-amber'
                        : '')
                  }
                >
                  <div>
                    <div className="fd-ev-name">{ev.name}</div>
                    {ev.detail && <div className="fd-ev-sub">{ev.detail}</div>}
                  </div>
                  <span
                    className={
                      'fd-ev-badge ' +
                      (ev.status === 'compromised'
                        ? 'fd-ev-badge-crimson'
                        : isProblem
                          ? 'fd-ev-badge-amber'
                          : 'fd-ev-badge-ok')
                    }
                  >
                    {ev.label}
                  </span>
                </div>
              )
            })}
          </div>
        )}

        {brief?.what_would_resolve && (
          <div className="fd-settle-box">
            <strong>What would settle this:</strong>{' '}
            <AnnotatedText text={brief.what_would_resolve} glossary={glossary} seen={seenTerms} />
          </div>
        )}
      </section>

      {/* 4. PAPER REACH: How influential this paper is */}
      <ImpactCard
        paper={paper}
        extraRefs={brief?.key_references}
        axisNotes={brief?.influence_notes}
        kicker={hasStudySection ? '4 · Paper reach' : '3 · Paper reach'}
      />

      {/* 5. SOURCE PAPER (separate-issue correction notices live neatly inside here) */}
      <PaperContext
        paper={paper}
        brief={brief}
        kicker={hasStudySection ? '5 · Source paper' : '4 · Source paper'}
      />

      {/* Technical & reproducibility appendix */}
      <details className="technical fd-technical">
        <summary>Technical &amp; reproducibility appendix</summary>
        <h3>{f.title}</h3>
        <p className="whitespace-pre-wrap">{f.summary}</p>
        <h3>Adversarial review</h3>
        {reviews.length === 0 && <p>No review recorded.</p>}
        {reviews.map((r) => (
          <section key={r.id}>
            <b>
              {r.reviewer_model} · {label(r.verdict)} · {label(r.final_severity)}
            </b>
            <p className="whitespace-pre-wrap">{r.rationale}</p>
            <details>
              <summary>Counter-checks</summary>
              <pre>{JSON.stringify(r.counter_checks_json, null, 2)}</pre>
            </details>
          </section>
        ))}
        {f.verification_script && <Script script={f.verification_script} hash={f.verification_sha256} />}
        {f.verification_output && (
          <>
            <h3>Verification output</h3>
            <pre>{f.verification_output}</pre>
          </>
        )}
        <h3>Raw evidence</h3>
        <pre>{JSON.stringify(f.evidence_json, null, 2)}</pre>
      </details>

      {/* 8. Other findings on this paper — ONLY shown when sibling findings exist */}
      {siblings.length > 0 && (
        <>
          <h2 className="mt-12">Other findings on this paper</h2>
          <Related
            headline={siblings.filter((s) => ['critical', 'high'].includes(s.effective_severity))}
            diagnostics={siblings.filter((s) => ['medium', 'low'].includes(s.effective_severity))}
            other={siblings.filter((s) => s.effective_severity === 'inconsequential')}
          />
        </>
      )}
    </div>
  )
}

export function PaperDetail() {
  const { pmcid } = useParams()
  const { data, error } = useRpc('papers.get', { pmcid: pmcid || '' })
  useEffect(() => {
    if (data?.paper) {
      document.title = `${data.paper.title} — Science Audit`
    }
  }, [data])
  if (error) return <Status error={error} />
  if (!data) return <PaperDetailSkeleton />
  return (
    <div className="inner reading">
      <Back />
      <PaperContext paper={data.paper} dossier />
      <ImpactCard paper={data.paper} />
      <h2>Critical &amp; high findings</h2>
      <Related
        headline={data.headline_findings}
        diagnostics={data.author_diagnostics}
        other={data.inconsequential_findings}
      />
    </div>
  )
}

export function Methodology() {
  return (
    <article className="inner reading method">
      <span className="kicker">Methodology</span>
      <h1>How we check a paper</h1>
      <p className="lead">
        Every audit starts with a question someone else can test. Do these two images show different
        samples? Can the reported average come from the numbers in the table?
      </p>
      <h2>From a signal to a finding</h2>
      <p>
        Deterministic scanners compare image regions and plotted vectors, check reagent sequences against
        their stated targets and recalculate statistics. Repeating a check on the same inputs should give
        the same result. A match alone can have an ordinary explanation, such as a shared control.
      </p>
      <p>
        A separate review agent challenges the proposed finding and checks for alternative explanations.
        The public feed contains only confirmed findings. Paper dossiers also show other review outcomes,
        labeled separately. Open a finding’s technical appendix to inspect the rationale, available code,
        output and evidence. The SHA-256 digest identifies the script version.
      </p>
      <h2>How to read severity</h2>
      <dl>
        <dt className="critical">Critical</dt>
        <dd>
          The discrepancy directly invalidates a headline claim or central experimental proof, such
          as an unexplained duplication in a core figure or a reversed primary outcome.
        </dd>
        <dt className="high">High</dt>
        <dd>
          A serious discrepancy materially compromises a major figure, primary benchmark winner, or
          core clinical result.
        </dd>
        <dt>Medium and low</dt>
        <dd>
          Real, verifiable discrepancies in secondary, supplementary, or alternative-analysis tables
          or figures where the paper’s main conclusion still stands, plus legacy cell-line warnings.
          Hidden from the default feed.
        </dd>
      </dl>
      <h2>How to read paper influence grades</h2>
      <p>
        Grades run from S (highest) through A, B, C and D. They describe how influential and widely
        used the audited paper is across clinical care, trials and industry R&amp;D, academic citations,
        and public visibility. Each area is scored out of 10 based on verifiable references.
      </p>
      <h2>What the numbers mean</h2>
      <p>
        Each finding describes one discrepancy. A paper can have several. The concentration charts count
        each paper’s citations once within each group. The audited collection is selective, so the counts
        cannot estimate error rates across science.
      </p>
      <p>
        “Not on PubPeer” means we found no listing at the time of the check and no recorded retraction.
        It does not establish who first identified the problem. Unchecked papers are excluded from the
        novel count.
      </p>
      <h2>Evidence and intent</h2>
      <p>
        We describe observable contradictions and their possible effect on results. We make no
        allegations about authors’ intent or conduct. Read the original paper, corrections and public
        discussion alongside each finding.
      </p>
      <Back />
    </article>
  )
}
