import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

const distDir = path.resolve(process.cwd(), 'dist');

function readFileOrFail(relPath) {
  const fullPath = path.join(distDir, relPath);
  assert.ok(fs.existsSync(fullPath), `Missing required build artifact: dist/${relPath}`);
  return fs.readFileSync(fullPath);
}

// 1. Validate dist/index.html
const indexHtml = readFileOrFail('index.html').toString('utf8');
assert.match(
  indexHtml,
  /rel="manifest"[^>]*href="\/manifest\.webmanifest"/,
  'dist/index.html must reference /manifest.webmanifest'
);
assert.match(
  indexHtml,
  /<meta\s+name="color-scheme"\s+content="dark"/i,
  'dist/index.html must declare <meta name="color-scheme" content="dark">'
);
assert.match(
  indexHtml,
  /<meta\s+name="theme-color"\s+content="#0E0D0C"/i,
  'dist/index.html must declare <meta name="theme-color" content="#0E0D0C">'
);

// 2. Validate dist/manifest.webmanifest
const manifestRaw = readFileOrFail('manifest.webmanifest').toString('utf8');
const manifest = JSON.parse(manifestRaw);

assert.equal(manifest.display, 'standalone', 'manifest.display must be "standalone"');
assert.equal(manifest.background_color, '#0E0D0C', 'manifest.background_color must be #0E0D0C');
assert.equal(manifest.theme_color, '#0E0D0C', 'manifest.theme_color must be #0E0D0C');
assert.ok(Array.isArray(manifest.icons) && manifest.icons.length >= 3, 'manifest must define >= 3 icons');

const has192 = manifest.icons.some((i) => i.sizes === '192x192' && i.purpose === 'any');
const has512 = manifest.icons.some((i) => i.sizes === '512x512' && i.purpose === 'any');
const hasMaskable = manifest.icons.some((i) => i.sizes === '512x512' && i.purpose === 'maskable');
assert.ok(has192, 'manifest must include a 192x192 "any" icon');
assert.ok(has512, 'manifest must include a 512x512 "any" icon');
assert.ok(hasMaskable, 'manifest must include a 512x512 "maskable" icon');

// Verify genuine PNG binaries & IHDR dimensions in dist/icons/
const PNG_MAGIC = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
for (const icon of manifest.icons) {
  const iconRel = String(icon.src).replace(/^\//, '');
  const buf = readFileOrFail(iconRel);
  assert.ok(
    buf.subarray(0, 8).equals(PNG_MAGIC),
    `Icon dist/${iconRel} does not start with valid PNG magic bytes`
  );
  const width = buf.readUInt32BE(16);
  const height = buf.readUInt32BE(20);
  assert.equal(`${width}x${height}`, icon.sizes, `Icon dist/${iconRel} dimensions mismatch`);
}

// Verify Android Web Share Target v2 contract
const st = manifest.share_target;
assert.ok(st && typeof st === 'object', 'manifest must include share_target');
assert.equal(st.action, '/share-target', 'share_target.action must be /share-target');
assert.equal(st.method, 'POST', 'share_target.method must be POST');
assert.equal(st.enctype, 'multipart/form-data', 'share_target.enctype must be multipart/form-data');
assert.equal(st.params?.title, 'title');
assert.equal(st.params?.text, 'text');
assert.equal(st.params?.url, 'url');
assert.ok(Array.isArray(st.params?.files) && st.params.files.length >= 1, 'share_target.params.files must be non-empty');
assert.equal(st.params.files[0].name, 'media', 'share_target.params.files[0].name must be "media"');
assert.ok(
  st.params.files[0].accept.includes('image/*') &&
    st.params.files[0].accept.includes('video/*') &&
    st.params.files[0].accept.includes('audio/*') &&
    st.params.files[0].accept.includes('.mp4') &&
    st.params.files[0].accept.includes('.mp3'),
  'share_target.params.files[0].accept must include MIME wildcards and explicit extensions'
);

// 3. Validate dist/sw.js
const swCode = readFileOrFail('sw.js').toString('utf8');
assert.ok(swCode.length > 500, 'dist/sw.js must be non-empty');
assert.ok(!swCode.includes('self.__WB_MANIFEST'), 'dist/sw.js must not have unreplaced self.__WB_MANIFEST');
assert.ok(swCode.includes('revision'), 'dist/sw.js must contain injected Workbox precache revisions');
assert.ok(swCode.includes('/share-target'), 'dist/sw.js must include /share-target handler');
assert.ok(swCode.includes('/api/v1/ingest/share'), 'dist/sw.js must forward shares to /api/v1/ingest/share');
assert.ok(swCode.includes('303'), 'dist/sw.js must include HTTP 303 See Other redirect handling');

console.log('PWA build verification PASSED:');
console.log('  - dist/index.html: manifest link, color-scheme=dark, theme-color=#0E0D0C OK');
console.log(`  - dist/manifest.webmanifest: standalone, ${manifest.icons.length} valid PNG icons, Web Share Target v2 POST multipart OK`);
console.log(`  - dist/sw.js (${swCode.length} bytes): injected precache manifest + /share-target -> /api/v1/ingest/share (303) OK`);
