// From web/, run node scripts/featured-frames.mjs Seed > /tmp/seed.html
import { readFileSync } from 'node:fs'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { runnerImport } from 'vite'

const [name, ...steps] = process.argv.slice(2)
const frames = steps.length ? steps.map(Number) : [0, 0.15, 0.35, 0.55, 0.75, 1]
if (!name || !/^[A-Z]\w*$/.test(name) || frames.some(p => !(p >= 0 && p <= 1))) {
  throw new Error('Usage: node scripts/featured-frames.mjs ComponentName [0 0.5 1]')
}

const { module } = await runnerImport('./src/components/featured/' + name + '.tsx')
const Scene = module[name]
if (!Scene) throw new Error('Expected a named export matching ' + name + '.tsx')

const fonts = readFileSync('index.html', 'utf8').match(/href="https:\/\/fonts.googleapis.com\/css2[^"]+"/)?.[0]
console.log(`<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>${name} frames</title>
${fonts ? '<link rel="stylesheet" ' + fonts + '>' : ''}
<style>
body { margin:16px; background:#fcf9ee; display:grid; gap:16px; grid-template-columns:repeat(auto-fit,minmax(min(100%,360px),360px)); }
figure { margin:0; min-width:0; font:14px 'IBM Plex Mono',monospace; }
svg { margin-top:6px; background:#fffcf4; outline:1px solid #d8d3c9; }
</style><body>`)
frames.forEach((progress, i) => {
  const svg = renderToStaticMarkup(createElement(Scene, { progress, id: Number(process.env.FINDING_ID) }), { identifierPrefix: 'frame' + i })
  console.log(`<figure><figcaption>${name} · ${progress}</figcaption>${svg}</figure>`)
})
console.log('</body></html>')
