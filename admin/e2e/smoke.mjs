// UI smoke test against a REAL stack: core API + worker + bot-service (+ fake Meta Graph), seeded with
// `python -m app.seed`. Screenshots are written to e2e/screenshots/. See admin/README.md.
//   ADMIN_URL=http://localhost:3001 BOT_URL=http://localhost:8000 WA_APP_SECRET=... node e2e/smoke.mjs
import crypto from 'node:crypto'
import { ADMIN, clickText, fill, launch, login, select, shot, waitText } from './browser.mjs'

const BOT = process.env.BOT_URL ?? 'http://localhost:8000'
const APP_SECRET = process.env.WA_APP_SECRET ?? 'ui-app-secret'
const PASSWORD = process.env.SEED_PASSWORD ?? 'cambiame-123'
const CUSTOMER = `569${String(Date.now()).slice(-8)}` // fresh WhatsApp user per run

async function whatsapp(message) {
  const body = JSON.stringify({ entry: [{ changes: [{ field: 'messages', value: {
    metadata: { phone_number_id: 'PN-BELLA' }, contacts: [{ profile: { name: 'María' }, wa_id: CUSTOMER }],
    messages: [{ from: CUSTOMER, id: `wamid.${crypto.randomUUID()}`, timestamp: '1', ...message }] } }] }] })
  const sig = 'sha256=' + crypto.createHmac('sha256', APP_SECRET).update(body).digest('hex')
  const r = await fetch(`${BOT}/webhooks/whatsapp`, { method: 'POST', body, headers: { 'Content-Type': 'application/json', 'X-Hub-Signature-256': sig } })
  if (!r.ok) throw new Error(`webhook ${r.status}`)
  await new Promise((res) => setTimeout(res, 1500))
}

function nextMonday() {
  const d = new Date()
  d.setDate(d.getDate() + ((8 - d.getDay()) % 7 || 7))
  return d.toISOString().slice(0, 10)
}

const browser = await launch()
const page = await browser.newPage()
const errors = []
page.on('pageerror', (e) => errors.push(e.message))

console.log('1) Owner: dashboard')
await login(page, 'admin@bella.example', PASSWORD)
await waitText(page, 'Próximas reservas')
await shot(page, '01-dashboard')

console.log('2) Agenda: create a booking from real availability')
await page.goto(`${ADMIN}/agenda`, { waitUntil: 'networkidle0' })
await waitText(page, 'Carla Muñoz')
await page.evaluate((day) => {
  const input = document.querySelector('input[type=date]')
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, day)
  input.dispatchEvent(new Event('input', { bubbles: true }))
}, nextMonday())
await clickText(page, '+ Nueva reserva')
await select(page, 'Servicio', 'Masaje Relajante 60 min', '[role=dialog]')
await page.waitForSelector('[role=group][aria-label="Horarios disponibles"] button', { timeout: 15000 })
const picked = await page.evaluate(() => {
  const btn = [...document.querySelectorAll('[role=group] button')].at(-1)
  btn.click()
  return btn.textContent
})
await fill(page, 'Nombre', 'Valentina Rojas', '[role=dialog]')
await fill(page, 'Email (confirmación)', 'valentina@example.com', '[role=dialog]')
await shot(page, '02-new-booking')
await clickText(page, 'Crear reserva')
await waitText(page, 'Reserva creada')
console.log('   booked', picked)
await shot(page, '03-agenda')

console.log('3) Team editor')
await page.goto(`${ADMIN}/staff`, { waitUntil: 'networkidle0' })
await waitText(page, 'Daniela Rojas')
await page.evaluate(() => [...document.querySelectorAll('section')].find((s) => s.textContent.includes('Daniela Rojas')).querySelector('button').click())
await waitText(page, 'Servicios que realiza')
await shot(page, '04-professional-editor')
await page.keyboard.press('Escape')

if (process.env.SCANNED_PDF) {
  console.log('4) Knowledge base: scanned PDF (OCR) + consistency check')
  await page.goto(`${ADMIN}/knowledge`, { waitUntil: 'networkidle0' })
  const input = await page.waitForSelector('input[type=file][aria-label="Archivo"]')
  await input.uploadFile(process.env.SCANNED_PDF)
  await fill(page, 'Título', `Ficha escaneada ${Date.now()}`)
  await clickText(page, 'Subir')
  const outcome = await page.waitForFunction(() => {
    const t = document.body.innerText
    return t.includes('Documento subido') ? 'uploaded' : t.includes('ya fue cargado') ? 'duplicate' : null
  }, { timeout: 15000 })
  const result = await outcome.jsonValue()
  console.log(`   upload: ${result}${result === 'duplicate' ? ' (same file already indexed in this database)' : ''}`)
  await waitText(page, 'Indexado', 90000)
  await clickText(page, 'Ver')
  await waitText(page, 'Fragmentos indexados')
  await shot(page, '05-knowledge-ocr')
  await page.keyboard.press('Escape')
}

console.log('5) WhatsApp channel + reminder template + test send')
await page.goto(`${ADMIN}/settings/channels`, { waitUntil: 'networkidle0' })
await fill(page, 'Phone number ID (Meta)', 'PN-BELLA')
await fill(page, 'Número público', '+56912345678')
await fill(page, 'Access token', 'EAAG-demo-token')
await page.evaluate(() => {
  for (const label of ['Habilitado', 'Enviar recordatorios por WhatsApp']) {
    const sw = document.querySelector(`button[role=switch][aria-label="${label}"]`)
    if (sw.getAttribute('aria-checked') !== 'true') sw.click()
  }
})
await page.evaluate(() => document.querySelector('button[type=submit]').click())
await waitText(page, 'WhatsApp guardado')
await fill(page, 'Enviar prueba a (WhatsApp)', '+56 9 1111 2222')
await clickText(page, 'Enviar prueba')
await waitText(page, 'Recordatorio de prueba enviado')
await shot(page, '06-settings-whatsapp')

console.log('6) Customer asks for a person on WhatsApp; staff replies from the panel')
await whatsapp({ type: 'text', text: { body: 'Hola!' } })
await whatsapp({ type: 'interactive', interactive: { type: 'button_reply', button_reply: { id: 'menu:human', title: 'Hablar con persona' } } })
await whatsapp({ type: 'text', text: { body: '¿Me pueden llamar por mi tinte?' } })
await page.goto(`${ADMIN}/handoffs`, { waitUntil: 'networkidle0' })
await page.evaluate((c) => [...document.querySelectorAll('li button')].find((b) => b.textContent.includes(c)).click(), CUSTOMER)
await waitText(page, '¿Me pueden llamar por mi tinte?')
await fill(page, 'Responder por el mismo canal', 'Hola María, soy Daniela. Te llamo en 5 minutos 💖')
await clickText(page, 'Enviar')
await waitText(page, 'Mensaje enviado')
await shot(page, '07-handoff')
await clickText(page, 'Cerrar y reactivar asistente')
await waitText(page, 'la asistente vuelve a responder')

console.log('7) Google Calendar OAuth start')
await page.goto(`${ADMIN}/settings/calendar`, { waitUntil: 'networkidle0' })
await page.setRequestInterception(true)
let googleUrl = null
const intercept = (req) => {
  if (req.url().startsWith('https://accounts.google.com')) { googleUrl = req.url(); req.abort() } else req.continue()
}
page.on('request', intercept)
await clickText(page, 'Conectar con Google')
await new Promise((r) => setTimeout(r, 2000))
page.off('request', intercept)
await page.setRequestInterception(false)
if (!googleUrl?.includes('access_type=offline')) throw new Error('OAuth redirect not issued')

console.log('8) Vacation block')
await page.goto(`${ADMIN}/schedule`, { waitUntil: 'networkidle0' })
await clickText(page, '+ Agregar')
await select(page, 'Sucursal', 'Providencia', '[role=dialog]')
await select(page, 'Profesional', 'Carla Muñoz', '[role=dialog]')
await fill(page, 'Motivo', 'Vacaciones', '[role=dialog]')
await page.evaluate(() => document.querySelector('[role=dialog] button[type=submit]').click())
await waitText(page, 'Guardado')
await shot(page, '08-schedule')

console.log('9) Branch manager and platform admin')
await login(page, 'lascondes@bella.example', PASSWORD)
await waitText(page, 'Encargada de sucursal')
const managerSeesSettings = await page.evaluate(() => document.body.innerText.includes('Configuración'))
if (managerSeesSettings) throw new Error('branch manager must not see settings')
await login(page, 'platform@ayudio.example', PASSWORD)
await waitText(page, 'Studio Nails')
await shot(page, '09-platform')

await browser.close()
if (errors.length) {
  console.error('Page errors:', errors)
  process.exit(1)
}
console.log('✅ UI smoke test passed')
