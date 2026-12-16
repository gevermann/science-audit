import { useState } from 'react'
import { useRpc } from '../api'
import { getReaderBrief } from '../readerBrief'
import { ExternalLink } from './ExternalLink'
import { ForesightLink } from './ForesightLink'

export function FeaturedFinding() {
  const { data } = useRpc('findings.get', { id: 3251 })
  const [failed, setFailed] = useState(false)
  const images = getReaderBrief(data?.finding.evidence_json)?.image_compare
  if (
    failed ||
    !data ||
    !images?.panel_a_url ||
    !images.panel_b_url ||
    data.paper.pmcid !== 'PMC5833800' ||
    data.paper.is_retracted ||
    data.paper.has_correction ||
    data.paper.has_expression_of_concern ||
    data.finding.effective_verdict !== 'confirmed'
  ) {
    return null
  }

  return (
    <figure className="featured">
      <ForesightLink to={'/finding/' + data.finding.id}>
        <div className="panels">
          <div>
            <span>Radiation alone</span>
            <img src={images.panel_a_url} alt={images.panel_a_label} onError={() => setFailed(true)} />
          </div>
          <div>
            <span>Drug before radiation</span>
            <img src={images.panel_b_url} alt={images.panel_b_label} onError={() => setFailed(true)} />
          </div>
        </div>
        <span className="observation">
          <b>Different treatments, matching cells.</b> Follow the arc of blue dots near the center.
          The colors change, but the dots line up. <strong>See the evidence →</strong>
        </span>
      </ForesightLink>
      <figcaption>
        <ExternalLink href="https://www.nature.com/articles/s41419-018-0304-8/figures/3">
          Jalili-Firoozinezhad et al. (2018), Fig. 3c
        </ExternalLink>{' '}
        · Aligned crops ·{' '}
        <ExternalLink href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</ExternalLink>
      </figcaption>
    </figure>
  )
}
