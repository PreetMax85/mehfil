"""Deterministic semantic-axis + Hinglish n-gram 768-dim MockAIProvider.

Produces zero-network, reproducible AIEnrichmentSchema metadata and L2-normalized
768-dim vectors where English, Hinglish, Devanagari, and Urdu Nastaliq variants
of the same concept occupy high-similarity subspaces.
"""

from __future__ import annotations

import hashlib
import math
import re
from typing import Any

from mehfil.ai.schemas import AIEnrichmentSchema, MediaCategory

_EMBED_DIMS = 768
_CONCEPT_DIM_START = 0
_CONCEPT_DIM_WIDTH = 4  # 64 concepts max * 4 dims = 256 dims (0..255)
_TOKEN_DIM_START = 256
_TOKEN_DIM_COUNT = 256  # 256..511
_BIGRAM_DIM_START = 512
_BIGRAM_DIM_COUNT = 256  # 512..767

_URDU_ARABIC_TRANS = str.maketrans(
    {
        "\u0643": "\u06A9",  # ك -> ک
        "\u064A": "\u06CC",  # ي -> ی
        "\u0649": "\u06CC",  # ى -> ی
        "\u0647": "\u06C1",  # ه -> ہ
        "\u0629": "\u06C1",  # ة -> ہ
    }
)
_HARAKAT_RE = re.compile(r"[\u0610-\u061A\u0640\u064B-\u065F\u0670\u06D6-\u06ED]+")
_PUNCT_RE = re.compile(
    r"[\]!\"#$%&'()*+,./:;<=>?@\[\\^_`{|}~\u060C\u061B\u061F\u06D4\u0964\u0965\u2010-\u2027\u2030-\u205E\u00A0\-]+"
)
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_URDU_RE = re.compile(r"[\u0600-\u06FF]")
_LATIN_RE = re.compile(r"[A-Za-z]")

# Lightweight cross-script gloss map so MockAIProvider adds searchable Hinglish
# tokens alongside VERBATIM original_script without ever removing original text.
_SCRIPT_GLOSS_MAP: dict[str, str] = {
    # Devanagari
    "इंतज़ार": "intezaar",
    "इंतजार": "intezaar",
    "मोहब्बत": "mohabbat",
    "प्यार": "pyaar",
    "शायरी": "shayari",
    "महफ़िल": "mehfil",
    "महफिल": "mehfil",
    "बारिश": "baarish",
    "चाय": "chai",
    "दिल": "dil",
    "दोस्ती": "dosti",
    "यारों": "yaaron",
    "यार": "yaar",
    "तन्हाई": "tanhaai",
    "दर्द": "dard",
    "रात": "raat",
    "रातों": "raaton",
    "ख़ामोश": "khamosh",
    "खामोश": "khamosh",
    "यादें": "yaadein",
    "ज़िंदगी": "zindagi",
    "जिंदगी": "zindagi",
    "वक़्त": "waqt",
    "हसीन": "haseen",
    "समोसा": "samosa",
    "गरम": "garam",
    # Urdu Nastaliq (canonical forms after _URDU_ARABIC_TRANS)
    "محبت": "mohabbat",
    "انتظار": "intezaar",
    "شاعری": "shayari",
    "محفل": "mehfil",
    "دوستی": "dosti",
    "یار": "yaar",
    "دل": "dil",
    "تنہائی": "tanhaai",
    "چائے": "chai",
    "درد": "dard",
    "رات": "raat",
    "خاموش": "khamosh",
    "وقت": "waqt",
    "زندگی": "zindagi",
    "خواب": "khwaab",
    "شام": "shaam",
    "بارش": "baarish",
    "غم": "gham",
    "زخم": "zakhm",
    "پیار": "pyaar",
    "عشق": "ishq",
}

# Semantic concept clusters: multi-script terms mapped to orthogonal 4-dim blocks
# so vibe-only and cross-script queries produce crisp cosine similarities.
_CONCEPT_CLUSTERS: list[tuple[str, tuple[str, ...]]] = [
    (
        "love",
        (
            "love", "romantic", "romance", "pyaar", "pyar", "mohabbat", "muhabbat",
            "mohabat", "ishq", "ishk", "dil", "heart", "rishte", "anniversary",
            "affection", "couples", "प्यार", "मोहब्बत", "दिल", "محبت", "پیار", "عشق", "دل",
        ),
    ),
    (
        "waiting",
        (
            "wait", "waiting", "intezaar", "intezar", "intzaar", "intejaar", "longing",
            "missing", "miss", "ghadiyan", "patience", "yaadein", "yaad", "memory",
            "memories", "इंतज़ार", "इंतजार", "यादें", "انتظار",
        ),
    ),
    (
        "poetry",
        (
            "poetry", "poem", "couplet", "verse", "shayari", "shairi", "shayri",
            "shyaari", "shaayari", "ghazal", "gazal", "sher", "alfaaz", "poetic",
            "literary", "adaab", "urdu", "kitaab", "kitaabon", "شاعری", "شاعري", "शायरी",
        ),
    ),
    (
        "mehfil",
        (
            "mehfil", "gathering", "evening", "shaam", "dusk", "raunaq", "saji",
            "baithak", "महफ़िल", "महफिल", "محفل", "شام",
        ),
    ),
    (
        "heartbreak",
        (
            "heartbreak", "heartbroken", "breakup", "sad", "pain", "dard", "gham",
            "grief", "loneliness", "lonely", "solitude", "tanhaai", "tanhai",
            "alone", "toot", "broken", "melancholic", "zakhm", "tears", "hurt",
            "तन्हाई", "दर्द", "टूट", "تنہائی", "درد", "غم", "زخم",
        ),
    ),
    (
        "friendship",
        (
            "friend", "friends", "friendship", "dosti", "yaar", "yaari", "yaaron",
            "bhai", "bro", "squad", "reunion", "hangout", "companion", "loyalty",
            "loyal", "wholesome", "bhaichara", "दोस्ती", "यारों", "यार", "دوستی", "یار",
        ),
    ),
    (
        "cancel_plans",
        (
            "cancel", "cancels", "cancelling", "cancl", "ditches", "ditch", "bail",
            "bails", "flake", "flaky", "excuse", "excuses", "last", "minute",
            "goa", "plan", "plans", "sorry", "kaam", "clown", "oscar",
        ),
    ),
    (
        "office_burnout",
        (
            "office", "offce", "monday", "monnday", "work", "corporate", "burnout",
            "exhausted", "tired", "engineer", "software", "coding", "kubernetes",
            "k8s", "prod", "production", "outage", "crash", "standup", "deploy",
            "bug", "debug", "debugging", "coffee", "boss", "meeting", "deadline",
        ),
    ),
    (
        "chai_monsoon",
        (
            "chai", "tea", "adrak", "cutting", "tapri", "baarish", "barish",
            "monsoon", "rain", "rainy", "boondein", "mitti", "petrichor", "cozy",
            "warm", "comfort", "snack", "samosa", "pakora", "maggi", "noodles",
            "bun", "maska", "garam", "food", "craving", "hunger",
            "बारिश", "चाय", "समोसा", "गरम", "بارش", "چائے",
        ),
    ),
    (
        "funny_roast",
        (
            "funny", "humor", "comedy", "laugh", "sarcastic", "sarcasm", "roast",
            "roasting", "banter", "meme", "joke", "standup", "deadpan", "ironic",
            "savage", "clap", "applause", "taaliyan", "wah", "relatable", "hansi",
        ),
    ),
    (
        "cricket_sports",
        (
            "cricket", "crickte", "ipl", "match", "over", "ball", "six", "chakka",
            "stadium", "runs", "sports", "tension", "thriller", "sweating", "cardiologist",
            "india", "pakistan",
        ),
    ),
    (
        "victory_hype",
        (
            "hype", "victory", "win", "winning", "won", "celebration", "celebrate",
            "energy", "energetic", "comeback", "clutch", "mic", "drop", "bhangra",
            "dance", "party", "entry", "entrance", "grand", "dhol", "bass", "pregame",
            "goosebumps", "jeet", "shuru",
        ),
    ),
    (
        "music_chill",
        (
            "bgm", "music", "tune", "instrumental", "study", "focus", "chill",
            "lofi", "sitar", "flute", "bansuri", "vinyl", "calm", "peaceful",
            "sukoon", "soothing", "ambient", "melody", "unwind", "tranquil", "reading",
        ),
    ),
    (
        "night_midnight",
        (
            "night", "midnight", "late", "3am", "2am", "raat", "raaton", "khamosh",
            "quiet", "silent", "sleep", "neend", "dream", "dreams", "khwaab", "khwab",
            "balcony", "stars", "nocturnal", "रात", "ख़ामोश", "رات", "خاموش", "خواب",
        ),
    ),
    (
        "desi_family",
        (
            "desi", "indian", "mom", "mummy", "parents", "family", "household",
            "chappal", "discipline", "sibling", "uncle", "whatsapp", "forward",
            "morning", "rose", "glitter",
        ),
    ),
    (
        "college_exam",
        (
            "college", "hostel", "exam", "syllabus", "student", "pdf", "study",
            "procrastination", "procrastinate", "gym", "tomorrow", "panic", "allnighter",
        ),
    ),
    (
        "money_adulting",
        (
            "salary", "payday", "money", "broke", "rent", "emi", "swiggy", "upi",
            "balance", "wallet", "bills", "adulting", "month", "dinner",
        ),
    ),
    (
        "awkward_shock",
        (
            "awkward", "escape", "retreat", "bush", "bushes", "homer", "drama",
            "shocked", "blinking", "disbelief", "gossip", "twist", "confession", "reaction",
        ),
    ),
    (
        "hope_healing",
        (
            "hope", "hopeful", "heal", "healing", "life", "zindagi", "jindagi",
            "time", "waqt", "vakt", "resilience", "motivational", "ustaad", "safar",
            "fresh", "start", "aabaad", "encouraging", "ज़िंदगी", "वक़्त", "زندگی", "وقت",
        ),
    ),
    (
        "gif_reaction",
        ("gif", "loop", "looping", "animated", "animation", "reaction"),
    ),
    (
        "video_reel",
        ("reel", "reels", "video", "clip", "instagram", "youtube", "reddit"),
    ),
    (
        "voice_note",
        ("voice", "note", "audio", "spoken", "dialogue", "clip"),
    ),
]


def normalize_hinglish_py(text: str) -> str:
    """Python mirror of backend/migrations/002_functions.sql normalize_hinglish()."""
    if not text:
        return ""
    s = text.lower().translate(_URDU_ARABIC_TRANS)
    s = _HARAKAT_RE.sub("", s)
    s = _PUNCT_RE.sub(" ", s)
    s = re.sub(r"ee+", "i", s)
    s = re.sub(r"oo+", "u", s)
    s = re.sub(r"aa+", "a", s)
    s = s.replace("aya", "ai").replace("ay", "ai").replace("ou", "au")
    s = re.sub(r"\bm[ou]ha", "moha", s)
    s = s.replace("ph", "f").replace("kh", "k").replace("gh", "g")
    s = re.sub(r"([bdj])h", r"\1", s)
    s = s.replace("q", "k").replace("w", "v").replace("z", "j")
    s = re.sub(r"([a-z])\1+", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


# Pre-normalize concept lookup terms once at import time
_NORMALIZED_CONCEPTS: list[tuple[int, frozenset[str]]] = []
for _idx, (_name, _terms) in enumerate(_CONCEPT_CLUSTERS):
    _norm_terms: set[str] = set()
    for _t in _terms:
        _nt = normalize_hinglish_py(_t)
        if _nt:
            _norm_terms.add(_nt)
        _norm_terms.add(_t.lower().translate(_URDU_ARABIC_TRANS))
    _NORMALIZED_CONCEPTS.append((_idx, frozenset(_norm_terms)))


def _hash_bucket_sign(key: str, n_buckets: int) -> tuple[int, float]:
    digest = hashlib.blake2b(key.encode("utf-8"), digest_size=8).digest()
    val = int.from_bytes(digest[:4], "little")
    sign = 1.0 if (digest[4] & 1) == 0 else -1.0
    return val % n_buckets, sign


def _embed_deterministic(text: str) -> list[float]:
    vec = [0.0] * _EMBED_DIMS
    norm_text = normalize_hinglish_py(text)
    raw_lower = text.lower().translate(_URDU_ARABIC_TRANS)
    tokens = [t for t in norm_text.split() if t]
    raw_tokens = [t for t in re.split(r"\s+", _PUNCT_RE.sub(" ", raw_lower)) if t]
    all_tokens = set(tokens) | set(raw_tokens)

    # Also expand any Devanagari/Urdu script words into their Hinglish gloss for concept matching
    for tok in list(all_tokens):
        gloss = _SCRIPT_GLOSS_MAP.get(tok)
        if gloss:
            all_tokens.add(gloss)
            all_tokens.add(normalize_hinglish_py(gloss))

    # 1. Concept axes (dims 0..255) — strong weight for vibe-only & cross-script recall
    for concept_idx, term_set in _NORMALIZED_CONCEPTS:
        hits = 0
        for tok in all_tokens:
            if tok in term_set:
                hits += 1
        # Partial prefix match for longer typo words (e.g. "intzaar" -> "intezar", "shyaari")
        if hits == 0:
            for tok in tokens:
                if len(tok) >= 5:
                    for ct in term_set:
                        if len(ct) >= 5 and (tok[:4] == ct[:4] or _within_edit_1(tok, ct)):
                            hits += 1
                            break
        if hits > 0:
            weight = 3.0 * min(2.0, 1.0 + 0.35 * (hits - 1))
            base = _CONCEPT_DIM_START + concept_idx * _CONCEPT_DIM_WIDTH
            for d in range(_CONCEPT_DIM_WIDTH):
                if base + d < _TOKEN_DIM_START:
                    vec[base + d] += weight / math.sqrt(_CONCEPT_DIM_WIDTH)

    # 2. Signed hashed normalized tokens & char 3-grams (dims 256..511)
    for tok in tokens:
        bucket, sign = _hash_bucket_sign(f"tok:{tok}", _TOKEN_DIM_COUNT)
        vec[_TOKEN_DIM_START + bucket] += sign * 1.25
        if len(tok) >= 3:
            padded = f"<{tok}>"
            for i in range(len(padded) - 2):
                gram = padded[i : i + 3]
                gb, gs = _hash_bucket_sign(f"tri:{gram}", _TOKEN_DIM_COUNT)
                vec[_TOKEN_DIM_START + gb] += gs * 0.35

    # 3. Signed hashed word bigrams (dims 512..767)
    for i in range(len(tokens) - 1):
        bg = f"{tokens[i]}_{tokens[i + 1]}"
        bb, bs = _hash_bucket_sign(f"bg:{bg}", _BIGRAM_DIM_COUNT)
        vec[_BIGRAM_DIM_START + bb] += bs * 0.9

    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 0.0:
        vec[_TOKEN_DIM_START] = 1.0
        return vec
    return [v / norm for v in vec]


def _within_edit_1(a: str, b: str) -> bool:
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        return sum(1 for x, y in zip(a, b) if x != y) <= 1
    if la > lb:
        a, b = b, a
    i = j = diffs = 0
    while i < len(a) and j < len(b):
        if a[i] == b[j]:
            i += 1
            j += 1
        else:
            diffs += 1
            if diffs > 1:
                return False
            j += 1
    return True


def _detect_languages(text: str) -> list[str]:
    langs: list[str] = []
    if _DEVANAGARI_RE.search(text):
        langs.append("hi")
    if _URDU_RE.search(text):
        langs.append("ur")
    if _LATIN_RE.search(text):
        langs.append("en" if "hi" not in langs and "ur" not in langs else "hi-Latn")
    return langs or ["en"]


def _extract_gloss_hinglish(text: str) -> str:
    glosses: list[str] = []
    for raw in re.split(r"\s+", _PUNCT_RE.sub(" ", text)):
        if not raw:
            continue
        canon = raw.translate(_URDU_ARABIC_TRANS)
        if canon in _SCRIPT_GLOSS_MAP:
            g = _SCRIPT_GLOSS_MAP[canon]
            if g not in glosses:
                glosses.append(g)
    return " ".join(glosses)


def _infer_category(
    hint: str | None, mime_type: str | None, filename: str, text: str
) -> MediaCategory:
    valid: set[str] = {
        "meme",
        "shayari",
        "video_clip",
        "gif",
        "voice_clip",
        "bgm_tune",
        "image",
    }
    if hint and hint in valid:
        return hint  # type: ignore[return-value]
    mt = (mime_type or "").lower()
    fn = filename.lower()
    if mt == "image/gif" or fn.endswith(".gif"):
        return "gif"
    if mt.startswith("video/") or fn.endswith((".mp4", ".webm", ".mov", ".mkv")):
        return "video_clip"
    if mt.startswith("audio/") or fn.endswith((".mp3", ".wav", ".m4a", ".ogg", ".opus")):
        if "voice" in fn or "voice" in text.lower():
            return "voice_clip"
        return "bgm_tune"
    if mt.startswith("image/") or fn.endswith((".png", ".jpg", ".jpeg", ".webp")):
        return "meme"
    if text.strip():
        return "shayari"
    return "image"


class MockAIProvider:
    """Deterministic zero-network AI enricher & 768-dim semantic+Hinglish embedder."""

    provider_name = "mock"
    extractor_model = "mehfil-mock-enricher-v1"

    async def enrich_media(
        self,
        *,
        text_hint: str = "",
        title_hint: str = "",
        media_category_hint: str | None = None,
        media_bytes: bytes | None = None,
        mime_type: str | None = None,
        filename: str = "",
        source_url: str | None = None,
    ) -> AIEnrichmentSchema:
        _ = media_bytes  # Unused in deterministic mock mode
        combined_hint = " ".join(
            p.strip() for p in (title_hint, text_hint, filename, source_url or "") if p and p.strip()
        )
        category = _infer_category(media_category_hint, mime_type, filename, text_hint)

        # Preserve user-provided Devanagari / Urdu text VERBATIM in original_script!
        has_non_latin = bool(_DEVANAGARI_RE.search(text_hint) or _URDU_RE.search(text_hint))
        original_script = text_hint.strip() if has_non_latin else ""
        if not original_script and (
            _DEVANAGARI_RE.search(title_hint) or _URDU_RE.search(title_hint)
        ):
            original_script = title_hint.strip()

        # Build romanized_hinglish preserving Latin text + glosses for Devanagari/Urdu words
        hinglish_parts: list[str] = []
        if text_hint.strip() and _LATIN_RE.search(text_hint):
            hinglish_parts.append(text_hint.strip())
        gloss = _extract_gloss_hinglish(f"{title_hint} {text_hint}")
        if gloss:
            hinglish_parts.append(gloss)
        if not hinglish_parts and title_hint.strip():
            hinglish_parts.append(title_hint.strip())
        if not hinglish_parts and filename:
            hinglish_parts.append(re.sub(r"[_\-\.]+", " ", filename).strip())
        romanized_hinglish = " ".join(dict.fromkeys(hinglish_parts)).strip()

        # Build concise title without destroying non-Latin characters
        if title_hint.strip():
            title = title_hint.strip()[:240]
        elif text_hint.strip():
            first_line = text_hint.strip().splitlines()[0][:80]
            title = first_line
        elif filename:
            stem = re.sub(r"\.[A-Za-z0-9]+$", "", filename)
            title = re.sub(r"[_\-]+", " ", stem).strip().title()[:120] or "Archived Media"
        elif source_url:
            title = f"Archived {category.replace('_', ' ').title()}"
        else:
            title = f"Mehfil {category.replace('_', ' ').title()}"

        # Infer concept mood tags & situation triggers
        norm_combined = normalize_hinglish_py(f"{combined_hint} {gloss}")
        token_set = set(norm_combined.split())
        raw_set = set(re.split(r"\s+", combined_hint.lower().translate(_URDU_ARABIC_TRANS)))
        all_set = token_set | raw_set

        mood_tags: list[str] = []
        situation_triggers: list[str] = []
        for idx, terms in _NORMALIZED_CONCEPTS:
            if any(t in all_set for t in terms):
                cname = _CONCEPT_CLUSTERS[idx][0]
                label = cname.replace("_", "-")
                if label not in mood_tags and len(mood_tags) < 6:
                    mood_tags.append(label)
                if len(situation_triggers) < 4:
                    situation_triggers.append(f"{cname.replace('_', ' ')} mood")

        if category not in mood_tags:
            mood_tags.append(category.replace("_", "-"))
        if not mood_tags:
            mood_tags = ["mehfil", "hangout"]
        if not situation_triggers:
            situation_triggers = ["sharing with friends"]

        ocr_text = text_hint.strip() if category in ("meme", "image") and text_hint.strip() else ""
        spoken_transcript = (
            text_hint.strip()
            if category in ("video_clip", "voice_clip", "bgm_tune") and text_hint.strip()
            else ""
        )
        scene_description = (
            f"{category.replace('_', ' ').title()} item: {title}. "
            f"Mood: {', '.join(mood_tags[:4])}."
        )
        if source_url:
            scene_description += f" Source: {source_url}"

        detected_languages = _detect_languages(f"{title_hint} {text_hint}")

        return AIEnrichmentSchema(
            title=title,
            media_category=category,
            ocr_text=ocr_text,
            spoken_transcript=spoken_transcript,
            romanized_hinglish=romanized_hinglish,
            original_script=original_script,
            scene_description=scene_description,
            meme_template="Custom Meme" if category == "meme" else "",
            mood_tags=mood_tags[:8],
            situation_triggers=situation_triggers[:6],
            detected_languages=detected_languages,
        )

    async def embed_text(self, text: str) -> list[float]:
        return _embed_deterministic(text)

    async def embed_multimodal(
        self,
        *,
        text: str,
        media_bytes: bytes | None = None,
        mime_type: str | None = None,
    ) -> list[float]:
        _ = (media_bytes, mime_type)
        return _embed_deterministic(text)


def build_embedding_text(item: dict[str, Any]) -> str:
    """Compose unified searchable text for embedding from an item dict or fixture."""
    parts = [
        str(item.get("title") or ""),
        str(item.get("media_category") or "").replace("_", " "),
        str(item.get("original_script") or ""),
        str(item.get("romanized_hinglish") or ""),
        str(item.get("ocr_text") or ""),
        str(item.get("spoken_transcript") or ""),
        str(item.get("scene_description") or ""),
        str(item.get("meme_template") or ""),
        str(item.get("user_note") or ""),
        " ".join(item.get("mood_tags") or []),
        " ".join(item.get("situation_triggers") or []),
    ]
    return " ".join(p.strip() for p in parts if p and p.strip())
