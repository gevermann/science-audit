import { Finding4628 } from './Finding4628'
import { Finding4669 } from './Finding4669'
import { Finding4698 } from './Finding4698'
import { Finding4701 } from './Finding4701'
import { Finding4702 } from './Finding4702'
import { Finding4740 } from './Finding4740'
import { Finding4751 } from './Finding4751'
import { Offsets, offsetsCatalog } from './Offsets'
import { Gut } from './Gut'
import { Tumors } from './Tumors'
import { useState } from 'react'
import type { Item } from '../../api'
import { ForesightLink } from '../ForesightLink'
import { usePlayback } from './usePlayback'
import { Seed } from './Seed'
import { Formula } from './Formula'
import { Curves } from './Curves'
import { Series, seriesCatalog } from './Series'
import { Streams, streamsCatalog } from './Streams'
import { Staining } from './Staining'
import { Fixations } from './Fixations'
import { Midpoint } from './Midpoint'
import { Averages, averagesCatalog } from './Averages'
import { Survival } from './Survival'
import { PairedCrops, pairedCropsCatalog } from './PairedCrops'

// Pin curated demonstrations to the source finding and paper, never to rank.
type Scene = (props: { id: number; progress: number }) => React.ReactNode
type Entry = [string, Scene | 'pair']
export const bespokeCatalog: Record<number, Entry> = {
  2233: ['PMC6318225', Survival],
  3340: ['PMC6675628', Tumors],
  4042: ['PMC12095463', Fixations],
  3761: ['PMC10067939', Midpoint],
  3944: ['PMC11775347', Seed],
  4266: ['PMC10724067', Staining],
  3268: ['PMC6327034', Gut],
  1043: ['PMC12350153', Formula],
  3477: ['PMC11153544', Curves],
  4628: ['PMC12904247', Finding4628],
  4701: ['PMC6941981', Finding4701],
  4702: ['PMC10696095', Finding4702],
  4698: ['PMC8991263', Finding4698],
  4669: ['PMC12647648', Finding4669],
  4740: ['PMC12612160', Finding4740],
  4751: ['PMID30305731', Finding4751],
}

export const catalog = { ...bespokeCatalog }
function register(papers: Record<number, string>, scene: Entry[1]) {
  for (const [key, pmcid] of Object.entries(papers)) {
    const id = Number(key)
    if (catalog[id]) throw new Error('Duplicate scene for finding ' + id)
    catalog[id] = [pmcid, scene]
  }
}
register(averagesCatalog, Averages)
register(seriesCatalog, Series)
register(streamsCatalog, Streams)
register(pairedCropsCatalog, 'pair')
register(offsetsCatalog, Offsets)

export function ListScene({ item, fallback }: { item: Item; fallback: React.ReactNode }) {
  const [failed, setFailed] = useState(false)
  const entry = catalog[item.id]
  if (failed || !entry || entry[0] !== item.paper_id || item.effective_verdict !== 'confirmed' ||
      item.is_retracted || item.has_expression_of_concern ||
      (item.has_correction && item.correction_status !== 'separate_issue')) return fallback
  if (entry[1] === 'pair' && (!item.image_compare?.panel_a_url || !item.image_compare.panel_b_url)) return fallback
  return <Player item={item} Scene={entry[1]} onError={() => setFailed(true)} />
}

function Player({ item, Scene, onError }: {
  item: Item
  Scene: Scene | 'pair'
  onError: () => void
}) {
  const { grid, progress, replay } = usePlayback(1)
  return (
    <div className="record-media" ref={grid}>
      <ForesightLink className="scene" to={'/finding/' + item.id}
        onPointerEnter={e => { if (e.pointerType === 'mouse') replay(0) }}
        onFocus={() => replay(0)}>
        {Scene === 'pair'
          ? <PairedCrops id={item.id} pair={item.image_compare!} progress={progress[0]} onError={onError} />
          : <Scene id={item.id} progress={progress[0]} />}
      </ForesightLink>
    </div>
  )
}
