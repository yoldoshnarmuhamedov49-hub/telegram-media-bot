from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

try:
    from rapidfuzz import fuzz as _rf_fuzz
except Exception:  # pragma: no cover - RapidFuzz is in requirements
    _rf_fuzz = None  # type: ignore[assignment]

try:
    from unidecode import unidecode as _unidecode
except Exception:  # pragma: no cover - Unidecode is in requirements
    _unidecode = None  # type: ignore[assignment]

_ALLOWED_INTENTS = {"search", "similar", "playlist", "recommend", "chat"}

_CYRILLIC_MAP = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "j", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "'", "ы": "y", "ь": "'", "э": "e", "ю": "yu", "я": "ya",
    "ғ": "g'", "қ": "q", "ў": "o'", "ҳ": "h",
}

_KNOWN_TERMS = [
    "funk", "phonk", "montagem", "miyagi", "uzbek", "remix", "slowed",
    "playlist", "romantic", "relaxing", "energetic", "driving", "workout",
]

_GENRE_WORDS: dict[str, tuple[str, ...]] = {
    "pop": ("pop", "поп"),
    "rap": ("rap", "рэп", "reper"),
    "hip-hop": ("hip-hop", "hip hop", "хип-хоп"),
    "electronic": ("electronic", "electronica", "электрон"),
    "phonk": ("phonk", "фонк"),
    "funk": ("funk", "фанк"),
    "remix": ("remix", "ремикс"),
    "slowed": ("slowed", "slow"),
    "classical": ("classical", "klassik", "классик"),
    "folk": ("folk", "xalq", "народ"),
    "rock": ("rock", "рок"),
    "jazz": ("jazz", "джаз"),
}

_MOOD_WORDS: dict[str, tuple[str, ...]] = {
    "romantic": ("romantik", "romantic", "sevgi", "love", "романт", "любов"),
    "relax": ("tinch", "relax", "спокойн", "calm", "yengil"),
    "energetic": ("energetic", "energiya", "zo'r", "zo‘r", "бодр", "active"),
    "driving": ("mashina", "haydash", "drive", "driving", "дорог", "в машине"),
    "workout": ("sport", "workout", "trening", "трениров", "зал"),
    "sad": ("g'amgin", "gamgin", "qayg'u", "sad", "груст", "печал"),
    "party": ("party", "ziyofat", "диско", "вечерин"),
    "night": ("kecha", "night", "ночь", "tun", "ноч"),
    "gaming": ("gaming", "game", "o'yin", "игра"),
}

_LANGUAGE_WORDS: dict[str, tuple[str, ...]] = {
    "uz": ("o'zbek", "ozbek", "uzbek", "узбек"),
    "ru": ("rus", "russian", "рус"),
    "en": ("ingliz", "english", "англий"),
    "tr": ("turk", "turkish", "турец"),
}

_PLAYLIST_WORDS = (
    "playlist", "pleylist", "play list", "ro'yxat", "royxat", "to'plam",
    "toplam", "podbork", "подборк", "playlist yarat", "playlist tuz",
)

_SIMILAR_WORDS = (
    "o'xshagan", "oxshagan", "o'xshash", "oxshash", "similar", "like this",
    "похож", "похжие", "shunga o'xshash", "uslubidagi", "style",
)

_RECOMMEND_WORDS = (
    "tavsiya", "recommend", "tavsiya qil", "maslahat", "посоветуй", "рекоменд",
)


@dataclass
class AIIntent:
    raw_text: str = ""
    language: str = "en"
    intent: str = "search"
    artist: str = ""
    title: str = ""
    genre: str = ""
    mood: str = ""
    language_filter: str = ""
    decade: str = ""
    count: int = 10
    queries: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def transliterate_cyrillic(text: str) -> str:
    out: list[str] = []
    for char in str(text or ""):
        lower = char.lower()
        if lower in _CYRILLIC_MAP:
            replacement = _CYRILLIC_MAP[lower]
            out.append(replacement.upper() if char.isupper() and replacement else replacement)
        else:
            out.append(char)
    result = "".join(out)
    if _unidecode is not None:
        result = _unidecode(result)
    return result


def normalize_query_text(text: str) -> str:
    cleaned = " ".join(str(text or "").split()).strip(" ?!.\"'")
    return cleaned[:300]


def _has_cyrillic(text: str) -> bool:
    return any("\u0400" <= char <= "\u04ff" for char in text)


def detect_language(text: str) -> str:
    sample = str(text or "")
    lower = sample.lower()
    if any(char in sample for char in "ўғқҳЎҒҚҲ"):
        return "uz"
    if _has_cyrillic(sample):
        return "ru"
    uz_markers = ("menga", "qo'shiq", "qoshiq", "top", "ber", "kerak", "yangi", "o'zbek", "musiqa")
    if any(marker in lower for marker in uz_markers):
        return "uz"
    return "en"


def _correct_known_terms(text: str) -> str:
    if _rf_fuzz is None:
        return text
    corrected_words: list[str] = []
    for word in re.findall(r"[A-Za-z']+|\S+", text):
        clean = word.strip(" ?!.,").lower()
        if clean in _KNOWN_TERMS or len(clean) < 4:
            corrected_words.append(word)
            continue
        best_term = ""
        best_score = 0
        for term in _KNOWN_TERMS:
            score = _rf_fuzz.ratio(clean, term)
            if score > best_score:
                best_term = term
                best_score = score
        if best_score >= 88:
            corrected_words.append(best_term)
        else:
            corrected_words.append(word)
    return " ".join(corrected_words)


def _first_match(text_lower: str, mapping: dict[str, tuple[str, ...]]) -> str:
    for value, words in mapping.items():
        if any(word in text_lower for word in words):
            return value
    return ""


def _detect_count(text_lower: str, default: int = 10) -> int:
    match = re.search(r"\b(\d{1,3})\s*(?:ta|tadan|songs?|tracks?|qo'shiq|пес\w*)?\b", text_lower)
    if match:
        try:
            value = int(match.group(1))
        except ValueError:
            return default
        if 1 <= value <= 50:
            return value
    word_counts = {"10": 10, "20": 20, "o'nta": 10, "yigirmata": 20, "beshta": 5}
    for word, value in word_counts.items():
        if word in text_lower:
            return value
    return default


def _detect_decade(text_lower: str) -> str:
    match = re.search(r"\b(19\d0|20\d0)s?\b", text_lower)
    if match:
        return f"{match.group(1)}s"
    shorthand = {
        "2000-yil": "2000s",
        "2000 yillar": "2000s",
        "1990-yil": "1990s",
        "90-yillar": "1990s",
        "80-yillar": "1980s",
        "2010-yil": "2010s",
        "2020-yil": "2020s",
    }
    for phrase, decade in shorthand.items():
        if phrase in text_lower:
            return decade
    return ""


def _strip_fillers(text: str) -> str:
    cleaned = normalize_query_text(text)
    fillers = [
        "menga", "mengya", "iltimos", "please", "find", "search", "topib ber",
        "top ber", "top", "ber", "kerak", "izlab ber", "izla", "tavsiya qil",
        "tavsiya", "recommend", "suggest", "playlist yarat", "playlist tuz",
        "playlist", "pleylist", "yangi", "eng mashhur", "поищи", "найди",
        "подбери", "посоветуй", "создай плейлист", "создай плейлиста",
    ]
    lower = cleaned.lower()
    for phrase in sorted(fillers, key=len, reverse=True):
        lower = re.sub(rf"\b{re.escape(phrase)}\b", " ", lower)
    lower = " ".join(lower.split()).strip(" ?!.\"'")
    # Preserve original casing for artist/title when the cleaned text still looks like a name.
    return lower or cleaned


def _extract_artist_title(cleaned: str) -> tuple[str, str]:
    text = cleaned.strip()
    if not text:
        return "", ""
    dash_match = re.split(r"\s+[-–—]\s+", text, maxsplit=1)
    if len(dash_match) == 2 and dash_match[0].strip() and dash_match[1].strip():
        return dash_match[0].strip(), dash_match[1].strip()
    suffix_patterns = [
        r"\s+(?:qo'shiqlari|qoshiqlari|qo'shiqlarini|песни|tracks?|songs?)$",
        r"\s+uslubidagi$",
        r"\s+style$",
    ]
    lower = text.lower()
    for pattern in suffix_patterns:
        match = re.search(pattern, lower)
        if match:
            artist = text[: match.start()].strip()
            if artist:
                return artist, ""
    return "", text


def parse_intent_heuristic(text: str) -> AIIntent:
    raw = normalize_query_text(text)
    latin = transliterate_cyrillic(raw)
    corrected = _correct_known_terms(latin)
    lower = corrected.lower()
    language = detect_language(raw)
    genre = _first_match(lower, _GENRE_WORDS)
    mood = _first_match(lower, _MOOD_WORDS)
    language_filter = _first_match(lower, _LANGUAGE_WORDS)
    decade = _detect_decade(lower)
    count = _detect_count(lower, default=10)

    has_playlist = any(word in lower for word in _PLAYLIST_WORDS)
    has_similar = any(word in lower for word in _SIMILAR_WORDS)
    has_recommend = any(word in lower for word in _RECOMMEND_WORDS)

    cleaned_core = _strip_fillers(corrected)
    artist, title = _extract_artist_title(cleaned_core)
    if has_similar and not artist and cleaned_core:
        # "shunga o'xshagan X" style requests keep X as the seed artist/title text.
        seed = re.sub(r"(shunga\\s*)?(o'xshagan|oxshagan|similar|похож\\w*)", " ", cleaned_core, flags=re.IGNORECASE)
        seed = " ".join(seed.split()).strip()
        if seed:
            artist, title = _extract_artist_title(seed)

    if has_playlist:
        intent_name = "playlist"
    elif has_similar:
        intent_name = "similar"
    elif has_recommend or ((genre or mood or language_filter) and any(word in lower for word in ("top", "find", "kerak", "ber", "menga", "izla"))):
        intent_name = "recommend"
    elif lower.startswith(("kimning", "qaysi", "which song", "who sings", "кто поёт", "кто поет")) and not title:
        intent_name = "chat"
    else:
        intent_name = "search"

    intent = AIIntent(
        raw_text=raw,
        language=language,
        intent=intent_name,
        artist=artist,
        title=title,
        genre=genre,
        mood=mood,
        language_filter=language_filter,
        decade=decade,
        count=count,
    )
    intent.queries = expand_queries(intent)
    return intent


def expand_queries(intent: AIIntent) -> list[str]:
    queries: list[str] = []

    def add(value: str) -> None:
        cleaned = normalize_query_text(value)
        if cleaned and cleaned.lower() not in {item.lower() for item in queries}:
            queries.append(cleaned)

    primary = " ".join(part for part in (intent.artist, intent.title) if part).strip()
    if not primary:
        primary = _strip_fillers(intent.raw_text)
    add(primary)
    latin_primary = transliterate_cyrillic(primary)
    add(latin_primary)
    words = latin_primary.split()
    if len(words) >= 2:
        add(" ".join(words[1:] + words[:1]))
    if len(words) >= 3:
        add(" ".join(words[2:] + words[:2]))
        add(" ".join(words[:2] + words[2:]))
    if intent.title and not intent.artist:
        add(intent.title)
    if intent.artist and not intent.title:
        add(f"{intent.artist} song")
    if intent.artist and intent.title:
        add(f"{intent.artist} {intent.title}")
    elif intent.artist:
        add(intent.artist)
    mood_term = intent.mood
    genre_term = intent.genre
    language_term = intent.language_filter
    if intent.intent in ("playlist", "recommend", "similar"):
        combo_bits = [language_term, genre_term, mood_term, intent.decade, primary]
        add(" ".join(bit for bit in combo_bits if bit))
        add(" ".join(bit for bit in (genre_term, mood_term, language_term) if bit))
        if intent.mood == "driving":
            add("driving music")
        if intent.mood == "relax":
            add("relaxing music")
        if intent.mood == "romantic":
            add("romantic love songs")
        if intent.mood == "workout":
            add("workout music energetic")
        if intent.language_filter == "uz":
            add("uzbek hits")
        if intent.language_filter == "ru":
            add("russian pop hits")
        if intent.language_filter == "en":
            add("english pop hits")
    else:
        if genre_term and genre_term.lower() not in primary.lower():
            add(f"{primary} {genre_term}")
        if mood_term and mood_term.lower() not in primary.lower():
            add(f"{primary} {mood_term}")
    return queries[:4]


def _validate_provider_intent(data: dict[str, Any], fallback: AIIntent) -> AIIntent:
    intent_name = str(data.get("intent") or "").strip().lower()
    if intent_name not in _ALLOWED_INTENTS:
        intent_name = fallback.intent
    def clean_field(key: str, current: str) -> str:
        value = str(data.get(key) or "").strip()
        return value[:200] if value else current

    try:
        count = int(data.get("count") or fallback.count)
    except (TypeError, ValueError):
        count = fallback.count
    count = max(1, min(50, count))
    raw_queries = data.get("queries")
    queries: list[str] = []
    if isinstance(raw_queries, list):
        for item in raw_queries[:4]:
            cleaned = normalize_query_text(str(item or ""))
            if cleaned:
                queries.append(cleaned)
    validated = AIIntent(
        raw_text=fallback.raw_text,
        language=clean_field("language", fallback.language) or fallback.language,
        intent=intent_name,
        artist=clean_field("artist", fallback.artist),
        title=clean_field("title", fallback.title),
        genre=clean_field("genre", fallback.genre),
        mood=clean_field("mood", fallback.mood),
        language_filter=clean_field("language_filter", fallback.language_filter),
        decade=clean_field("decade", fallback.decade),
        count=count,
        queries=queries,
    )
    if not validated.queries:
        validated.queries = expand_queries(validated)
    return validated


async def understand_query(text: str, user_id: int | None = None) -> AIIntent:
    heuristic = parse_intent_heuristic(text)
    try:
        from bot.database import get_setting, record_ai_conversation, record_ai_usage
        from bot.services.ai_providers import analyze_with_provider

        db_enabled_raw = await get_setting("ai_enabled", "1")
        if str(db_enabled_raw or "1") != "1":
            return heuristic
        if user_id is not None:
            from bot.config import load_config
            from bot.database import is_ai_active

            if int(user_id) != load_config().admin_id and not await is_ai_active(int(user_id)):
                return heuristic
        data, provider_name, model_name, attempted = await analyze_with_provider(text)
        if attempted:
            await record_ai_usage(provider_name, model_name, success=data is not None)
        if data:
            validated = _validate_provider_intent(data, heuristic)
            if user_id is not None:
                await record_ai_conversation(user_id, "user", text)
                await record_ai_conversation(user_id, "assistant", validated.intent)
            return validated
    except Exception as exc:
        logger.debug("AI intent analysis failed, using heuristic: %s", exc)
    return heuristic
