import { describe, expect, it } from 'vitest';
import {
  normalizeHinglish,
  scoreOfflineMatch,
  trigramWordSimilarity,
} from '../lib/hinglishLocal';

describe('hinglishLocal normalization & offline trigram search', () => {
  it('folds common Hinglish spelling variants identically', () => {
    expect(normalizeHinglish('pyaar')).toBe(normalizeHinglish('pyar'));
    expect(normalizeHinglish('shayari')).toBe(normalizeHinglish('shairi'));
    expect(normalizeHinglish('shayari')).toBe(normalizeHinglish('shayri'));
    expect(normalizeHinglish('shaayari')).toBe(normalizeHinglish('shairi'));
    expect(normalizeHinglish('intezaar')).toBe(normalizeHinglish('intezar'));
    expect(normalizeHinglish('khwaab')).toBe(normalizeHinglish('khwab'));
    expect(normalizeHinglish('sukoon')).toBe(normalizeHinglish('sukun'));
    expect(normalizeHinglish('deewana')).toBe(normalizeHinglish('diwana'));
    expect(normalizeHinglish('ishq')).toBe(normalizeHinglish('ishk'));
    expect(normalizeHinglish('ghazal')).toBe(normalizeHinglish('gazal'));
  });

  it('canonicalizes Arabic/Urdu Unicode lookalikes and strips harakat', () => {
    // Arabic kaf (ك), yeh (ي), heh (ه) -> Urdu ک, ی, ہ
    const arabicVariant = 'كتاب ميں محبة\u064E';
    const urduVariant = 'کتاب میں محبہ';
    expect(normalizeHinglish(arabicVariant)).toBe(normalizeHinglish(urduVariant));
  });

  it('preserves Devanagari matras intact during punctuation stripping', () => {
    const dev = normalizeHinglish('प्यार, और इंतज़ार! बारिश।');
    expect(dev).toContain('प्यार');
    expect(dev).toContain('इंतज़ार');
    expect(dev).toContain('बारिश');
  });

  it('matches fat-finger typos via trigram word similarity', () => {
    const simShayari = trigramWordSimilarity(
      normalizeHinglish('shyaari'),
      normalizeHinglish('shayari')
    );
    const simIntezaar = trigramWordSimilarity(
      normalizeHinglish('intzaar'),
      normalizeHinglish('intezaar')
    );
    expect(simShayari).toBeGreaterThanOrEqual(0.32);
    expect(simIntezaar).toBeGreaterThanOrEqual(0.32);

    const doc = normalizeHinglish('Late night shayari aur baarish ka intezaar');
    expect(scoreOfflineMatch('shyaari intzaar', doc)).toBeGreaterThan(0.35);
    expect(scoreOfflineMatch('completely unrelated giraffe', doc)).toBe(0);
  });
});
