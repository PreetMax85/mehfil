import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { VitePWA, type ManifestOptions } from 'vite-plugin-pwa';

const isTest = Boolean(process.env.VITEST);

// Explicit Share Target v2 manifest configuration matching PROJECT.md §3
const pwaManifest: Partial<ManifestOptions> & Record<string, unknown> = {
  name: 'Mehfil — Personal Entertainment Vault',
  short_name: 'Mehfil',
  description: 'Private 5-second Android vault for memes, GIFs, Reels, shayaris, and tunes.',
  id: '/',
  start_url: '/?source=pwa',
  scope: '/',
  display: 'standalone',
  orientation: 'portrait-primary',
  background_color: '#0E0D0C',
  theme_color: '#0E0D0C',
  categories: ['entertainment', 'utilities'],
  icons: [
    { src: '/icons/icon-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
    { src: '/icons/icon-512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
    { src: '/icons/icon-maskable-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
  ],
  share_target: {
    action: '/share-target',
    method: 'POST',
    enctype: 'multipart/form-data',
    params: {
      title: 'title',
      text: 'text',
      url: 'url',
      files: [
        {
          name: 'media',
          accept: [
            'image/*',
            'video/*',
            'audio/*',
            '.jpg',
            '.jpeg',
            '.png',
            '.webp',
            '.gif',
            '.mp4',
            '.webm',
            '.mov',
            '.mp3',
            '.m4a',
            '.ogg',
            '.opus',
            '.wav',
          ],
        },
      ],
    },
  },
};

export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    ...(!isTest
      ? [
          VitePWA({
            strategies: 'injectManifest',
            srcDir: 'src',
            filename: 'sw.ts',
            registerType: 'autoUpdate',
            injectRegister: 'auto',
            manifestFilename: 'manifest.webmanifest',
            includeAssets: [
              'icons/icon-192.png',
              'icons/icon-512.png',
              'icons/icon-maskable-512.png',
              'icons/favicon.svg',
            ],
            manifest: pwaManifest,
            injectManifest: {
              globPatterns: ['**/*.{js,css,html,ico,png,svg,woff2,webmanifest}'],
            },
          }),
        ]
      : []),
  ],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/__tests__/setup.ts'],
    css: false,
    restoreMocks: true,
  },
});
