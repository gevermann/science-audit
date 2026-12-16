import assert from 'node:assert/strict'
import test from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { runnerImport } from 'vite'

const { module: { clips, Frame, Layout, validate } } = await runnerImport('./scripts/Video.tsx')
function record(clip) {
  return {
    paper: {
      pmcid: clip.pmcid, title: 'Study of A & B', journal_raw: 'Example journal',
      year: 2025, has_correction: !!clip.correction,
    },
    finding: {
      id: clip.id, paper_id: clip.pmcid, effective_verdict: 'confirmed', cross_model_verified: true,
      effective_severity: 'critical', conclusion_impact: 'undermines_key_figure',
      evidence_json: { reader_brief: { correction_status: 'separate_issue' } },
      image_compare: { panel_a_label: 'Panel A', panel_b_label: 'Panel B', panel_a_url: '/a.png', panel_b_url: '/b.png' },
    },
  }
}

test('each export has a distinct slug and renders the same evidence inside either layout', () => {
  assert.equal(new Set(clips.map(c => c.slug)).size, clips.length)
  assert.equal(new Set(clips.map(c => c.id)).size, clips.length)
  for (const clip of clips) {
    const source = record(clip)
    validate(clip, source)
    const link = 'example.org/finding/' + clip.id
    const layout = mode => renderToStaticMarkup(createElement(Layout, { clip, source, link, mode }))
    assert.equal(layout('integrated'), '<main></main>')
    const isolated = layout('isolated')
    for (const text of ['Critical', 'Undermines a key figure', 'Study of A &amp; B', 'Example journal', '2025', link, '<main></main>']) {
      assert.ok(isolated.includes(text), text)
    }
    if (clip.correction) assert.ok(isolated.includes(clip.correction))
    source.finding.conclusion_impact = 'changes_or_invalidates_outcome'
    assert.match(layout('isolated'), /Changes outcome/)
    for (const progress of [0, 0.5, 1]) {
      const frame = renderToStaticMarkup(createElement(Frame, { clip, source, progress }))
      assert.match(frame, /<svg[^>]*viewBox="0 0 360 240"/)
      assert.doesNotMatch(frame, /undefined|NaN|Infinity/)
    }
  }
})

test('stop an export when its evidence or publication status needs another look', () => {
  const clip = clips[0]
  for (const change of [
    s => { s.paper.pmcid = 'different' },
    s => { s.finding.id++ },
    s => { s.finding.effective_verdict = 'dismissed' },
    s => { s.finding.cross_model_verified = false },
    s => { s.paper.is_retracted = true },
    s => { s.paper.has_expression_of_concern = true },
    s => { s.paper.has_correction = true },
    s => { s.paper.title = '' },
  ]) {
    const source = record(clip)
    change(source)
    assert.throws(() => validate(clip, source), /Recheck/)
  }
  const corrected = clips.find(c => c.correction)
  const source = record(corrected)
  source.finding.evidence_json.reader_brief.correction_status = 'partial'
  assert.throws(() => validate(corrected, source), /Recheck/)
})
