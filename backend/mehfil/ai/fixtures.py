"""Curated multi-script fixtures (>=32) for deterministic offline seeding & benchmarks."""

from __future__ import annotations

import io
import math
import struct
from typing import Any
import wave
import zlib

CURATED_FIXTURES: list[dict[str, Any]] = [
    # --- Devanagari Shayaris (5) ---
    {
        "slug": "shayari-dev-intezaar",
        "title": "इंतज़ार की घड़ियाँ — Haseen Intezaar",
        "media_category": "shayari",
        "source_channel": "seed",
        "original_script": "इंतज़ार की घड़ियाँ भी कितनी हसीन होती हैं, ख़ामोश रातों में बस तेरी ही यादें होती हैं।",
        "romanized_hinglish": "intezaar ki ghadiyan bhi kitni haseen hoti hain, khamosh raaton mein bas teri hi yaadein hoti hain",
        "scene_description": "Romantic longing Hindi shayari about patient waiting in quiet midnight hours.",
        "mood_tags": ["romantic", "longing", "late-night", "shayari", "peaceful"],
        "situation_triggers": ["missing someone at night", "sending love note", "late night mehfil"],
        "detected_languages": ["hi", "hi-Latn"],
        "is_favorite": True,
    },
    {
        "slug": "shayari-dev-mohabbat",
        "title": "मोहब्बत का सफ़र — Pyaar aur Mohabbat",
        "media_category": "shayari",
        "source_channel": "seed",
        "original_script": "प्यार और मोहब्बत में अल्फ़ाज़ कम पड़ जाते हैं, जब दिल से दिल के रिश्ते जुड़ जाते हैं।",
        "romanized_hinglish": "pyaar aur mohabbat mein alfaaz kam pad jaate hain, jab dil se dil ke rishte jud jaate hain",
        "scene_description": "Heartfelt Hindi couplet celebrating unconditional love beyond words.",
        "mood_tags": ["romantic", "warm", "love", "shayari", "heartfelt"],
        "situation_triggers": ["anniversary text", "confessing feelings", "couples chat"],
        "detected_languages": ["hi", "hi-Latn"],
    },
    {
        "slug": "shayari-dev-barish-chai",
        "title": "बारिश और गरम चाय — Monsoon Comfort",
        "media_category": "shayari",
        "source_channel": "seed",
        "original_script": "पहली बारिश की बूँदें, मिट्टी की ख़ुशबू और हाथ में गरम चाय की प्याली।",
        "romanized_hinglish": "pehli baarish ki boondein, mitti ki khushboo aur haath mein garam chai ki pyaali",
        "scene_description": "Cozy rainy evening poetry evoking petrichor, hot chai, and nostalgic warmth.",
        "mood_tags": ["cozy", "monsoon", "nostalgic", "chai", "calm"],
        "situation_triggers": ["rainy evening", "chai break with friends", "comfort snack mood"],
        "detected_languages": ["hi", "hi-Latn"],
        "is_favorite": True,
    },
    {
        "slug": "shayari-dev-dosti",
        "title": "सच्ची दोस्ती की महफ़िल — Yaari Forever",
        "media_category": "shayari",
        "source_channel": "seed",
        "original_script": "सच्चे यारों की दोस्ती वक़्त की मोहताज नहीं, हर महफ़िल में उन्हीं से रौनक़ होती है।",
        "romanized_hinglish": "sacche yaaron ki dosti waqt ki mohtaaj nahi, har mehfil mein unhi se raunaq hoti hai",
        "scene_description": "Uplifting Hindi lines honoring loyal friends who light up every gathering.",
        "mood_tags": ["friendship", "warm", "loyalty", "mehfil", "wholesome"],
        "situation_triggers": ["friend birthday wish", "reunion group chat", "squad appreciation"],
        "detected_languages": ["hi", "hi-Latn"],
    },
    {
        "slug": "shayari-dev-tanhai-dard",
        "title": "ख़ामोश तन्हाई — Heartbreak Raat",
        "media_category": "shayari",
        "source_channel": "seed",
        "original_script": "टूट कर भी मुस्कुराना आता है हमें, ख़ामोश रातों में दिल का दर्द छुपाना आता है हमें।",
        "romanized_hinglish": "toot kar bhi muskurana aata hai humein, khamosh raaton mein dil ka dard chhupana aata hai humein",
        "scene_description": "Melancholic Hindi couplet on hidden heartbreak, loneliness, and quiet resilience.",
        "mood_tags": ["heartbreak", "sad", "loneliness", "late-night", "melancholic"],
        "situation_triggers": ["post breakup comfort", "late night heartbreak", "sad ghazal vibe"],
        "detected_languages": ["hi", "hi-Latn"],
    },
    # --- Urdu Nastaliq Shayaris (5) ---
    {
        "slug": "shayari-urdu-mohabbat-intezaar",
        "title": "محبت اور انتظار — Urdu Ghazal",
        "media_category": "shayari",
        "source_channel": "seed",
        "original_script": "محبت اور انتظار کی شام ڈھلنے لگی، دل کی شاعری آنکھوں سے جھلکنے لگی۔",
        "romanized_hinglish": "mohabbat aur intezaar ki shaam dhalne lagi, dil ki shayari aankhon se jhalakne lagi",
        "scene_description": "Classic Urdu Nastaliq couplet weaving love, waiting, and poetic dusk.",
        "mood_tags": ["romantic", "urdu", "longing", "poetic", "dusk"],
        "situation_triggers": ["sharing classic ghazal", "missing someone", "urdu mehfil"],
        "detected_languages": ["ur", "hi-Latn"],
        "is_favorite": True,
    },
    {
        "slug": "shayari-urdu-mehfil",
        "title": "شاعری کی محفل — Adaab aur Ghazal",
        "media_category": "shayari",
        "source_channel": "seed",
        "original_script": "آج پھر شاعری کی محفل سجی ہے، پرانی کتابوں اور چائے کی خوشبو بسی ہے۔",
        "romanized_hinglish": "aaj phir shayari ki mehfil saji hai, purani kitaabon aur chai ki khushboo basi hai",
        "scene_description": "Atmospheric Urdu verse celebrating poetry evenings with books and tea.",
        "mood_tags": ["mehfil", "urdu", "cozy", "shayari", "aesthetic"],
        "situation_triggers": ["inviting friends for chai", "poetry night opener", "literary vibe"],
        "detected_languages": ["ur", "hi-Latn"],
    },
    {
        "slug": "shayari-urdu-dosti",
        "title": "دوستی اور یار — Loyal Companion",
        "media_category": "shayari",
        "source_channel": "seed",
        "original_script": "سچی دوستی ہر غم کو ہلکا کر دیتی ہے، یار کی ہنسی زندگی کو روشن کر دیتی ہے۔",
        "romanized_hinglish": "sacchi dosti har gham ko halka kar deti hai, yaar ki hansi zindagi ko roshan kar deti hai",
        "scene_description": "Warm Urdu Nastaliq sher about how genuine friendship eases every burden.",
        "mood_tags": ["friendship", "urdu", "wholesome", "warm", "loyalty"],
        "situation_triggers": ["cheering up a best friend", "reunion text", "gratitude note"],
        "detected_languages": ["ur", "hi-Latn"],
    },
    {
        "slug": "shayari-urdu-tanhai",
        "title": "تنہائی اور چائے — Solitude at Midnight",
        "media_category": "shayari",
        "source_channel": "seed",
        "original_script": "تنہائی کی خاموش رات اور ٹھنڈی ہوتی چائے، دل کے درد کا کوئی حساب نہیں۔",
        "romanized_hinglish": "tanhaai ki khamosh raat aur thandi hoti chai, dil ke dard ka koi hisaab nahi",
        "scene_description": "Reflective Urdu verse capturing quiet solitude, cold tea, and unspoken grief.",
        "mood_tags": ["loneliness", "sad", "heartbreak", "late-night", "urdu"],
        "situation_triggers": ["3am solitude", "missing old days", "late night heartbreak"],
        "detected_languages": ["ur", "hi-Latn"],
    },
    {
        "slug": "shayari-urdu-waqt-zindagi",
        "title": "وقت اور زندگی — Moving On",
        "media_category": "shayari",
        "source_channel": "seed",
        "original_script": "وقت کے ساتھ ہر زخم بھر جاتا ہے، زندگی پھر ایک نیا خواب دکھا جاتی ہے۔",
        "romanized_hinglish": "waqt ke saath har zakhm bhar jaata hai, zindagi phir ek naya khwaab dikha jaati hai",
        "scene_description": "Hopeful Urdu couplet about time healing scars and bringing fresh dreams.",
        "mood_tags": ["hopeful", "urdu", "healing", "life", "calm"],
        "situation_triggers": ["encouraging a friend", "fresh start Monday", "healing message"],
        "detected_languages": ["ur", "hi-Latn"],
    },
    # --- Roman Hinglish Shayaris (3) ---
    {
        "slug": "shayari-hinglish-zindagi-dard",
        "title": "Zindagi aur Dard — Midnight Couplet",
        "media_category": "shayari",
        "source_channel": "seed",
        "romanized_hinglish": "zindagi ke safar mein dard bhi ek ustaad hai, jo toot ke sambhal jaaye wahi aabaad hai",
        "original_script": "",
        "scene_description": "Resilient Roman Hinglish shayari reflecting on life lessons learned through pain.",
        "mood_tags": ["motivational", "pain", "resilience", "shayari", "deep"],
        "situation_triggers": ["late night reflection", "encouraging heartbroken friend", "caption"],
        "detected_languages": ["hi-Latn"],
    },
    {
        "slug": "shayari-hinglish-khwaab-raat",
        "title": "Khwaab aur Raat — Dreamer's Note",
        "media_category": "shayari",
        "source_channel": "seed",
        "romanized_hinglish": "neend se zyada khoobsurat woh khwaab hote hain, jo jaagti aankhon ke saath raat mein aate hain",
        "original_script": "",
        "scene_description": "Soft nocturnal Hinglish lines about ambitious daydreaming under city lights.",
        "mood_tags": ["dreamy", "late-night", "calm", "ambition", "shayari"],
        "situation_triggers": ["late night hustle", "goodnight text", "balcony thoughts"],
        "detected_languages": ["hi-Latn"],
    },
    {
        "slug": "shayari-hinglish-sukoon",
        "title": "Sukoon Wali Shaam — Calm Evening",
        "media_category": "shayari",
        "source_channel": "seed",
        "romanized_hinglish": "na bheed chahiye na shor chahiye, bas chaar yaar aur sukoon wali shaam chahiye",
        "original_script": "",
        "scene_description": "Minimalist Hinglish verse about simple joy with a close circle of friends.",
        "mood_tags": ["peaceful", "friendship", "chill", "mehfil", "evening"],
        "situation_triggers": ["friday hangout invite", "quiet weekend mood", "anti-clubbing vibe"],
        "detected_languages": ["hi-Latn"],
    },
    # --- English & Hinglish Memes (8) ---
    {
        "slug": "meme-friend-cancel-plan",
        "title": "Friend Cancels Plans Last Minute — Clown Makeup",
        "media_category": "meme",
        "source_channel": "seed",
        "ocr_text": "Bro let's definitely meet at 7pm -> 7:05pm: Sorry yaar thoda kaam aa gaya",
        "romanized_hinglish": "bhai 7 baje pakka milte hain, sorry yaar thoda kaam aa gaya",
        "scene_description": "Classic reaction meme for a flaky friend cancelling hangout plans at the very last minute with a weak excuse.",
        "meme_template": "Putting on Clown Makeup",
        "mood_tags": ["funny", "sarcastic", "roast", "relatable", "annoyed"],
        "situation_triggers": ["friend ditches plans last minute", "flaky excuse", "group chat roast"],
        "detected_languages": ["en", "hi-Latn"],
        "is_favorite": True,
        "visual_seed": 1,
    },
    {
        "slug": "meme-monday-k8s-crash",
        "title": "Monday Morning Office — Production Kubernetes Crash",
        "media_category": "meme",
        "source_channel": "seed",
        "ocr_text": "Me sipping coffee Monday 9am while prod Kubernetes pods are in CrashLoopBackOff",
        "romanized_hinglish": "monday subah office mein chai aur prod crash",
        "scene_description": "Exhausted software engineer calmly staring at burning servers representing corporate burnout.",
        "meme_template": "This Is Fine Dog",
        "mood_tags": ["burnout", "office", "coding", "sarcastic", "funny"],
        "situation_triggers": ["monday morning standup", "production outage", "exhausted engineer mood"],
        "detected_languages": ["en", "hi-Latn"],
        "visual_seed": 2,
    },
    {
        "slug": "meme-desi-mom-chappal",
        "title": "Desi Mom Flying Chappal — Instant Discipline",
        "media_category": "meme",
        "source_channel": "seed",
        "ocr_text": "When you answer back to mom once: Locking onto target with flying chappal",
        "romanized_hinglish": "jab mummy ko ek baar jawab de diya, udti chappal incoming",
        "scene_description": "Overdramatic targeting HUD meme celebrating classic Indian household mom discipline.",
        "meme_template": "Target Acquired",
        "mood_tags": ["desi", "family", "funny", "nostalgic", "chaos"],
        "situation_triggers": ["roasting sibling", "indian parents humor", "family group chat"],
        "detected_languages": ["en", "hi-Latn"],
        "visual_seed": 3,
    },
    {
        "slug": "meme-chai-samosa-rain",
        "title": "Baarish + Chai Samosa — Peak Indian Mood",
        "media_category": "meme",
        "source_channel": "seed",
        "ocr_text": "One drop of rain outside -> Whole colony: Chai aur garam samosa order karo!",
        "romanized_hinglish": "baarish ki ek boond aur garma garam chai samosa pakora",
        "scene_description": "Joyful reaction image capturing the instant Indian craving for tea and fried snacks during monsoon rain.",
        "meme_template": "Neurons Activated",
        "mood_tags": ["chai", "monsoon", "food", "wholesome", "funny"],
        "situation_triggers": ["first rain", "comfort snack mood", "office tea break"],
        "detected_languages": ["en", "hi-Latn"],
        "visual_seed": 4,
    },
    {
        "slug": "meme-salary-day-broke",
        "title": "Salary Credited at 10am, Broke by 10:05am",
        "media_category": "meme",
        "source_channel": "seed",
        "ocr_text": "Salary credited -> Rent, EMI, Swiggy, UPI -> Account balance Rs 47",
        "romanized_hinglish": "salary aayi aur gayi, account mein sirf 47 rupaye bache",
        "scene_description": "Dramatic vanishing wallet meme about payday money disappearing into bills and food delivery.",
        "meme_template": "Disappearing Guy",
        "mood_tags": ["relatable", "money", "funny", "office", "adulting"],
        "situation_triggers": ["end of month broke", "payday roast", "skipping expensive dinner"],
        "detected_languages": ["en", "hi-Latn"],
        "visual_seed": 5,
    },
    {
        "slug": "meme-cricket-last-over",
        "title": "Cricket Last Over Heart Rate — 190 BPM",
        "media_category": "meme",
        "source_channel": "seed",
        "ocr_text": "6 runs needed off 1 ball: Cardiologists hate this simple sport",
        "romanized_hinglish": "cricket match aakhiri over, sabki dhadkan tez",
        "scene_description": "Sweating tense viewer meme portraying nail-biting final-over cricket thriller anxiety.",
        "meme_template": "Sweating Jordan Peele",
        "mood_tags": ["cricket", "tension", "sports", "hype", "relatable"],
        "situation_triggers": ["ipl thriller match", "india pakistan tension", "last ball chase"],
        "detected_languages": ["en", "hi-Latn"],
        "visual_seed": 6,
    },
    {
        "slug": "meme-exam-procrastination",
        "title": "Tomorrow Exam Syllabus — Opening Book at 2am",
        "media_category": "meme",
        "source_channel": "seed",
        "ocr_text": "Me opening PDF chapter 1 of 12 at 2am before the 9am exam",
        "romanized_hinglish": "kal exam hai aur aaj raat 2 baje syllabus khol rahe hain",
        "scene_description": "Panicked student reaction meme about extreme procrastination before college finals.",
        "meme_template": "Panik Kalm Panik",
        "mood_tags": ["college", "exam", "procrastination", "relatable", "funny"],
        "situation_triggers": ["exam season panic", "gym tomorrow excuse", "all nighter chat"],
        "detected_languages": ["en", "hi-Latn"],
        "visual_seed": 7,
    },
    {
        "slug": "meme-whatsapp-good-morning",
        "title": "Uncle WhatsApp Forward — Golden Rose at 6am",
        "media_category": "meme",
        "source_channel": "seed",
        "ocr_text": "GOOD MORNING!! Have a blessed sparkling Tuesday (14MB glittering rose JPG)",
        "romanized_hinglish": "subah 6 baje family group mein good morning rose forward",
        "scene_description": "Playful satire of overly sparkly family group chat morning messages.",
        "meme_template": "Glitter Rose Forward",
        "mood_tags": ["desi", "family", "funny", "sarcastic", "morning"],
        "situation_triggers": ["family whatsapp joke", "early morning text", "ironic good morning"],
        "detected_languages": ["en", "hi-Latn"],
        "visual_seed": 8,
    },
    # --- Reaction GIFs (5) ---
    {
        "slug": "gif-mic-drop-win",
        "title": "Mic Drop Comeback Reaction GIF",
        "media_category": "gif",
        "source_channel": "seed",
        "romanized_hinglish": "savage reply ke baad mic drop victory celebration",
        "scene_description": "Looping animated GIF of a confident performer dropping the microphone after delivering a killer comeback.",
        "meme_template": "Mic Drop",
        "mood_tags": ["hype", "victory", "celebration", "savage", "roast"],
        "situation_triggers": ["winning an argument", "clutch victory celebration", "epic comeback"],
        "detected_languages": ["en", "hi-Latn"],
        "is_favorite": True,
        "visual_seed": 11,
    },
    {
        "slug": "gif-slow-clap-sarcasm",
        "title": "Slow Clap Sarcastic Applause GIF",
        "media_category": "gif",
        "source_channel": "seed",
        "romanized_hinglish": "taaliyan bhai taaliyan sarcastic slow clap",
        "scene_description": "Deadpan rhythmic slow clapping reaction GIF for painfully obvious mistakes or bold excuses.",
        "meme_template": "Slow Clap",
        "mood_tags": ["sarcastic", "applause", "roast", "funny", "deadpan"],
        "situation_triggers": ["friend gives terrible excuse", "ironic praise", "group chat banter"],
        "detected_languages": ["en", "hi-Latn"],
        "visual_seed": 12,
    },
    {
        "slug": "gif-awkward-bush-exit",
        "title": "Slowly Backing Into Bushes GIF",
        "media_category": "gif",
        "source_channel": "seed",
        "romanized_hinglish": "chup chaap nikal lo awkward exit drama",
        "scene_description": "Animated reaction GIF silently retreating backward into hedges to escape awkward drama.",
        "meme_template": "Homer Bush Retreat",
        "mood_tags": ["awkward", "funny", "drama", "escape", "reaction"],
        "situation_triggers": ["escaping awkward chat", "avoiding office politics", "uninvolved spectator"],
        "detected_languages": ["en", "hi-Latn"],
        "visual_seed": 13,
    },
    {
        "slug": "gif-victory-bhangra-dance",
        "title": "Dhol Victory Celebration Dance GIF",
        "media_category": "gif",
        "source_channel": "seed",
        "romanized_hinglish": "party shuru dhol bhangra dance hype celebration",
        "scene_description": "High-energy looping celebration GIF of friends bursting into joyous dance after winning.",
        "meme_template": "Victory Dance",
        "mood_tags": ["hype", "celebration", "victory", "party", "happy"],
        "situation_triggers": ["exam passed", "team won match", "friday evening hype"],
        "detected_languages": ["en", "hi-Latn"],
        "visual_seed": 14,
    },
    {
        "slug": "gif-shocked-blinking",
        "title": "Shocked Wait What Blinking Reaction GIF",
        "media_category": "gif",
        "source_channel": "seed",
        "romanized_hinglish": "ye kya bol diya shocked blinking reaction",
        "scene_description": "Double-take blinking disbelief GIF responding to outrageous gossip or plot twists.",
        "meme_template": "Blinking White Guy",
        "mood_tags": ["shocked", "funny", "reaction", "gossip", "disbelief"],
        "situation_triggers": ["wild plot twist", "shocking confession", "unbelievable news"],
        "detected_languages": ["en", "hi-Latn"],
        "visual_seed": 15,
    },
    # --- Video Clips / Reels (4) ---
    {
        "slug": "video-hostel-midnight-maggi",
        "title": "Hostel 2AM Maggi Recipe Reel",
        "media_category": "video_clip",
        "source_channel": "seed",
        "spoken_transcript": "Hostel mein raat ke 2 baje bina stove ke perfect cheese Maggi banani hai toh dekho",
        "romanized_hinglish": "hostel raat 2 baje garma garam maggi chai comfort snack",
        "scene_description": "Cozy nostalgic hostel reel making spicy late-night noodles with butter and friends laughing.",
        "mood_tags": ["nostalgic", "food", "college", "late-night", "wholesome"],
        "situation_triggers": ["midnight hunger craving", "hostel memories", "comfort snack mood"],
        "detected_languages": ["hi-Latn"],
        "visual_seed": 21,
    },
    {
        "slug": "video-cricket-last-ball-six",
        "title": "IPL Last-Ball Six Winning Celebration Clip",
        "media_category": "video_clip",
        "source_channel": "seed",
        "spoken_transcript": "AND IT IS LAUNCHED INTO THE STANDS! Massive six off the final ball, pure goosebumps!",
        "romanized_hinglish": "cricket last ball chakka six match jeet gaye celebration hype",
        "scene_description": "Electrifying stadium crowd roaring as a last-ball six seals a dramatic comeback victory.",
        "mood_tags": ["cricket", "hype", "victory", "celebration", "sports"],
        "situation_triggers": ["hype victory celebration energy", "sports comeback", "match night chat"],
        "detected_languages": ["en", "hi-Latn"],
        "visual_seed": 22,
    },
    {
        "slug": "video-street-cutting-chai",
        "title": "Mumbai Monsoon Cutting Chai Reel",
        "media_category": "video_clip",
        "source_channel": "seed",
        "spoken_transcript": "Baarish tez hai bhai, ek cutting adrak chai aur bun maska laga do",
        "romanized_hinglish": "baarish cutting adrak chai bun maska evening comfort",
        "scene_description": "Atmospheric rain-soaked street tapri pouring steaming ginger tea into glass cups.",
        "mood_tags": ["monsoon", "chai", "cozy", "aesthetic", "calm"],
        "situation_triggers": ["rainy evening", "chai craving", "weekend city vibe"],
        "detected_languages": ["hi-Latn"],
        "visual_seed": 23,
    },
    {
        "slug": "video-comedy-roast-clip",
        "title": "Standup Comedy Friend Group Roast Clip",
        "media_category": "video_clip",
        "source_channel": "seed",
        "spoken_transcript": "Goa plan sab banate hain, jaata sirf woh group hai jiske paas zero excuse hote hain",
        "romanized_hinglish": "goa plan cancel excuse funny standup roast friends",
        "scene_description": "Crisp standup bit roasting friends who enthusiastically plan trips and mysteriously bail at the end.",
        "mood_tags": ["funny", "roast", "relatable", "friendship", "comedy"],
        "situation_triggers": ["friend ditches plans last minute", "goa trip joke", "roasting group chat"],
        "detected_languages": ["hi-Latn"],
        "visual_seed": 24,
    },
    # --- Audio / BGM Tunes & Voice Clips (4) ---
    {
        "slug": "bgm-midnight-sitar-lofi",
        "title": "Midnight Sitar LoFi Chill Study BGM",
        "media_category": "bgm_tune",
        "source_channel": "seed",
        "romanized_hinglish": "midnight sitar lofi chill calm study instrumental bgm",
        "scene_description": "Warm ambient sitar melody layered over soft vinyl crackle and mellow lo-fi percussion for late-night focus.",
        "mood_tags": ["chill", "lofi", "calm", "late-night", "study"],
        "situation_triggers": ["chill midnight instrumental study vibe", "late night reading", "background focus"],
        "detected_languages": ["en", "hi-Latn"],
        "is_favorite": True,
        "visual_seed": 31,
    },
    {
        "slug": "bgm-dhol-hype-drop",
        "title": "Desi Dhol Bass Drop Hype Beat",
        "media_category": "bgm_tune",
        "source_channel": "seed",
        "romanized_hinglish": "dhol beat drop hype entry victory party bgm",
        "scene_description": "Punchy celebratory Punjabi dhol rhythm building to a thunderous bass drop for grand entries.",
        "mood_tags": ["hype", "celebration", "victory", "party", "energetic"],
        "situation_triggers": ["hype victory celebration energy", "grand entrance", "friday pregame"],
        "detected_languages": ["en", "hi-Latn"],
        "visual_seed": 32,
    },
    {
        "slug": "bgm-monsoon-bansuri",
        "title": "Monsoon Bansuri Flute Peaceful Tune",
        "media_category": "bgm_tune",
        "source_channel": "seed",
        "romanized_hinglish": "monsoon baarish bansuri flute instrumental calm chai vibe",
        "scene_description": "Soothing Indian bamboo flute instrumental evoking soft evening rain and tranquil solitude.",
        "mood_tags": ["calm", "monsoon", "chill", "instrumental", "peaceful"],
        "situation_triggers": ["rainy evening unwind", "study focus", "peaceful morning chai"],
        "detected_languages": ["en", "hi-Latn"],
        "visual_seed": 33,
    },
    {
        "slug": "voice-sarcastic-laugh",
        "title": "Sarcastic Slow Laugh Voice Clip",
        "media_category": "voice_clip",
        "source_channel": "seed",
        "spoken_transcript": "Wah bhai wah, kya mast excuse diya hai tune, Oscar milna chahiye!",
        "romanized_hinglish": "wah bhai wah kya excuse diya sarcastic laugh voice note",
        "scene_description": "Short deadpan voice reaction applauding an unbelievably flimsy last-minute excuse.",
        "mood_tags": ["sarcastic", "roast", "funny", "reaction", "voice"],
        "situation_triggers": ["friend cancels last minute", "roasting bad excuse", "whatsapp voice drop"],
        "detected_languages": ["hi-Latn"],
        "visual_seed": 34,
    },
]


def _make_seeded_png(seed: int, size: int = 96) -> bytes:
    rows: list[bytes] = []
    s = float(size)
    phase_a = 1.1 + (seed % 7) * 0.37
    phase_b = 0.7 + (seed % 5) * 0.43
    base_r = 45 + (seed * 29) % 140
    base_g = 35 + (seed * 41) % 120
    base_b = 50 + (seed * 53) % 140
    for y in range(size):
        yn = y / s
        row = bytearray(size * 3)
        for x in range(size):
            xn = x / s
            wave_val = (
                0.5
                + 0.25 * math.sin(2.0 * math.pi * (phase_a * xn + 0.5 * yn))
                + 0.25 * math.cos(2.0 * math.pi * (0.6 * xn - phase_b * yn))
            )
            box = 0.25 if ((seed + int(xn * 3) + int(yn * 3)) % 2 == 0) else -0.15
            factor = max(0.2, min(1.3, wave_val + box + 0.3))
            idx = x * 3
            row[idx] = max(0, min(255, int(base_r * factor)))
            row[idx + 1] = max(0, min(255, int(base_g * factor)))
            row[idx + 2] = max(0, min(255, int(base_b * factor)))
        rows.append(bytes(row))

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + r for r in rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw, level=6))
        + _chunk(b"IEND", b"")
    )


def _make_seeded_gif(seed: int, width: int = 12, height: int = 12) -> bytes:
    header = b"GIF89a"
    lsd = struct.pack("<HHBBB", width, height, 0x91, 0, 0)
    gct = bytes(
        [
            14, 13, 12,
            245, 158, 11,
            45, 212, 191,
            (seed * 47 + 120) % 255, (seed * 31 + 90) % 255, 230,
        ]
    )
    netscape = b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"

    def _lzw_min2(pixels: list[int]) -> bytes:
        codes: list[int] = [4]
        since_clear = 0
        for p in pixels:
            codes.append(p & 0x03)
            since_clear += 1
            if since_clear >= 2:
                codes.append(4)
                since_clear = 0
        codes.append(5)
        buf = 0
        bits = 0
        out = bytearray()
        for c in codes:
            buf |= (c & 0x07) << bits
            bits += 3
            while bits >= 8:
                out.append(buf & 0xFF)
                buf >>= 8
                bits -= 8
        if bits > 0:
            out.append(buf & 0xFF)
        blocks = bytearray([2])
        for pos in range(0, len(out), 255):
            chunk = out[pos : pos + 255]
            blocks.append(len(chunk))
            blocks.extend(chunk)
        blocks.append(0)
        return bytes(blocks)

    f1 = [((x + y + seed) % 4) for y in range(height) for x in range(width)]
    f2 = [((x + y + seed + 2) % 4) for y in range(height) for x in range(width)]

    def _frame(pixels: list[int]) -> bytes:
        gce = struct.pack("<BBBBHB", 0x21, 0xF9, 4, 0x00, 14, 0) + b"\x00"
        desc = struct.pack("<BHHHHB", 0x2C, 0, 0, width, height, 0x00)
        return gce + desc + _lzw_min2(pixels)

    return header + lsd + gct + netscape + _frame(f1) + _frame(f2) + b"\x3b"


def _make_seeded_wav(seed: int, duration_s: float = 0.4, sample_rate: int = 16000) -> bytes:
    freq = 260.0 + (seed % 11) * 38.0
    n_frames = int(duration_s * sample_rate)
    samples = bytearray()
    step = 2.0 * math.pi * freq / float(sample_rate)
    for i in range(n_frames):
        env = 0.5 * (1.0 - math.cos(2.0 * math.pi * i / max(1, n_frames - 1)))
        val = int(12000.0 * env * (0.7 * math.sin(step * i) + 0.3 * math.sin(step * 1.5 * i)))
        samples.extend(struct.pack("<h", val))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(samples))
    return buf.getvalue()


def _make_seeded_mp4(seed: int, payload_bytes: int = 6144) -> bytes:
    def _box(btype: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", 8 + len(payload)) + btype + payload

    ftyp = _box(b"ftyp", b"isom\x00\x00\x02\x00isomiso2mp41")
    mvhd = (
        struct.pack(">IIIIII", 0, 0, 0, 1000, 1000, 0x00010000)
        + struct.pack(">H", 0x0100)
        + (b"\x00" * 10)
        + struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
        + (b"\x00" * 24)
        + struct.pack(">I", 2)
    )
    moov = _box(b"moov", _box(b"mvhd", mvhd))
    mdat_body = bytes(((i * (13 + (seed % 7)) + seed) & 0xFF) for i in range(payload_bytes))
    return ftyp + moov + _box(b"mdat", mdat_body)


def generate_fixture_media(fixture: dict[str, Any]) -> tuple[bytes, str, str] | None:
    """Return (media_bytes, filename, mime_type) for non-text fixtures, or None for shayari."""
    cat = fixture["media_category"]
    if cat == "shayari":
        return None
    slug = str(fixture["slug"])
    seed = int(fixture.get("visual_seed", sum(ord(c) for c in slug) % 97 + 1))
    if cat == "gif":
        return _make_seeded_gif(seed), f"{slug}.gif", "image/gif"
    if cat in ("meme", "image"):
        return _make_seeded_png(seed), f"{slug}.png", "image/png"
    if cat == "video_clip":
        return _make_seeded_mp4(seed), f"{slug}.mp4", "video/mp4"
    if cat in ("bgm_tune", "voice_clip"):
        return _make_seeded_wav(seed), f"{slug}.wav", "audio/wav"
    return None
