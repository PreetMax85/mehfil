import { clientsClaim } from 'workbox-core';
import { CacheableResponsePlugin } from 'workbox-cacheable-response';
import { ExpirationPlugin } from 'workbox-expiration';
import { cleanupOutdatedCaches, createHandlerBoundToURL, precacheAndRoute } from 'workbox-precaching';
import { NavigationRoute, registerRoute } from 'workbox-routing';
import { CacheFirst, StaleWhileRevalidate } from 'workbox-strategies';
import { handleShareTargetPost, isShareTargetPostRequest } from './lib/shareTargetHandler';

const sw = self as unknown as ServiceWorkerGlobalScope;

sw.skipWaiting();
clientsClaim();
cleanupOutdatedCaches();

// Register Android Web Share Target v2 POST handler BEFORE Workbox routes
sw.addEventListener('fetch', (event: FetchEvent) => {
  if (isShareTargetPostRequest(event.request)) {
    event.respondWith(handleShareTargetPost(event.request));
  }
});

// Literal `self.__WB_MANIFEST` required by vite-plugin-pwa injectManifest
precacheAndRoute(self.__WB_MANIFEST);

// SPA Navigation fallback (enables offline /share-target?status=offline_queued & Pocket Deck)
try {
  const navHandler = createHandlerBoundToURL('/index.html');
  registerRoute(
    new NavigationRoute(navHandler, {
      denylist: [/^\/api\//],
    })
  );
} catch {
  // Fallback safely if index.html is not in precache during dev
}

// Google Fonts CSS stylesheets
registerRoute(
  ({ url }) => url.origin === 'https://fonts.googleapis.com',
  new StaleWhileRevalidate({
    cacheName: 'mehfil-google-fonts-css',
  })
);

// Google Fonts binary font files (Devanagari + Noto Nastaliq Urdu + Plus Jakarta Sans + JetBrains Mono)
registerRoute(
  ({ url }) => url.origin === 'https://fonts.gstatic.com',
  new CacheFirst({
    cacheName: 'mehfil-google-fonts-webfonts',
    plugins: [
      new CacheableResponsePlugin({ statuses: [0, 200] }),
      new ExpirationPlugin({
        maxEntries: 30,
        maxAgeSeconds: 60 * 60 * 24 * 365,
      }),
    ],
  })
);

// Non-Range image thumbnails ONLY (NEVER cache HTTP 206 Range audio/video in SW Cache API)
registerRoute(
  ({ url, request }) =>
    url.pathname.startsWith('/api/v1/media/') &&
    request.destination === 'image' &&
    !request.headers.has('range'),
  new StaleWhileRevalidate({
    cacheName: 'mehfil-media-thumbs',
    plugins: [
      new CacheableResponsePlugin({ statuses: [200] }),
      new ExpirationPlugin({
        maxEntries: 150,
        maxAgeSeconds: 60 * 60 * 24 * 30,
      }),
    ],
  })
);
