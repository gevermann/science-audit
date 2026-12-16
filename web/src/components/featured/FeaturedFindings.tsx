import { memo, useEffect, useRef, useState } from 'react'
import { ArrowUpRight, Pause, Play, RotateCcw } from 'lucide-react'
import { useRpc } from '../../api'
import { ForesightLink } from '../ForesightLink'
import { Seed } from './Seed'
import { Curves } from './Curves'
import { Formula } from './Formula'

const features = [
  {
    id: 3944,
    pmcid: 'PMC11775347',
    journal: 'Nature Communications',
    title: 'One seed, 100 ammonia readings',
    summary: 'Python’s random number generator matches the first 99 readings in order to five decimal places. The last matches to three.',
    Scene: memo(Seed),
  },
  {
    id: 3477,
    pmcid: 'PMC11153544',
    journal: 'Nature Communications',
    title: 'Two curves, one set of numbers',
    summary: 'Figure 4b shows different curves for two points in time. In the source file, all 365 readings are identical.',
    Scene: memo(Curves),
  },
  {
    id: 1043,
    pmcid: 'PMC12350153',
    journal: 'Nature Aging',
    title: '6,396 measurements recreated',
    summary: 'A two-step calculation using data from aged mice reproduces every muscle fiber size in a separate experiment on younger mice.',
    Scene: memo(Formula),
  },
]

type Feature = (typeof features)[number] & { year: number | null }
const durationMs = 5400
const visibilityThreshold = 0.65

function Sequence({ items }: { items: Feature[] }) {
  const grid = useRef<HTMLDivElement>(null)
  const [reduced] = useState(() => matchMedia('(prefers-reduced-motion: reduce)'))
  const [progress, setProgress] = useState<number[]>(() => items.map(() => reduced.matches ? 1 : 0))
  const [visible, setVisible] = useState<boolean[]>([])
  const [paused, setPaused] = useState(false)
  const [priority, setPriority] = useState(0)

  useEffect(() => {
    const finish = () => {
      if (reduced.matches) setProgress(values => values.map(() => 1))
    }
    reduced.addEventListener('change', finish)
    return () => reduced.removeEventListener('change', finish)
  }, [reduced])

  // On narrow screens wait for each illustration to scroll into view.
  useEffect(() => {
    const panels = Array.from(grid.current!.querySelectorAll('.scene'))
    const observer = new IntersectionObserver(entries => {
      setVisible(previous => {
        const next = previous.slice()
        for (const entry of entries) next[panels.indexOf(entry.target)] = entry.intersectionRatio >= visibilityThreshold
        return next
      })
    }, { threshold: visibilityThreshold })
    panels.forEach(panel => observer.observe(panel))
    return () => observer.disconnect()
  }, [])

  const active = visible[priority] && progress[priority] < 1
    ? priority
    : progress.findIndex((value, i) => visible[i] && value < 1)
  useEffect(() => {
    if (paused || active < 0) return
    let frame: number
    let last = performance.now()
    function advance(now: number) {
      // A backgrounded tab should resume where the reader left off.
      const delta = Math.max(0, Math.min(now - last, 100)) / durationMs
      last = now
      setProgress(values => values.map((p, i) => i === active ? Math.min(1, p + delta) : p))
      frame = requestAnimationFrame(advance)
    }
    frame = requestAnimationFrame(advance)
    return () => cancelAnimationFrame(frame)
  }, [active, paused])

  function replay(index?: number) {
    setPriority(index ?? 0)
    setProgress(values => values.map((p, i) => index === undefined || i === index ? 0 : p))
    setPaused(false)
  }

  const done = progress.every(p => p === 1)
  const Control = done ? RotateCcw : paused ? Play : Pause
  return (
    <section className="featured" aria-labelledby="featured-title">
      <div className="heading">
        <h2 id="featured-title">Featured findings</h2>
        <button onClick={() => done ? replay() : setPaused(!paused)}>
          <Control size={15} aria-hidden="true" />
          {done ? 'Replay all' : paused ? 'Resume' : 'Pause'}
        </button>
      </div>
      <div className="feature-grid" ref={grid}>
        {items.map(({ id, title, summary, journal, year, Scene }, i) => (
          <article key={id} onPointerEnter={e => {
            if (e.pointerType === 'mouse' && !paused && !reduced.matches && progress[i] === 1) replay(i)
          }}>
            <div className="scene">
              <Scene progress={progress[i]} />
              <div className="scene-progress" style={{ transform: 'scaleX(' + progress[i] + ')' }} />
            </div>
            <div className="feature-source">
              <span>{journal}{year && ' · ' + year}</span>
              <button aria-label={'Replay ' + title} onClick={() => replay(i)}>
                <RotateCcw size={15} aria-hidden="true" />
              </button>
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
      finding.effective_verdict !== 'confirmed' ||
      !['critical', 'high'].includes(finding.effective_severity)
    ) return []
    return [{ ...feature, year: paper.year }]
  })
  return items.length ? <Sequence items={items} /> : null
}
