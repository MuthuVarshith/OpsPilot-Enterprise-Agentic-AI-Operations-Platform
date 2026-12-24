// Records the demo in a real browser against a running OpsPilot and writes docs/demo.mp4 and docs/demo.gif.
// Needs ffmpeg and the frontend's dev dependencies. Run from the repository root:
//   node scripts/record_demo.mjs            (OPSPILOT_URL, CHROME_PATH and SEED_PASSWORD are optional)
import { execFileSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const { chromium } = createRequire(new URL('../frontend/package.json', import.meta.url))('@playwright/test')
const URL_ = process.env.OPSPILOT_URL ?? 'http://localhost:8080'
const SIZE = { width: 1280, height: 720 }
const work = mkdtempSync(join(tmpdir(), 'opspilot-demo-'))
const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH })
const wait = (ms) => new Promise((r) => setTimeout(r, ms))
const scenes = []
let scene = null
let llm = null // which model answers, as the server reports it

// The browser's own pointer is not part of a recording, so a dot follows the real mouse events.
const pointer = () => addEventListener('DOMContentLoaded', () => {
  const dot = document.createElement('div')
  dot.style.cssText = 'position:fixed;z-index:9999;width:22px;height:22px;margin:-11px;border-radius:50%;background:#c2701c88;border:2px solid #c2701c;pointer-events:none;left:-50px;transition:transform .15s'
  document.documentElement.append(dot)
  addEventListener('mousemove', (e) => { dot.style.left = `${e.clientX}px`; dot.style.top = `${e.clientY}px` }, true)
  addEventListener('mousedown', () => { dot.style.transform = 'scale(1.7)' }, true)
  addEventListener('mouseup', () => { dot.style.transform = '' }, true)
})

async function signIn(person) {
  const context = await browser.newContext({ viewport: SIZE })
  await context.addInitScript(pointer)
  const page = await context.newPage()
  page.on('response', async (r) => {
    if (r.url().endsWith('/api/v1/system') && r.ok()) llm = (await r.json().catch(() => null))?.llm ?? llm
  })
  await page.goto(URL_)
  await page.getByLabel('Email').fill(`${person}@opspilot.example`)
  await page.getByLabel('Password').fill(process.env.SEED_PASSWORD ?? 'opspilot-demo')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.getByRole('heading', { name: 'Demo scenarios' }).waitFor()
  await page.waitForLoadState('networkidle')
  return page
}

/** One captioned part of the film. A wait longer than `fit` seconds is sped up to fit, and the caption then says so. */
async function film(page, caption, action, { fit = Infinity, gif = false } = {}) {
  scene = { caption, speed: 1, gif, frames: [] }
  scenes.push(scene)
  const current = scene
  const cdp = await page.context().newCDPSession(page)
  cdp.on('Page.screencastFrame', ({ data, metadata, sessionId }) => {
    const file = join(work, `s${scenes.indexOf(current)}-${String(current.frames.length).padStart(5, '0')}.jpg`)
    writeFileSync(file, Buffer.from(data, 'base64'))
    current.frames.push({ file, at: metadata.timestamp })
    cdp.send('Page.screencastFrameAck', { sessionId }).catch(() => {})
  })
  await page.bringToFront()
  await cdp.send('Page.startScreencast', { format: 'jpeg', quality: 92 })
  await wait(300)
  const began = Date.now() / 1000
  await action()
  current.end = Date.now() / 1000
  if (current.end - began > fit) {
    current.speed = Math.ceil((current.end - began) / fit)
    current.caption += ` Shown at ${current.speed} times the speed.`
  }
  await cdp.send('Page.stopScreencast')
  await cdp.detach()
}

async function click(page, target) {
  await target.scrollIntoViewIfNeeded()
  const box = await target.boundingBox()
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 18 })
  await wait(350)
  await target.click()
}

async function show(page, target, ms) {
  await target.evaluate((el) => window.scrollTo({ top: el.getBoundingClientRect().top + scrollY - 20, behavior: 'smooth' }))
  await wait(ms)
}

const needsApproval = (page) => page.getByRole('heading', { name: 'A person has to approve this fix' }).waitFor({ timeout: 400_000 })
const recovered = (page) => page.getByRole('heading', { name: 'The service recovered' }).waitFor({ timeout: 300_000 })
const section = (page, name) => page.getByRole('region', { name, exact: true })

const operator = await signIn('operator')
const approver = await signIn('approver')

await film(operator, 'Omar starts a demo incident: a release leaks database connections until orders fail with HTTP 500.', async () => {
  await show(operator, section(operator, 'Demo scenarios'), 1800)
  await click(operator, operator.getByRole('button', { name: /Start scenario: Orders/ }))
  await operator.getByRole('group', { name: 'Timeline of steps and tool calls' }).waitFor()
  await wait(1200)
}, { gif: true })
await film(operator, 'Seven agents share the work: logs, metrics and past incidents are read at the same time.', async () => {
  await needsApproval(operator)
}, { fit: 14, gif: true })
await film(operator, 'The agents worked through it. Each mark is a tool call, and selecting one shows its real result.', async () => {
  await show(operator, operator.getByRole('group', { name: 'Timeline of steps and tool calls' }), 1500)
  await click(operator, operator.getByRole('button', { name: /^T\d+, query metrics/i }).first())
  await wait(500)
  await show(operator, operator.getByRole('article', { name: /^Result T/ }), 4000)
}, { gif: true })
await film(operator, 'Possible causes are ranked, with evidence for and against. Each quote is checked against the tool result.', async () => {
  await show(operator, section(operator, 'Possible causes'), 4200)
  await show(operator, section(operator, 'Evidence'), 3500)
})
await film(operator, 'The fix needs a second person. Omar started this investigation, so Omar cannot approve it.', async () => {
  await operator.evaluate(() => scrollTo({ top: 0, behavior: 'smooth' }))
  await wait(3800)
}, { gif: true })
await film(approver, 'Ana sees the exact change, the expected result and the risk, and approves it.', async () => {
  await click(approver, approver.getByRole('link', { name: /^Approvals/ }))
  await approver.getByRole('button', { name: 'Approve and run' }).waitFor()
  await wait(3000)
  await click(approver, approver.getByRole('button', { name: 'Approve and run' }))
  await wait(1200)
}, { gif: true })
await film(operator, 'Omar\u2019s page follows live: the approved fix runs, then the service is measured again.', async () => {
  await operator.evaluate(() => scrollTo(0, 0))
  await recovered(operator)
}, { fit: 9, gif: true })
await film(operator, 'Recovery is measured, not claimed: error rate, latency and connections before and after the fix.', async () => {
  await show(operator, section(operator, 'Result of the fix'), 5000)
}, { gif: true })
await film(operator, 'The report separates facts, hypotheses and the confirmed outcome.', async () => {
  await click(operator, operator.getByRole('button', { name: 'Read the report' }))
  await wait(3000)
  await operator.getByRole('dialog').evaluate((el) => el.scrollBy({ top: 600, behavior: 'smooth' }))
  await wait(3000)
  await operator.keyboard.press('Escape')
})

for (const [name, start] of [
  ['Second incident: sign-in fails after a key change. The agents trace it to a key cache that lives far too long.', /Start scenario: Users/],
  ['Third incident: the catalogue is slow. Traffic tripled while autoscaling was off.', /Start scenario: Catalogue/],
]) {
  await film(operator, name, async () => {
    await operator.goto(URL_)
    await show(operator, section(operator, 'Demo scenarios'), 900)
    await click(operator, operator.getByRole('button', { name: start }))
    await operator.getByRole('group', { name: 'Timeline of steps and tool calls' }).waitFor()
  })
  await film(operator, 'The agents investigate.', () => needsApproval(operator), { fit: 8 })
  await film(operator, 'The likely cause and the evidence behind it.', async () => {
    await show(operator, section(operator, 'Possible causes'), 3500)
  })
  await approver.goto(`${URL_}/approvals`)
  await approver.getByRole('button', { name: 'Approve and run' }).click()
  await recovered(operator)
  await film(operator, 'Approved by Ana and checked again: the service recovered.', async () => {
    await show(operator, section(operator, 'Result of the fix'), 3800)
  })
}
const primary = llm?.providers.find((p) => p.role === 'primary')
if (!primary) throw new Error('The server did not say which model it uses')
const ai = primary.mocked ? 'the AI is a labelled rule engine' : `the main AI model is ${primary.model}`
await film(operator, `All three are resolved. In this demo the services are simulated and ${ai}.`, async () => {
  await click(operator, operator.getByRole('link', { name: 'Incidents', exact: true }))
  await wait(4000)
})
await film(operator, 'Every action, by a person or an agent, is in an audit log that cannot be edited.', async () => {
  await click(operator, operator.getByRole('link', { name: 'Audit log' }))
  await wait(3500)
})

// Captions are drawn under the picture, so they never cover the application.
const cards = await (await browser.newContext({ viewport: { width: SIZE.width, height: 64 } })).newPage()
const clips = []
for (const [i, s] of scenes.entries()) {
  await cards.setContent(`<body style="margin:0;height:64px;display:flex;align-items:center;padding:0 28px;background:#12211f;color:#fff;font:500 21px system-ui,sans-serif">${s.caption}</body>`)
  await cards.screenshot({ path: join(work, `c${i}.png`) })
  const list = s.frames.map((f, n) => `file '${f.file}'\nduration ${Math.max(0.01, ((s.frames[n + 1]?.at ?? s.end) - f.at) / s.speed).toFixed(3)}`)
  list.push(`file '${s.frames.at(-1).file}'`)
  writeFileSync(join(work, `l${i}.txt`), list.join('\n'))
  const clip = join(work, `clip${i}.mp4`)
  execFileSync('ffmpeg', ['-y', '-v', 'error', '-f', 'concat', '-safe', '0', '-i', join(work, `l${i}.txt`), '-loop', '1', '-i', join(work, `c${i}.png`),
    '-filter_complex', `[0]scale=${SIZE.width}:${SIZE.height},fps=25,format=yuv420p[a];[1]fps=25,format=yuv420p[b];[a][b]vstack=shortest=1`,
    '-c:v', 'libx264', '-crf', '21', '-preset', 'medium', clip])
  clips.push(clip)
}
await browser.close()

mkdirSync('docs', { recursive: true })
const join_ = (name, chosen) => {
  writeFileSync(join(work, name), chosen.map((c) => `file '${c}'`).join('\n'))
  return ['-y', '-v', 'error', '-f', 'concat', '-safe', '0', '-i', join(work, name)]
}
execFileSync('ffmpeg', [...join_('all.txt', clips), '-c', 'copy', '-movflags', '+faststart', 'docs/demo.mp4'])
execFileSync('ffmpeg', [...join_('gif.txt', clips.filter((_, i) => scenes[i].gif)),
  '-vf', 'fps=6,scale=900:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=256:stats_mode=full[p];[b][p]paletteuse=dither=none:diff_mode=rectangle', 'docs/demo.gif'])
console.log(`${scenes.length} scenes, frames in ${work}`)
