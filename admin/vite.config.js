/// <reference types="vitest" />
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
export default defineConfig({
    plugins: [react()],
    server: { host: '0.0.0.0', port: 3001 },
    preview: { port: 3001 },
    build: { outDir: 'dist', sourcemap: true },
    test: { globals: true, environment: 'jsdom', setupFiles: './src/test-setup.ts', include: ['src/**/*.test.{ts,tsx}'], testTimeout: 15000 },
});
