// Full guided replay on a phone-sized viewport and in English with WebGL disabled.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { existsSync, writeFileSync } from 'node:fs'
const { chromium } = createRequire(import.meta.url)('playwright')
const base = 'https://tutorial.invalid/genova/'
const out = process.env.V2_OUT || '.'
async function verify(lang, width, height, noGl) {
  const name = lang.slice(0, 2) + '-' + width
  const browser = await chromium.launch({ headless: true, args: noGl ? ['--disable-webgl'] : ['--enable-unsafe-swiftshader'] })
  const ctx = await browser.newContext({ locale: lang, viewport: { width, height }, hasTouch: width < 600, isMobile: width < 600, serviceWorkers: 'block' })
  const traffic = [], errors = [], steps = [], hidden = []
  const page = await ctx.newPage()
  page.on('pageerror', e => { errors.push(e.message); console.error(e.stack?.slice(0, 400)) })
  page.on('console', msg => { if (msg.type() === 'error' || msg.text().includes('[tutorial]')) console.log(msg.text().slice(0, 140)) })
  page.setDefaultTimeout(13000)
  await ctx.routeWebSocket('**/*', ws => { traffic.push(ws.url()) })
  await ctx.route('**/*', async route => {
    const req = route.request()
    const rel = req.url().startsWith(base) ? new URL(req.url()).pathname.slice('/genova/'.length) : ''
    const file = rel === 'tutorial' ? 'index.html' : rel
    if (req.method() !== 'GET' || !/^(index\.html$|assets\/|vendor\/|static\/|favicon|genova-logo|genova-icon|logo|images\/|fonts\/)/.test(file)) {
      traffic.push(req.method() + ' ' + req.url())
      return route.abort()
    }
    const path = fileURLToPath(new URL('../dist/' + file, import.meta.url))
    if (!existsSync(path)) { traffic.push('missing ' + file); return route.abort() }
    return route.fulfill({ path })
  })

  const target = id => page.locator('[data-tour="' + id + '"]:visible').first()
  const tip = page.locator('[data-tour-tip]')
  const checkpoint = 'genova:tutorial:2vt4:v2'
  const current = () => page.locator('[data-current-step]').getAttribute('data-current-step')
  const wait = id => page.locator('[data-current-step="' + id + '"]').waitFor()
  const menu = page.locator('[data-tour-menu]')
  try {
    await page.goto(base + 'tutorial?lang=' + lang)
    await wait('welcome')
    await page.locator('[data-tour-start]').click()
    await wait('protein-open')
    assert.equal(await page.locator('html').getAttribute('lang'), lang)
    if (width < 600) {
      for (const viewport of [{ width: 320, height: 640 }, { width: 740, height: 360 }, { width, height }]) {
        await page.setViewportSize(viewport)
        await page.waitForFunction(() => {
          const tip = document.querySelector('[data-tour-tip]')?.getBoundingClientRect()
          return tip && tip.y >= 0 && tip.bottom <= innerHeight + 1 && tip.height > 60 && tip.right <= innerWidth + 1
        })
      }
    }
    await menu.click()
    await page.locator('[data-chapter=generate]').click()
    await wait('sg-submit')
    await target('sg-count').waitFor()
    await tip.getByRole('status').waitFor()
    await page.reload()
    await wait('sg-submit')
    await menu.click()
    await page.locator('[data-restart]').click()
    await page.locator('[data-tour-start]').click()
    await wait('protein-open')
    const started = Date.now()
    const aliases = { 'protein-builtin': 'protein-examples', 'protein-ligand-builtin': 'protein-examples', 'tp-qed': 'tp-add', 'tp-pre': 'tp-submit' }
    const tasks = new Set()
    for (let i = 0; i < 52; i++) {
      const id = await current()
      steps.push(id)
      tasks.add(await page.locator('[data-current-step]').getAttribute('data-task'))
      console.log(name, id)
      if (id === 'summary') break
      assert.notEqual(id, 'delete-dashboard')
      if (id === 'sg-dashboard') {
        await page.locator('[data-tour-tip][data-anchor=task-notifications]').waitFor()
        await target('task-notifications').click()
        await page.locator('[data-replay=running]').waitFor()
        await page.locator('[data-replay=completed]').waitFor()
        await page.locator('[data-tour-tip][data-anchor="' + id + '"]').waitFor()
        const notification = await target(id).boundingBox()
        const guidance = await tip.boundingBox()
        assert.ok(notification && guidance)
        assert.ok(guidance.y >= notification.y + notification.height || guidance.y + guidance.height <= notification.y
          || guidance.x + guidance.width <= notification.x || guidance.x >= notification.x + notification.width)
        await target(id).click()
        await wait(id.replace('dashboard', 'results'))
        continue
      }
      await page.locator('[data-tour-tip][data-anchor]').waitFor()
      const button = target(aliases[id] || id)
      await button.waitFor()
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
      const rect = await tip.boundingBox()
      const control = await button.evaluate(el => {
        const node = el.matches('details') ? el.querySelector('summary') : el
        return node.getBoundingClientRect().toJSON()
      })
      if (rect && rect.x < control.right && rect.x + rect.width > control.x && rect.y < control.bottom && rect.y + rect.height > control.y)
        hidden.push({ id, control, rect })
      if (!rect || rect.height < 62 || rect.x < -1 || rect.y < -1 || rect.x + rect.width > width + 2 || rect.y + rect.height > height + 2) hidden.push({ id, rect })
      if (id === 'tp-sort') {
        const header = await button.evaluate(el => el.closest('th').getBoundingClientRect().height)
        assert.ok(header <= 112, 'Sort header should fit on a few lines, actual ' + header)
      }
      if (id === 'tp-pick') {
        await page.reload()
        await wait('tp-pick')
        await button.waitFor()
        assert.match(await page.locator('.tarpass-result-content tbody tr').first().innerText(), /m00000025/)
      }
      switch (id) {
        case 'delete-results':
          assert.equal(steps.at(-2), 'delete-submit')
          const second = await page.locator('.workbench-table-area tbody tr').nth(1).getByRole('button', { name: /三维结构|3D structure/i }).boundingBox()
          assert.ok(rect && second && (rect.y >= second.y + second.height || rect.y + rect.height <= second.y
            || rect.x + rect.width <= second.x || rect.x >= second.x + second.width), 'Keep both pose controls accessible')
          await button.click()
          if (noGl) await page.locator('[data-tour-flat-view] figure svg').first().waitFor()
          else await page.locator('[role=dialog] [aria-busy=false] canvas:visible').first().waitFor()
          await page.keyboard.press('Escape')
          await page.locator('[data-tour-tip][data-anchor=delete-results]').waitFor()
          await tip.locator('button').last().click()
          break
        case 'delete-fragment':
          await tip.locator('button').last().click()
          break
        case 'tp-qed':
          await button.click()
          await target('tp-qed-value').fill('0.8')
          await target('tp-apply').click()
          break
        case 'tp-docked': await button.selectOption('docked'); break
        case 'delete-count': await button.getByRole('button', { name: '100', exact: true }).click(); break
        default: await button.click()
      }
      await page.waitForFunction(id => document.querySelector('[data-current-step]')?.getAttribute('data-current-step') !== id, id, { timeout: 18000 })
    }
    assert.equal(steps.at(-1), 'summary')
    assert.equal(tasks.size, 21)
    assert.equal(steps.length, new Set(steps).size)
    const summary = page.locator('[data-tour-summary]')
    await summary.waitFor()
    await page.waitForFunction(() => document.querySelectorAll('[data-tour-summary] .molecule-viewer svg').length === 3)
    assert.doesNotMatch(await summary.innerText(), /·/)
    if (noGl) {
      await summary.locator('[data-tour-spatial]').click()
      await summary.getByRole('status').waitFor()
      assert.equal(await summary.locator('figure').count(), 3)
    }
    console.log(name, 'replay ms', Date.now() - started)
    assert.equal(await summary.locator('figure').first().isVisible(), true)
    assert.deepEqual(traffic, [])
    assert.deepEqual(errors, [])
    assert.deepEqual(hidden, [])
    const saved = JSON.parse((await ctx.storageState()).origins[0].localStorage.find(item => item.name === checkpoint).value)
    assert.deepEqual(saved.completed, ['protein','generate','evaluate','delete'])
    await page.reload()
    await summary.waitFor()
    // A directly navigated tab can only show the exit screen. The opener case is tested in v2normal.
    await summary.getByText(/结束教程|Finish tutorial/).click()
    await page.getByText(/可关闭此标签页|You can close this tab/).waitFor()
    console.log('PASS', name, 'no WebGL', noGl)
  } catch (e) {
    console.log(name, 'traffic', traffic, 'errors', errors, 'layout', hidden)
    if (!page.isClosed()) {
      console.log('state', await current(), (await page.locator('body').innerText()).slice(-520))
    }
    throw e
  } finally {
    writeFileSync(out + '/' + name + '.json', JSON.stringify({ traffic, errors, steps, hidden }))
    await browser.close()
  }
}
const results = await Promise.allSettled([verify('zh-CN', 390, 844, false), verify('en-US', 1280, 800, true)])
for (const result of results) if (result.status === 'rejected') { console.error(result.reason); process.exitCode = 1 }
