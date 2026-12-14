import { ImpactCard } from './components/ImpactBadge'
import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ArrowLeft, ArrowUpRight, Copy } from 'lucide-react'
import { useRpc, type Paper } from './api'
import { title, summary, label, number, Status, ProofImage, Badges, Related, Tier } from './common'

function PaperContext({ paper: p, dossier = false }: { paper: Paper; dossier?: boolean }) {
  const authors = p.authors
    .map((a) => (typeof a === 'string' ? a : a.name || [a.given, a.family].filter(Boolean).join(' ')))
    .filter(Boolean)
  const Heading = dossier ? 'h1' : 'h2'
  return (
    <section className="paper">
      <div className="kicker">{dossier ? 'Paper dossier' : 'Source paper'}</div>
      <Heading>
        {dossier ? (
          p.title
        ) : (
          <Link to={'/paper/' + p.pmcid}>
            {p.title} <ArrowUpRight size={22} />
          </Link>
        )}
      </Heading>
      {authors.length > 0 && <p>{authors.join(', ')}</p>}
      <div className="meta">
        <b>{p.journal_canonical}</b>
        <Tier value={p.venue_tier} />
        {p.year && <span>{p.year}</span>}
        <span>{number(p.citations)} citations</span>
        <span>{p.pmcid}</span>
      </div>
      {p.is_retracted && <p className="notice">The journal has retracted this paper.</p>}
      {p.has_correction && <p className="notice">A correction has been published for this paper.</p>}
      {p.has_expression_of_concern && (
        <p className="notice">An expression of concern has been issued.</p>
      )}
      <div className="links">
        <a href={'https://pmc.ncbi.nlm.nih.gov/articles/' + encodeURIComponent(p.pmcid) + '/'}>
          PubMed Central ↗
        </a>
        {p.doi && (
          <a href={'https://doi.org/' + p.doi.replace(/^https?:\/\/(dx\.)?doi\.org\//, '')}>DOI ↗</a>
        )}
        {p.pubpeer_url && /^https?:\/\//.test(p.pubpeer_url) && <a href={p.pubpeer_url}>PubPeer ↗</a>}
        {!dossier && <Link to={'/paper/' + p.pmcid}>Full dossier →</Link>}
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
    <Link className="text-link mb-8" to="/#findings">
      <ArrowLeft size={16} /> All findings
    </Link>
  )
}

export function FindingDetail() {
  const { id } = useParams()
  const { data, error } = useRpc('findings.get', { id: Number(id) })
  if (!data) return <Status error={error} />
  const { finding: f, paper, reviews, sibling_findings: siblings } = data
  return (
    <div className="inner reading">
      <Back />
      <Badges item={f} />
      <h1>{title(f)}</h1>
      <p className="lead">{summary(f)}</p>
      {f.effective_verdict !== 'confirmed' && (
        <p className="notice">
          This record is outside the verified feed. Review status — {label(f.effective_verdict)}.
        </p>
      )}
      <div className="brief">
        <section>
          <h3>What happened?</h3>
          <p>{f.lay_what_happened || f.summary}</p>
        </section>
        <section>
          <h3>Does it change the paper’s conclusion?</h3>
          <p>
            <b>{label(f.conclusion_impact)}.</b>{' '}
            {f.lay_why_it_matters ||
              (f.conclusion_impact === 'unknown'
                ? 'The effect on the conclusion has yet to be established.'
                : '')}
          </p>
        </section>
        <section>
          <h3>What kind of problem is this?</h3>
          <p>
            <b>{label(f.issue_type)}.</b> We report checks of calculations, pixels, plotted data and
            sequences. These checks cannot establish intent.
          </p>
        </section>
      </div>
      <ImpactCard paper={paper} />
      {f.visual_proofs.length > 0 && (
        <section className="gallery">
          <h2>Visual evidence</h2>
          {f.visual_proofs.map((proof, i) => (
            <figure key={i}>
              <ProofImage proof={proof} full />
              <figcaption>{proof.caption}</figcaption>
            </figure>
          ))}
        </section>
      )}
      <PaperContext paper={paper} />
      <details className="technical">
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
      <h2 className="mt-12">Other findings on this paper</h2>
      <Related
        headline={siblings.filter((s) => ['critical', 'high'].includes(s.effective_severity))}
        diagnostics={siblings.filter((s) => ['medium', 'low'].includes(s.effective_severity))}
        other={siblings.filter((s) => s.effective_severity === 'inconsequential')}
      />
    </div>
  )
}
export function PaperDetail() {
  const { pmcid } = useParams()
  const { data, error } = useRpc('papers.get', { pmcid: pmcid || '' })
  if (!data) return <Status error={error} />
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
          The discrepancy changes a headline outcome or directly challenges the evidence for a core
          claim, such as an unexplained duplication in a central figure.
        </dd>
        <dt className="high">High</dt>
        <dd>
          A serious discrepancy affects a major image, calculation, dataset or reagent. Its effect on the
          overall conclusion may remain uncertain.
        </dd>
        <dt>Medium and low</dt>
        <dd>
          Secondary checks that may help authors correct reporting or arithmetic. These diagnostics and
          legacy cell-line warnings are hidden from the default feed.
        </dd>
      </dl>
      <h2>How to read impact grades</h2>
      <p>
        Grades run from S (highest) through A, B, C and D. They describe a paper’s reach in patient
        care, industry, academic research and public life. Each area is scored out of 10. A dash
        means no score is available. A citation or a trial reference alone cannot establish that
        a discrepancy changed a decision or caused harm.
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
