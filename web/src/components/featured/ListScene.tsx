import { Gut } from './Gut'
import { Tumors } from './Tumors'
import { useState } from 'react'
import type { Item } from '../../api'
import { ForesightLink } from '../ForesightLink'
import { usePlayback } from './usePlayback'
import { Seed } from './Seed'
import { Formula } from './Formula'
import { Curves } from './Curves'
import { Series } from './Series'
import { Streams } from './Streams'
import { Staining } from './Staining'
import { Fixations } from './Fixations'
import { Midpoint } from './Midpoint'
import { Averages } from './Averages'
import { Survival } from './Survival'
import { PairedCrops } from './PairedCrops'

// Pin curated demonstrations to the source finding and paper, never to rank.
type Scene = (props: { id: number; progress: number }) => React.ReactNode
const catalog: Record<number, [string, Scene | 'pair']> = {
  2233: ['PMC6318225', Survival],
  3261: ['PMC5826565', Series],
  3454: ['PMC8169200', Averages],
  3777: ['PMC7732843', 'pair'],
  3316: ['PMC4297291', Series],
  3778: ['PMC6441020', 'pair'],
  3853: ['PMC6368552', Averages],
  3297: ['PMC6728375', Averages],
  3305: ['PMC6883167', Series],
  3340: ['PMC6675628', Tumors],
  4042: ['PMC12095463', Fixations],
  3356: ['PMC10066039', Series],
  3267: ['PMC8131593', Averages],
  3779: ['PMC6794326', 'pair'],
  3462: ['PMC11286534', Averages],
  1347: ['PMC7611962', Averages],
  3363: ['PMC10382535', Averages],
  3854: ['PMC6754459', Averages],
  3761: ['PMC10067939', Midpoint],
  4049: ['PMC11437077', Streams],
  4051: ['PMC5118546', 'pair'],
  3762: ['PMC11186790', Averages],
  3944: ['PMC11775347', Seed],
  3855: ['PMC10915158', Streams],
  4468: ['PMC12214963', Streams],
  1162: ['PMC10086027', Series],
  3323: ['PMC4860133', 'pair'],
  4130: ['PMC9588060', Averages],
  4074: ['PMC11144272', Streams],
  3342: ['PMC6568171', 'pair'],
  3382: ['PMC5862886', 'pair'],
  774: ['PMC9849227', Series],
  3274: ['PMC6940392', Averages],
  4266: ['PMC10724067', Staining],
  3448: ['PMC6715656', Series],
  3452: ['PMC10984943', Series],
  3916: ['PMC6277446', Averages],
  3428: ['PMC7817668', Series],
  2191: ['PMC5405470', 'pair'],
  3476: ['PMC7998027', Series],
  3268: ['PMC6327034', Gut],
  3872: ['PMC11443074', Streams],
  3272: ['PMC5803194', 'pair'],
  3226: ['PMC5871851', 'pair'],
  3807: ['PMC6702226', Averages],
  1147: ['PMC5504657', 'pair'],
  3808: ['PMC7052193', Averages],
  2944: ['PMC7381747', 'pair'],
  1043: ['PMC12350153', Formula],
  3355: ['PMC4159424', 'pair'],
  3477: ['PMC11153544', Curves],
}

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
