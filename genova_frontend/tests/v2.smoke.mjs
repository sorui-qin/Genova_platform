// Run after npm run build. Serve only this build, with a hard fail on any business traffic.
import { testDelete } from './v2delete.mjs'
import { testTarpass } from './v2tarpass.mjs'
import { testGeneration } from './v2generation.mjs'
import { testProtein } from './v2protein.mjs'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { createReadStream, existsSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { extname } from 'node:path'

const { chromium } = createRequire(import.meta.url)('playwright')
const served = [], denied = []
const types = { '.js': 'text/javascript', '.html': 'text/html', '.wasm': 'application/wasm', '.woff2': 'font/woff2',
  '.json': 'application/json', '.svg': 'image/svg+xml', '.png': 'image/png', '.css': 'text/css', '.gif': 'image/gif' }
// An ephemeral origin with no backend or proxy. Record independently of the browser network hooks.
const server = createServer((req, res) => {
  const pathname = new URL(req.url, 'http://127.0.0.1').pathname
  const file = pathname === '/genova/tutorial' ? 'index.html' : pathname.slice('/genova/'.length)
  const path = fileURLToPath(new URL('../dist/' + file, import.meta.url))
  if (!pathname.startsWith('/genova/') || req.method !== 'GET' || !/^(index\.html$|assets\/|vendor\/|static\/|favicon|genova-|logo|images\/|fonts\/)/.test(file)
    || !existsSync(path) || req.headers.authorization || req.headers['x-guest-code']) {
    denied.push([req.method, pathname])
    res.writeHead(403).end()
    return
  }
  served.push(file)
  res.writeHead(200, { 'Content-Type': types[extname(file)] || 'application/octet-stream', 'Cache-Control': 'no-store' })
  createReadStream(path).pipe(res)
})
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
const base = 'http://127.0.0.1:' + server.address().port + '/genova/'
const out = process.env.V2_OUT || '.'
const browser = await chromium.launch({ headless: true, args: ['--enable-unsafe-swiftshader'] })
const ctx = await browser.newContext({ locale: 'zh-CN', viewport: { width: 1440, height: 900 }, serviceWorkers: 'block', acceptDownloads: true })
const traffic = [], errors = []
const page = await ctx.newPage()
page.setDefaultTimeout(18000)
page.on('pageerror', e => { errors.push(e.message); console.error(e.stack?.slice(0, 500)) })
page.on('console', msg => {
  if (msg.type() === 'error' || msg.text().includes('[tutorial]')) console.log('browser', msg.text().slice(0, 300))
})
async function screenshot(name) {
  if (!process.env.V2_SCREENSHOTS) return
  await page.screenshot({ path: out + '/' + name + '.png', timeout: 8000 })
}
const active = () => page.locator('[data-tour-header]').getAttribute('data-current-step')
const tip = page.locator('[data-tour-tip]')
try {
  await ctx.routeWebSocket('**/*', ws => { traffic.push(ws.url()) })
  await ctx.route('**/*', async route => {
    const req = route.request()
    const rel = req.url().startsWith(base) ? new URL(req.url()).pathname.slice('/genova/'.length) : ''
    const file = rel === 'tutorial' ? 'index.html' : rel
    if (req.method() !== 'GET' || !/^(index\.html$|assets\/|vendor\/|static\/|favicon|genova-logo|logo|images\/|fonts\/)/.test(file)) {
      traffic.push(req.method() + ' ' + req.url())
      return route.abort()
    }
    return route.continue()
  })
  await ctx.addInitScript(() => {
    if (window !== window.top) return
    const local = window.localStorage
    const session = window.sessionStorage
    if (!local.getItem('cs_user_info')) {
      local.setItem('cs_user_info', '{"id":"private-user"}')
      local.setItem('cs_bearer_token', 'private-token')
      session.setItem('genova:job-submission:private-user:demo', '{"draft":1}')
    }
    window.readOriginal = () => [local.getItem('cs_user_info'), local.getItem('cs_bearer_token'), session.getItem('genova:job-submission:private-user:demo')]
  })
  await page.goto(base + 'tutorial?lang=zh-CN&job_id=foreign')
  const start = page.locator('[data-tour-start]')
  await start.waitFor()
  assert.equal(await active(), 'welcome')
  assert.equal(await page.locator('[data-tour-header]').getAttribute('data-total'), '21')
  assert.match(await page.locator('[data-tour-welcome]').innerText(), /SurfGen[\s\S]*TarPass[\s\S]*DELETE[\s\S]*3–5/)
  await screenshot('welcome')
  await start.click()
  await tip.waitFor()
  const initial = await active()
  assert.ok(initial.startsWith('protein-'))
  assert.ok(await page.locator('.workbench main').count())
  await page.locator('[data-tour-tip][data-anchor]').waitFor()
  assert.equal(await page.evaluate(() => localStorage.getItem('cs_bearer_token')), null)
  await page.locator('[data-pause]').click()
  await page.reload()
  await page.locator('[data-resume]').click()
  await tip.waitFor()
  assert.equal(await active(), initial)
  await page.locator('[data-tour-menu]').click()
  await page.locator('[data-restart]').click()
  await start.click()
  await page.locator('[data-tour-tip][data-anchor]').waitFor()
  assert.match(await tip.innerText(), /2VT4/)
  await page.locator('[data-pause]').click()
  await page.locator('[data-resume]').click()
  await page.locator('[data-tour-tip][data-anchor=protein-open]').waitFor()
  await testProtein(page)
  await testGeneration(page)
  await testTarpass(page)
  await testDelete(page)
  const summary = page.locator('[data-tour-summary]')
  await summary.waitFor()
  assert.equal(await summary.locator('figure').count(), 3)
  const text = await summary.innerText()
  for (const group of ['—CH₃', '—CH₂NH₂', '—CH₂CH₃']) assert.ok(text.includes(group))
  assert.doesNotMatch(text, /PAINS|Vina|复评/)
  await summary.locator('.molecule-viewer svg').last().waitFor()
  await screenshot('summary')
  await summary.locator('[data-tour-spatial]').click()
  await summary.locator('[data-overlay-ready=true] canvas:visible').first().waitFor()
  await summary.locator('select').first().selectOption('1')
  await summary.locator('[data-overlay-ready=true]').waitFor()
  await summary.locator('[data-tour-spatial]').click()
  await summary.locator('figure').last().waitFor()
  await summary.getByRole('button', { name: '回顾教程' }).click()
  await page.locator('[data-chapter=protein]').waitFor()
  assert.equal(await page.locator('[data-chapter]').count(), 4)
  assert.equal(await active(), 'summary')
  await page.locator('[data-restart]').click()
  await start.click()
  await page.locator('[data-current-step="protein-open"]').waitFor()
  await page.locator('[data-tour="protein-open"]').waitFor()
  await page.locator('[data-tour-chapter=evaluate]').click()
  await page.locator('[data-current-step=tp-pre]').waitFor()
  const rules = page.locator('.submit-panel .filter-remove')
  await rules.nth(2).click()
  await page.reload()
  await page.locator('.submit-panel .filter-remove').nth(1).waitFor()
  assert.equal(await rules.count(), 2)
  await page.locator('[data-tour=tp-submit]').click()
  await page.locator('[data-current-step=tp-filters]').waitFor()
  await tip.getByText(/222.*219/).waitFor()
  await page.reload()
  await tip.getByText(/222.*219/).waitFor()
  await page.locator('[data-tour-chapter=generate]').click()
  await page.locator('[data-tour-chapter=evaluate]').click()
  await page.locator('.submit-panel .filter-remove').nth(2).waitFor()
  await page.getByRole('button', { name: '清空预筛' }).click()
  await page.locator('[data-tour=tp-submit]').click()
  await tip.getByText(/262.*259/).waitFor()
  assert.deepEqual(await page.evaluate(() => window.readOriginal()), ['{"id":"private-user"}', 'private-token', '{"draft":1}'])
  assert.deepEqual(traffic, [])
  assert.deepEqual(denied, [])
  assert.ok(served.includes('static/file/standalone/index.html'))
  assert.ok(served.some(name => name.endsWith('.wasm')))
  assert.deepEqual(errors, [])
  console.log('PASS', await active(), 'No business requests, sockets or changes to the original credentials and draft.')
} catch (err) {
  console.error('traffic', traffic, 'errors', errors)
  console.error('state', await active().catch(() => ''), (await page.locator('body').innerText().catch(() => '')).slice(-740))
  await screenshot('failure').catch(() => {})
  throw err
} finally {
  await browser.close()
  server.close()
  writeFileSync(out + '/network.json', JSON.stringify({ served, denied, traffic, errors }, null, 2))
}
