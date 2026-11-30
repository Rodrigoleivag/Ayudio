// Shared browser helpers for the UI smoke test (puppeteer-core).
import puppeteer from 'puppeteer-core'

export async function launch() {
  let executablePath = process.env.CHROME_PATH
  let args = ['--no-sandbox']
  if (!executablePath) {
    const { default: chromium } = await import('@sparticuz/chromium')
    executablePath = await chromium.executablePath()
    args = chromium.args
  }
  return puppeteer.launch({ executablePath, args, headless: true, defaultViewport: { width: 1400, height: 900 } })
}

export const ADMIN = process.env.ADMIN_URL ?? 'http://localhost:3001'
export const OUT = process.env.SCREENSHOTS ?? new URL('./screenshots/', import.meta.url).pathname

export async function shot(page, name) {
  await new Promise((r) => setTimeout(r, 400))
  await page.screenshot({ path: `${OUT}${name}.png`, fullPage: true })
  console.log('📸', name)
}

export async function clickText(page, text, selector = 'button, a, [role=tab]') {
  const handle = await page.waitForFunction((sel, t) => [...document.querySelectorAll(sel)]
    .find((el) => el.textContent.trim() === t || el.getAttribute('aria-label') === t), { timeout: 10000 }, selector, text)
  await handle.asElement().click()
}

export async function fill(page, label, value, scope = 'body') {
  const id = await page.waitForFunction((lbl, sc) => {
    const root = document.querySelector(sc) ?? document
    const l = [...root.querySelectorAll('label')].find((x) => x.textContent.trim() === lbl)
    return l && l.htmlFor
  }, { timeout: 10000 }, label, scope)
  const sel = `[id="${await id.jsonValue()}"]`
  await page.$eval(sel, (el) => { el.value = '' })
  await page.type(sel, String(value))
}

export async function select(page, label, optionText, scope = 'body') {
  await page.waitForFunction((lbl, t, sc) => {
    const root = document.querySelector(sc) ?? document
    const l = [...root.querySelectorAll('label')].find((x) => x.textContent.trim() === lbl)
    const s = l && document.getElementById(l.htmlFor)
    return s && [...s.options].some((o) => o.textContent.includes(t))
  }, { timeout: 10000 }, label, optionText, scope)
  await page.evaluate((lbl, t, sc) => {
    const root = document.querySelector(sc) ?? document
    const l = [...root.querySelectorAll('label')].find((x) => x.textContent.trim() === lbl)
    const s = document.getElementById(l.htmlFor)
    const opt = [...s.options].find((o) => o.textContent.includes(t))
    const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set
    setter.call(s, opt.value)
    s.dispatchEvent(new Event('change', { bubbles: true }))
  }, label, optionText, scope)
}

export async function login(page, email, password) {
  await page.goto(ADMIN, { waitUntil: 'networkidle0' })
  await page.evaluate(() => localStorage.clear())
  await page.goto(ADMIN, { waitUntil: 'networkidle0' })
  await fill(page, 'Email', email)
  await fill(page, 'Contraseña', password)
  await clickText(page, 'Ingresar')
}

export async function waitText(page, text, timeout = 15000) {
  await page.waitForFunction((t) => document.body.innerText.includes(t), { timeout }, text)
}
