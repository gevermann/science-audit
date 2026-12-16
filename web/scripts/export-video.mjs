// Run from web/. See src/components/featured/README.md for examples.
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { mkdir, readFile, rename, rm, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { pipeline } from 'node:stream/promises'
import { parseArgs } from 'node:util'
import { chromium } from 'playwright-core'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { runnerImport } from 'vite'

const { values: { mode, out, preview, auto }, positionals } = parseArgs({
  options: {
    mode: { type: 'string', default: 'isolated' },
    out: { type: 'string' },
    auto: { type: 'boolean' },
    preview: { type: 'boolean' },
  },
  allowPositionals: true,
})
const { module: { buildAutoClip, clips, Frame, Layout, validate } } = await runnerImport('./scripts/Video.tsx')
const ids = new Set(positionals.map(Number))
const curated = new Map(clips.map(clip => [clip.id, clip]))
const selected = [...(ids.size ? ids : curated.keys())]
if (!out || !['isolated', 'integrated'].includes(mode) ||
    selected.some(id => !Number.isSafeInteger(id) || id <= 0 || (!auto && !curated.has(id)))) {
  throw new Error('Usage: node scripts/export-video.mjs --out DIR [--mode isolated|integrated] [--auto] [--preview] [finding IDs]')
}
const base = new URL(process.env.PUBLIC_BASE_URL || 'https://audit.science')
const css = await readFile('scripts/video.css', 'utf8')
const fonts = (await readFile('index.html', 'utf8')).match(/href="https:\/\/fonts.googleapis.com\/css2[^"]+"/)[0]
const height = mode === 'isolated' ? 675 : 360
const fps = 30
const duration = 10

async function download(url) {
  const response = await fetch(url, { signal: AbortSignal.timeout(20000) })
  if (!response.ok) throw new Error('HTTP ' + response.status + ' fetching ' + url)
  return response
}

async function loadClip(id) {
  const url = new URL('/rpc/findings.get?id=' + id, base)
  const source = await (await download(url)).json()
  if (source.finding?.id !== id) throw new Error('Unexpected finding for ' + id)
  const clip = curated.get(id) ?? buildAutoClip(source)
  if (!clip.auto) validate(clip, source)
  if (clip.Scene === 'pair') {
    const pair = source.finding.image_compare
    for (const key of ['panel_a_url', 'panel_b_url']) {
      const image = await download(pair[key])
      const type = image.headers.get('content-type')
      if (!/^image\/(png|jpeg|webp)$/.test(type)) throw new Error('Invalid crop ' + pair[key])
      pair[key] = 'data:' + type + ';base64,' + Buffer.from(await image.arrayBuffer()).toString('base64')
    }
  }
  return { clip, source }
}

async function* frames(page, clip, source) {
  const link = base.host + '/finding/' + clip.id
  const layout = renderToStaticMarkup(createElement(Layout, { clip, source, mode, link }))
  await page.setContent(`<!doctype html><meta charset="utf-8"><link rel="stylesheet" ${fonts}><style>${css}</style>${layout}`)
  await page.evaluate(async () => {
    for (const name of ['DM Sans', 'IBM Plex Mono', 'Newsreader']) {
      if (!(await document.fonts.load('500 20px "' + name + '"')).length) throw new Error('Missing font ' + name)
    }
    await document.fonts.ready
  })
  const cdp = await page.context().newCDPSession(page)
  let previous, buffer
  for (let i = 0; i < (preview ? 1 : duration * fps); i++) {
    // Hold the introduction for 0.8 s and the result for 2.6 s.
    const progress = preview ? 1 : Math.min(1, Math.max(0, (i / fps - 0.8) / 6.6))
    const svg = renderToStaticMarkup(createElement(Frame, { clip, source, progress }))
    if (!svg) throw new Error('Empty scene for ' + clip.id)
    if (svg !== previous) {
      await page.evaluate(async html => {
        const main = document.querySelector('main')
        main.innerHTML = html
        await Promise.all(Array.from(main.querySelectorAll('image'), node => {
          const image = new Image()
          image.src = node.href.baseVal
          return image.decode()
        }))
        await document.fonts.ready
        const footer = document.querySelector('footer')
        if (document.documentElement.scrollWidth > innerWidth ||
            (footer && footer.getBoundingClientRect().bottom > innerHeight - 12)) {
          throw new Error('Video layout overflows by ' + (footer?.getBoundingClientRect().bottom - innerHeight + 12))
        }
      }, svg)
      const { data } = await cdp.send('Page.captureScreenshot', {
        format: 'png', optimizeForSpeed: true, captureBeyondViewport: true,
        clip: { x: 0, y: 0, width: 540, height, scale: 2 },
      })
      buffer = Buffer.from(data, 'base64')
      previous = svg
    }
    yield buffer
  }
  await cdp.detach()
}

async function encode(images, file) {
  const temp = file + '.' + process.pid + '.partial.mp4'
  const ff = spawn(process.env.FFMPEG || 'ffmpeg', [
    '-loglevel', 'error', '-y', '-f', 'image2pipe', '-framerate', String(fps), '-vcodec', 'png', '-i', 'pipe:0',
    '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo', '-t', String(duration),
    '-c:v', 'libx264', '-threads', '3', '-preset', 'veryfast', '-crf', '16', '-pix_fmt', 'yuv420p',
    '-c:a', 'aac', '-b:a', '96k', '-movflags', '+faststart', temp,
  ], { stdio: ['pipe', 'ignore', 'inherit'] })
  try {
    const [[code]] = await Promise.all([once(ff, 'close'), pipeline(images, ff.stdin)])
    if (code !== 0) throw new Error('FFmpeg exited with ' + code)
    await rename(temp, file)
  } finally {
    if (ff.exitCode === null) ff.kill()
    await rm(temp, { force: true })
  }
}

await mkdir(out, { recursive: true })
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || '/usr/bin/chromium' })
async function worker() {
  const page = await browser.newPage({ viewport: { width: 540, height } })
  while (selected.length) {
    const { clip, source } = await loadClip(selected.shift())
    const file = join(out, clip.slug + '-' + mode + (preview ? '.png' : '.mp4'))
    const images = frames(page, clip, source)
    if (preview) await writeFile(file, images)
    else await encode(images, file)
    console.log(file)
  }
}
try {
  await Promise.all([worker(), worker(), worker()])
} finally {
  await browser.close()
}
