import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';

const outDir = path.resolve(process.cwd(), 'public/icons');
fs.mkdirSync(outDir, { recursive: true });

// CRC32 table for valid PNG chunks
const crcTable = new Uint32Array(256);
for (let n = 0; n < 256; n++) {
  let c = n;
  for (let k = 0; k < 8; k++) {
    c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  }
  crcTable[n] = c >>> 0;
}

function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) {
    c = crcTable[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  }
  return (c ^ 0xffffffff) >>> 0;
}

function pngChunk(type, data) {
  const typeBuf = Buffer.from(type, 'ascii');
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length, 0);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(Buffer.concat([typeBuf, data])), 0);
  return Buffer.concat([len, typeBuf, data, crc]);
}

function encodePng(width, height, rgba) {
  const sig = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // RGBA
  ihdr[10] = 0;
  ihdr[11] = 0;
  ihdr[12] = 0;

  const stride = width * 4;
  const raw = Buffer.alloc((stride + 1) * height);
  for (let y = 0; y < height; y++) {
    raw[y * (stride + 1)] = 0; // filter None
    rgba.copy(raw, y * (stride + 1) + 1, y * stride, (y + 1) * stride);
  }
  const idat = zlib.deflateSync(raw, { level: 9 });
  return Buffer.concat([
    sig,
    pngChunk('IHDR', ihdr),
    pngChunk('IDAT', idat),
    pngChunk('IEND', Buffer.alloc(0)),
  ]);
}

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function distSeg(px, py, ax, ay, bx, by) {
  const vx = bx - ax;
  const vy = by - ay;
  const t = clamp(((px - ax) * vx + (py - ay) * vy) / (vx * vx + vy * vy || 1), 0, 1);
  return Math.hypot(px - (ax + t * vx), py - (ay + t * vy));
}

function blend(dst, idx, r, g, b, a) {
  const alpha = clamp(a, 0, 1);
  dst[idx] = Math.round(dst[idx] * (1 - alpha) + r * alpha);
  dst[idx + 1] = Math.round(dst[idx + 1] * (1 - alpha) + g * alpha);
  dst[idx + 2] = Math.round(dst[idx + 2] * (1 - alpha) + b * alpha);
  dst[idx + 3] = 255;
}

function renderMehfilIcon(size, { maskable }) {
  const rgba = Buffer.alloc(size * size * 4);
  const scale = maskable ? 0.62 : 0.78;
  const cx = size / 2;
  const cy = size / 2;
  const unit = (size * scale) / 2;

  // Base warm obsidian #0E0D0C
  for (let i = 0; i < size * size; i++) {
    rgba[i * 4] = 0x0e;
    rgba[i * 4 + 1] = 0x0d;
    rgba[i * 4 + 2] = 0x0c;
    rgba[i * 4 + 3] = 255;
  }

  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const idx = (y * size + x) * 4;
      const nx = (x + 0.5 - cx) / unit;
      const ny = (y + 0.5 - cy) / unit;
      const r = Math.hypot(nx, ny);

      // Subtle warm amber lantern glow behind emblem
      if (r < 1.25) {
        const glow = Math.pow(Math.max(0, 1 - r / 1.25), 2.2) * 0.24;
        blend(rgba, idx, 0xf5, 0x9e, 0x0b, glow);
      }

      // Outer lantern arch ring
      const ringDist = Math.abs(r - 0.92);
      const ringWidth = 0.045;
      if (ringDist < ringWidth + 0.02) {
        const aa = clamp((ringWidth + 0.02 - ringDist) / 0.02, 0, 1);
        blend(rgba, idx, 0xf5, 0x9e, 0x0b, aa * 0.42);
      }

      // Top lantern finial spark above M
      const sparkR = Math.hypot(nx, ny + 0.62);
      if (sparkR < 0.14) {
        const aa = clamp((0.14 - sparkR) / 0.03, 0, 1);
        blend(rgba, idx, 0xfb, 0xbf, 0x24, aa);
      }

      // Geometric Mehfil "M" strokes in saffron amber #F59E0B
      const stroke = 0.115;
      const d1 = distSeg(nx, ny, -0.52, 0.48, -0.52, -0.34);
      const d2 = distSeg(nx, ny, -0.52, -0.34, 0.0, 0.16);
      const d3 = distSeg(nx, ny, 0.0, 0.16, 0.52, -0.34);
      const d4 = distSeg(nx, ny, 0.52, -0.34, 0.52, 0.48);
      const dm = Math.min(d1, d2, d3, d4);
      if (dm < stroke + 0.025) {
        const aa = clamp((stroke + 0.025 - dm) / 0.025, 0, 1);
        blend(rgba, idx, 0xf5, 0x9e, 0x0b, aa);
      }
    }
  }
  return encodePng(size, size, rgba);
}

fs.writeFileSync(path.join(outDir, 'icon-192.png'), renderMehfilIcon(192, { maskable: false }));
fs.writeFileSync(path.join(outDir, 'icon-512.png'), renderMehfilIcon(512, { maskable: false }));
fs.writeFileSync(path.join(outDir, 'icon-maskable-512.png'), renderMehfilIcon(512, { maskable: true }));
console.log('Generated valid Mehfil PNG icons in', outDir);
