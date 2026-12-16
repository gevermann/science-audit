import assert from 'node:assert/strict'
import test from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { runnerImport } from 'vite'

const { module: { buildAutoClip, clips, Frame, Layout, validate } } = await runnerImport('./scripts/Video.tsx')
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

function offsetRecord() {
  const source = record({ id: 4724, pmcid: 'PMC10896730' })
  source.finding.title = 'Default title'
  source.finding.lay_title = '  Three groups   share decimal endings  '
  source.finding.lay_what_was_found = 'Fallback takeaway'
  source.finding.evidence_json.reader_brief.plain_summary = '  Nine rows match.  '
  return source
}

test('auto clips render the registered evidence and current reader copy', () => {
  const source = offsetRecord()
  const clip = buildAutoClip(source)
  assert.equal(clip.slug, 'finding-4724')
  assert.equal(clip.pmcid, source.paper.pmcid)
  assert.equal(clip.correction, undefined)
  const layout = renderToStaticMarkup(createElement(Layout, { clip, source, mode: 'isolated', link: 'example.org/finding/4724' }))
  assert.match(layout, /Three groups share decimal endings.*<main><\/main>.*Nine rows match\./)
  const frame = renderToStaticMarkup(createElement(Frame, { clip, source, progress: 1 }))
  assert.match(frame, /9 of 9 rows share decimal endings/)
  assert.doesNotMatch(frame, /undefined|NaN|Infinity/)
})

test('automatic copy uses fallbacks, bounds long text and includes separate corrections', () => {
  const source = offsetRecord()
  source.finding.lay_title = ' '
  const brief = source.finding.evidence_json.reader_brief
  brief.plain_summary = ''
  source.paper.has_correction = true
  const clip = buildAutoClip(source)
  assert.equal(clip.headline, 'Default title')
  assert.equal(clip.takeaway, 'Fallback takeaway')
  assert.equal(clip.correction, 'Correction covers separate issue')
  brief.correction_note = 'Separate panel corrected'
  delete source.finding.lay_what_was_found
  source.finding.lay_summary = 'Current API summary'
  assert.equal(buildAutoClip(source).takeaway, 'Current API summary')
  brief.plain_summary = 'Words '.repeat(200)
  source.finding.title = 'x'.repeat(300)
  const long = buildAutoClip(source)
  assert.equal(long.correction, brief.correction_note)
  assert.ok(long.headline.length <= 82 && long.takeaway.length <= 165)
  assert.match(long.takeaway, /Words…$/)
})

test('auto clips reject unregistered, mismatched, unverified and unsafe sources', () => {
  for (const change of [
    s => { s.finding.id = 99999999 },
    s => { s.finding.paper_id = s.paper.pmcid = 'PMC1' },
    s => { s.finding.cross_model_verified = false },
    s => { s.finding.effective_verdict = 'under_review' },
    s => { s.paper.is_retracted = true },
    s => { s.paper.has_expression_of_concern = true },
    s => { s.paper.has_correction = true; s.finding.evidence_json.reader_brief.correction_status = 'partial' },
  ]) {
    const source = offsetRecord()
    change(source)
    assert.throws(() => buildAutoClip(source), /Unregistered|Recheck/)
  }
})

test('automatic paired scenes require both current crop URLs', () => {
  const source = record({ id: 3777, pmcid: 'PMC7732843' })
  source.finding.title = 'Two panels'
  source.finding.summary = 'Compare the crops'
  assert.equal(buildAutoClip(source).Scene, 'pair')
  delete source.finding.image_compare.panel_b_url
  assert.throws(() => buildAutoClip(source), /Recheck/)
})
