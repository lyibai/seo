// Regenerate the site icons from the SVG sources in this folder.
// Usage (needs Playwright + Chromium):  node scripts/icons/gen-icons.cjs
// Output goes to frontend/public, then `npm run build` copies it to backend/static.
// Optional: losslessly shrink the PNGs afterwards (Pillow): im.save(f, optimize=True, compress_level=9).
// Avoid palette quantisation: it bands the gradient.
const fs = require('fs')
const path = require('path')
const { chromium } = require('playwright')

const SRC = __dirname
const OUT = path.resolve(__dirname, '../../frontend/public')

const jobs = [
  // [source svg, output file, size]
  ['favicon.svg', 'favicon-16.png', 16],
  ['favicon.svg', 'favicon-32.png', 32],
  ['favicon.svg', 'favicon-48.png', 48],
  ['icon-full.svg', 'icon-192.png', 192],
  ['icon-full.svg', 'icon-512.png', 512],
  ['icon-maskable.svg', 'icon-maskable-512.png', 512],
  ['icon-apple.svg', 'apple-touch-icon.png', 180],
]

function ico(pngs) {
  // ICO container with PNG payloads (supported by all current browsers / Windows Vista+)
  const header = Buffer.alloc(6)
  header.writeUInt16LE(0, 0); header.writeUInt16LE(1, 2); header.writeUInt16LE(pngs.length, 4)
  const dir = Buffer.alloc(16 * pngs.length)
  let offset = 6 + dir.length
  pngs.forEach(({ size, data }, i) => {
    const o = i * 16
    dir.writeUInt8(size >= 256 ? 0 : size, o)
    dir.writeUInt8(size >= 256 ? 0 : size, o + 1)
    dir.writeUInt8(0, o + 2); dir.writeUInt8(0, o + 3)
    dir.writeUInt16LE(1, o + 4); dir.writeUInt16LE(32, o + 6)
    dir.writeUInt32LE(data.length, o + 8); dir.writeUInt32LE(offset, o + 12)
    offset += data.length
  })
  return Buffer.concat([header, dir, ...pngs.map(p => p.data)])
}

;(async () => {
  const browser = await chromium.launch()
  const page = await browser.newPage({ deviceScaleFactor: 1 })
  const made = {}
  for (const [src, out, size] of jobs) {
    const svg = fs.readFileSync(path.join(SRC, src), 'utf8')
    await page.setViewportSize({ width: size, height: size })
    await page.setContent(`<html><body style="margin:0;background:transparent">
      <img src="data:image/svg+xml;base64,${Buffer.from(svg).toString('base64')}" width="${size}" height="${size}" style="display:block">
      </body></html>`)
    await page.waitForFunction(() => document.images[0].complete)
    const data = await page.screenshot({ omitBackground: true, clip: { x: 0, y: 0, width: size, height: size } })
    made[out] = data
    if (!out.startsWith('favicon-')) fs.writeFileSync(path.join(OUT, out), data)
  }
  await browser.close()
  fs.writeFileSync(path.join(OUT, 'favicon.ico'), ico([16, 32, 48].map(s => ({ size: s, data: made[`favicon-${s}.png`] }))))
  fs.writeFileSync(path.join(OUT, 'favicon-32.png'), made['favicon-32.png'])
  fs.copyFileSync(path.join(SRC, 'favicon.svg'), path.join(OUT, 'favicon.svg'))
  console.log('icons written to', OUT)
})()
