import type { Branding } from './types/site'

const HEX = /^#[0-9a-fA-F]{6}$/

/** Company brand colours are applied through CSS variables consumed by tailwind.config.cjs. */
export function applyBranding(branding: Branding, root: HTMLElement = document.documentElement): void {
  const primary = branding.primary_color && HEX.test(branding.primary_color) ? branding.primary_color : '#db2777'
  const secondary = branding.secondary_color && HEX.test(branding.secondary_color) ? branding.secondary_color : '#7c3aed'
  root.style.setProperty('--brand-primary', primary)
  root.style.setProperty('--brand-secondary', secondary)
}
