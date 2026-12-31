// Renders demo.html to demo.gif. Needs Node, ffmpeg and Google Chrome:
//   npm install --no-save --prefix /tmp/render playwright-core@1.66.1
//   NODE_PATH=/tmp/render/node_modules node docs/media/render.mjs [seconds...]
// With times it only writes those frames as PNG files to the current folder.
import { execFileSync } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const { chromium } = createRequire(import.meta.url)('playwright-core')
const FPS = 20 // a GIF counts in hundredths of a second: 20 fits exactly
const WORKERS = 6
const page = new URL('demo.html', import.meta.url)
const output = new URL('demo.gif', import.meta.url).pathname
const times = process.argv.slice(2).map(Number)
const browser = await chromium.launch({ channel: 'chrome' })

async function open() {
  const tab = await browser.newPage({ viewport: { width: 1200, height: 675 } })
  await tab.goto(page.href, { waitUntil: 'networkidle' })
  await tab.evaluate(async () => {
    const loaded = await Promise.all(['16px Inter', '16px Mono'].map(font => document.fonts.load(font)))
    if (loaded.some(fonts => !fonts.length)) throw new Error('a font did not load')
  })
  return tab
}

if (times.length) {
  const tab = await open()
  for (const time of times) {
    await tab.evaluate(t => window.seek(t), time)
    await tab.screenshot({ path: `frame-${time}.png` })
  }
} else {
  const folder = mkdtempSync(join(tmpdir(), 'mr-agents-gif-'))
  const tabs = await Promise.all(Array.from({ length: WORKERS }, open))
  const total = Math.round((await tabs[0].evaluate(() => window.DURATION)) * FPS)
  await Promise.all(tabs.map(async (tab, worker) => {
    for (let frame = worker; frame < total; frame += WORKERS) {
      await tab.evaluate(t => window.seek(t), frame / FPS)
      await tab.screenshot({ path: join(folder, `${String(frame).padStart(4, '0')}.png`) })
    }
  }))
  execFileSync('ffmpeg', ['-v', 'error', '-y', '-framerate', String(FPS), '-i', join(folder, '%04d.png'),
    '-filter_complex', 'split[a][b];[a]palettegen=stats_mode=full[p];[b][p]paletteuse=dither=none:diff_mode=rectangle',
    '-loop', '0', output], { stdio: 'inherit' })
  rmSync(folder, { recursive: true })
}
await browser.close()
