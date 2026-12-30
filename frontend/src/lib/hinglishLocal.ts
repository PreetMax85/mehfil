/**
 * Client-side mirror of PostgreSQL `normalize_hinglish(text)` + Urdu/Arabic Unicode canonicalization
 * and pg_trgm-style trigram word similarity for genuine offline Pocket Deck search.
 */

export function normalizeHinglish(input: string): string {
  if (!input) return '';

  // 1. NFC normalization
  let s = input.normalize('NFC');

  // 2. Urdu / Arabic Unicode canonicalization
  s = s
    .replace(/\u0643/g, '\u06A9') // Arabic kaf -> Urdu keheh (ك -> ک)
    .replace(/[\u064A\u0649]/g, '\u06CC') // Arabic yeh / alef maksura -> Urdu yeh (ي/ى -> ی)
    .replace(/[\u0647\u0629]/g, '\u06C1') // Arabic heh / teh marbuta -> Urdu heh goal (ه/ة -> ہ)
    .replace(/[\u0640\u064B-\u065F\u0670]/g, ''); // Strip tatweel & Arabic/Urdu harakat diacritics

  // 3. Lowercase
  s = s.toLowerCase();

  // 4. Strip punctuation while preserving letters, combining marks (Devanagari matras \p{M}), digits, whitespace
  s = s.replace(/[^\p{L}\p{M}\p{N}\s]+/gu, ' ');

  // 5. Hinglish vowel digraph folding (exact order)
  s = s
    .replace(/ee+/g, 'i')
    .replace(/oo+/g, 'u')
    .replace(/aa+/g, 'a')
    .replace(/aya/g, 'ai')
    .replace(/ay/g, 'ai')
    .replace(/ou/g, 'au');

  // 6. Phonetic consonant folding (exact order)
  s = s
    .replace(/ph/g, 'f')
    .replace(/kh/g, 'k')
    .replace(/gh/g, 'g')
    .replace(/([bdj])h/g, '$1')
    .replace(/q/g, 'k')
    .replace(/w/g, 'v')
    .replace(/z/g, 'j');

  // 7. Collapse repeated Latin characters
  s = s.replace(/([a-z])\1+/g, '$1');

  // 8. Collapse whitespace & trim
  return s.replace(/\s+/g, ' ').trim();
}

function buildTrigrams(word: string): Set<string> {
  const padded = `  ${word} `;
  const set = new Set<string>();
  for (let i = 0; i <= padded.length - 3; i++) {
    set.add(padded.slice(i, i + 3));
  }
  return set;
}

/**
 * Computes a pg_trgm-inspired word similarity score in [0, 1] between two normalized tokens.
 * Handles fat-finger typos like `shyaari` vs `shairi` and `intzaar` vs `intejar`.
 */
export function trigramWordSimilarity(a: string, b: string): number {
  if (!a || !b) return 0;
  if (a === b) return 1;
  if (b.includes(a)) return 0.92;
  if (a.length < 2 || b.length < 2) return 0;

  const trigramsA = buildTrigrams(a);
  const trigramsB = buildTrigrams(b);
  if (trigramsA.size === 0 || trigramsB.size === 0) return 0;

  let intersection = 0;
  for (const tg of trigramsA) {
    if (trigramsB.has(tg)) intersection++;
  }
  if (intersection === 0) return 0;

  const recall = intersection / trigramsA.size;
  const union = trigramsA.size + trigramsB.size - intersection;
  const jaccard = intersection / union;
  return 0.65 * recall + 0.35 * jaccard;
}

/**
 * Scores a raw query against a pre-normalized Pocket Deck document string.
 * Returns 0 when unmatched, 1 for browse mode or exact substring match, and (0.30, 0.99) for fuzzy token hits.
 */
export function scoreOfflineMatch(rawQuery: string, normalizedDoc: string): number {
  const normQ = normalizeHinglish(rawQuery);
  if (!normQ) return 1;
  if (!normalizedDoc) return 0;

  if (normalizedDoc.includes(normQ)) {
    return 1.0;
  }

  const queryTokens = normQ.split(' ').filter(Boolean);
  if (queryTokens.length === 0) return 1;

  const docTokens = normalizedDoc.split(' ').filter(Boolean);
  if (docTokens.length === 0) return 0;

  let sum = 0;
  for (const qt of queryTokens) {
    let best = 0;
    for (const dt of docTokens) {
      if (dt === qt) {
        best = 1;
        break;
      }
      if (dt.includes(qt)) {
        best = Math.max(best, 0.92);
        continue;
      }
      const sim = trigramWordSimilarity(qt, dt);
      if (sim > best) best = sim;
    }
    if (best < 0.32) {
      return 0;
    }
    sum += best;
  }

  const avg = sum / queryTokens.length;
  return Math.min(0.99, Math.max(0.31, avg));
}
