-- 002_functions.sql
-- Custom IMMUTABLE Hinglish/Urdu normalization function for pg_trgm GIN indexing
-- and shared updated_at trigger helper.

CREATE OR REPLACE FUNCTION normalize_hinglish(input TEXT)
RETURNS TEXT
LANGUAGE SQL
IMMUTABLE
STRICT
PARALLEL SAFE
AS $$
  SELECT btrim(
    regexp_replace(
      -- 8. Collapse repeated Latin characters (mohabbat->mohabat, dill->dil)
      regexp_replace(
        -- 7. Safe symmetric consonant & Urdu phonetic folding
        regexp_replace(
          regexp_replace(
            regexp_replace(
              regexp_replace(
                regexp_replace(
                  regexp_replace(
                    regexp_replace(
                      -- 6. Targeted Urdu muh-/moh- prefix normalization (mohabbat/muhabbat -> mohabat)
                      regexp_replace(
                        -- 5. Vowel digraph & Hinglish diphthong normalization
                        regexp_replace(
                          regexp_replace(
                            regexp_replace(
                              regexp_replace(
                                regexp_replace(
                                  regexp_replace(
                                    -- 4. Strip explicit ASCII, Urdu, Devanagari & typographic punctuation
                                    --    WITHOUT [[:punct:]] or [^[:alnum:]] because glibc [[:punct:]] matches
                                    --    Devanagari nukta (U+093C) and [^[:alnum:]] strips Mn/Mc vowel matras!
                                    regexp_replace(
                                      -- 3. Strip Arabic/Urdu harakat diacritics & tatweel (to empty string)
                                      regexp_replace(
                                        -- 2. Canonicalize Arabic lookalike codepoints to Urdu forms:
                                        --    ك(0643)->ک(06A9), ي(064A)->ی(06CC), ى(0649)->ی(06CC),
                                        --    ه(0647)->ہ(06C1), ة(0629)->ہ(06C1)
                                        translate(
                                          -- 1. Case fold
                                          lower(input),
                                          U&'\0643\064A\0649\0647\0629',
                                          U&'\06A9\06CC\06CC\06C1\06C1'
                                        ),
                                        U&'[\0610-\061A\0640\064B-\065F\0670\06D6-\06ED]+',
                                        '',
                                        'g'
                                      ),
                                      U&'[]\0021-\002C\002E-\002F\003A-\0040\005B\005C\005C\005E-\0060\007B-\007E\060C\061B\061F\06D4\0964\0965\2010-\2027\2030-\205E\00A0-]+',
                                      ' ',
                                      'g'
                                    ),
                                    'ee+', 'i', 'g'
                                  ),
                                  'oo+', 'u', 'g'
                                ),
                                'aa+', 'a', 'g'
                              ),
                              'aya', 'ai', 'g'
                            ),
                            'ay', 'ai', 'g'
                          ),
                          'ou', 'au', 'g'
                        ),
                        '\mm[ou]ha', 'moha', 'g'
                      ),
                      'ph', 'f', 'g'
                    ),
                    'kh', 'k', 'g'
                  ),
                  'gh', 'g', 'g'
                ),
                '([bdj])h', '\1', 'g'
              ),
              'q', 'k', 'g'
            ),
            'w', 'v', 'g'
          ),
          'z', 'j', 'g'
        ),
        '([a-z])\1+', '\1', 'g'
      ),
      '\s+', ' ', 'g'
    )
  );
$$;

CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
  NEW.updated_at := now();
  RETURN NEW;
END;
$$;
