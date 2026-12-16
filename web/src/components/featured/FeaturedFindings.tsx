import { memo } from 'react'
import { ArrowUpRight } from 'lucide-react'
import { usePlayback } from './usePlayback'
import { useRpc } from '../../api'
import { ForesightLink } from '../ForesightLink'
import { Tag } from '../Tag'
import { label } from '../../common'
import { Streams } from './Streams'
import { Staining } from './Staining'
import { Fixations } from './Fixations'

const outcome = 'changes_or_invalidates_outcome'
const features = [
  {
    id: 4266,
    pmcid: 'PMC10724067',
    title: 'One seed reproduces 2.8 million staining values',
    summary: 'Every value in a brain staining plot for 15 people matches a random sequence scaled in two bands. The plot can’t independently verify which cells tested positive.',
    Scene: memo(Staining),
  },
  {
    id: 4042,
    pmcid: 'PMC12095463',
    title: 'A random sequence fits 800 eye-tracking counts',
    summary: 'A model using seed 50 explains over 99% of the variation in eye-tracker counts. Webcam data alone show no clear link between experience and fewer fixations.',
    Scene: memo(Fixations),
  },
  {
    id: 3855,
    pmcid: 'PMC10915158',
    title: '394 neuron readings match to five decimals',
    summary: 'Rescaling one random sequence reproduces 33 columns across five panels. Those readings underpin the study’s estimates of how reliably neurons responded to ultrasound.',
    Scene: memo(Streams),
  },
]

type Feature = (typeof features)[number] & { journal: string; year: number | null }
function Sequence({ items }: { items: Feature[] }) {
  const { grid, progress, replay } = usePlayback(items.length)
  return (
    <section className="featured" aria-labelledby="featured-title">
      <div className="heading">
        <h2 id="featured-title">Featured findings</h2>
      </div>
      <div className="feature-grid" ref={grid}>
        {items.map(({ id, title, summary, journal, year, Scene }, i) => (
          <article key={id} onPointerEnter={e => {
            if (e.pointerType === 'mouse') replay(i)
          }} onFocus={() => replay(i)}>
            <div className="scene">
              <Scene id={id} progress={progress[i]} />
              <div className="scene-progress" style={{ transform: 'scaleX(' + progress[i] + ')' }} />
            </div>
            <div className="feature-source">
              <span>{journal}{year && ' · ' + year}</span>
              <Tag>{label(outcome)}</Tag>
            </div>
            <h3>
              <ForesightLink to={'/finding/' + id}>
                {title} <ArrowUpRight size={19} aria-hidden="true" />
              </ForesightLink>
            </h3>
            <p>{summary}</p>
          </article>
        ))}
      </div>
    </section>
  )
}

export function FeaturedFindings() {
  const results = [
    useRpc('findings.get', { id: features[0].id }),
    useRpc('findings.get', { id: features[1].id }),
    useRpc('findings.get', { id: features[2].id }),
  ]
  if (results.some(result => result.isFetching)) {
    return (
      <section className="featured" aria-busy="true">
        <div className="heading"><h2>Featured findings</h2></div>
        <div className="feature-grid" aria-hidden="true">
          {features.map(({ id }) => (
            <article key={id}>
              <div className="scene skel aspect-[3/2]" />
              <div className="feature-source"><span className="skel skel-line-sm w-2/3 my-3" /></div>
              <div className="skel skel-title" />
              <div className="skel h-16" />
            </article>
          ))}
        </div>
      </section>
    )
  }
  // Withdraw a curated illustration if its source record changes status.
  const items = features.flatMap((feature, i) => {
    const data = results[i].data
    if (!data) return []
    const { paper, finding } = data
    if (
      paper.pmcid !== feature.pmcid ||
      paper.is_retracted ||
      paper.has_correction ||
      paper.has_expression_of_concern ||
      finding.id !== feature.id ||
      finding.effective_verdict !== 'confirmed' ||
      !finding.cross_model_verified ||
      finding.issue_type !== 'synthetic_or_prng_data' ||
      finding.conclusion_impact !== outcome ||
      !['critical', 'high'].includes(finding.effective_severity)
    ) return []
    return [{ ...feature, journal: paper.journal_canonical, year: paper.year }]
  })
  return items.length ? <Sequence items={items} /> : null
}
