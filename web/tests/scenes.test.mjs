import assert from 'node:assert/strict'
import test from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { runnerImport } from 'vite'

const pair = {
  panel_a_label: 'A', panel_b_label: 'B',
  panel_a_url: '/a.png', panel_b_url: '/b.png',
}

for (const [name, ids] of Object.entries({
  Seed: [3944], Formula: [1043], Curves: [3477], Survival: [2233],
  Averages: [3454, 3853], Series: [3261, 3268, 774], Streams: [4042, 4468],
  PairedCrops: [3777, 3779],
})) {
  test(name + ' renders accessible, finite frames and animates the evidence', async () => {
    const { module } = await runnerImport('./src/components/featured/' + name + '.tsx')
    for (const id of ids) {
      const frames = [0, 0.35, 0.65, 1].map(progress => {
        const svg = renderToStaticMarkup(createElement(module[name], { id, progress, pair }))
        assert.match(svg, /<svg[^>]+role="img"/)
        assert.match(svg, /aria-label="[^"]+"/)
        assert.doesNotMatch(svg, /NaN|Infinity|undefined/)
        return svg
      })
      assert.notEqual(frames[0], frames[1])
      assert.notEqual(frames[1], frames[3])
      if (name === 'PairedCrops') {
        assert.equal(frames[0], frames[3], 'hold the original side-by-side comparison')
      }
    }
  })
}
