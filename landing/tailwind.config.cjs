/** Brand colours come from CSS variables set at runtime per company (see src/theme.ts). */
const shades = (v) => ({
  50: `color-mix(in srgb, var(${v}) 6%, white)`,
  100: `color-mix(in srgb, var(${v}) 12%, white)`,
  200: `color-mix(in srgb, var(${v}) 25%, white)`,
  300: `color-mix(in srgb, var(${v}) 45%, white)`,
  400: `color-mix(in srgb, var(${v}) 70%, white)`,
  500: `var(${v})`,
  600: `color-mix(in srgb, var(${v}) 90%, black)`,
  700: `color-mix(in srgb, var(${v}) 75%, black)`,
  800: `color-mix(in srgb, var(${v}) 60%, black)`,
  900: `color-mix(in srgb, var(${v}) 45%, black)`,
})

/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: { primary: shades('--brand-primary'), secondary: shades('--brand-secondary') },
      fontFamily: { sans: ['Inter', 'system-ui', 'sans-serif'] },
    },
  },
  plugins: [],
}
