import os
import re
import html
import json
import time
import ast
import math
import operator
import random
import threading
import urllib.parse
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

from dependency_check import ensure_dependencies

if __name__ == "__main__" and not ensure_dependencies():
    raise SystemExit(1)

import requests
import ctypes
from ctypes import wintypes

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from rivescript import RiveScript
from rapidfuzz import fuzz, process

from desktop_actions.filesystem import search_files, search_folders, summarize_path

from memory_manager import MemoryManager
from intent_router import IntentRouter, correct_typos
from dialogue_engine import DialogueEngine
from productivity import Productivity
import media_control
from lookups import Lookups
from phrasing import fix_command_typos, normalize_command, strip_determiners
from semantic import SemanticEngine


# ============================================================
# CONFIGURATION AND MODULAR SUBSYSTEMS
# ============================================================

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

HEADERS = {
    "User-Agent": "DesktopCreature/1.0 (personal desktop assistant)"
}

PROCESS_LOCK = threading.RLock()

memory_mgr = MemoryManager(DATA_DIR, PROCESS_LOCK)
dialogue = DialogueEngine(memory_mgr)
lookups = Lookups()                     # unit/currency conversion, dictionary, translation
productivity = Productivity(DATA_DIR)   # reminders, timers, lists, notes, media/system controls
semantic_engine = SemanticEngine()      # offline linguistic frames + concept graph


def clean_value(value, limit=100):
    value = re.sub(r"\s+", " ", str(value)).strip(" \t\r\n.,!?;:")
    value = re.sub(r"^(?:that|about)\s+", "", value, flags=re.I)
    value = re.sub(r"\b(?:please|thanks|thank you)$", "", value, flags=re.I).strip()
    return value[:limit].strip()


# ============================================================
# OBSERVER NAME (WAKE WORD / ASSISTANT IDENTITY)
# ============================================================

_OBSERVER_LEAD = (
    r"^(?:(?:hi|hey|hello|ok|okay|well|actually|so|oh|from\s+now\s+on|going\s+forward)[\s,!.]+)*"
    r"(?:(?:please|just|you\s+can|can\s+you|could\s+you|would\s+you|"
    r"remember\s+to|i\s+want\s+to|i'd\s+like\s+to)\s+)*"
)

OBSERVER_UPDATE_PATTERNS = [
    re.compile(_OBSERVER_LEAD + r"(?:remember|save|set|change|update|store)\s+(?:that\s+)?your\s+name\s+(?:is|to|as)\s+(.+)$", re.I),
    re.compile(_OBSERVER_LEAD + r"your\s+name(?:\s+is|'s)\s+(.+)$", re.I),
    re.compile(_OBSERVER_LEAD + r"(?:i\s+will\s+|i'll\s+|let\s+me\s+|i\s+want\s+to\s+)?(?:name|call)\s+(?:you|the\s+observer|my\s+observer)\s+(.+)$", re.I),
    re.compile(_OBSERVER_LEAD + r"(?:call|address|refer\s+to)\s+yourself\s+(?:as\s+)?(.+)$", re.I),
    re.compile(_OBSERVER_LEAD + r"(?:set|change|update)\s+(?:the\s+|my\s+)?observer(?:'s)?\s+name\s+(?:is|to|as)\s+(.+)$", re.I),
]

OBSERVER_REFERENCE = re.compile(
    r"\b(?:your\s+(?:saved\s+|stored\s+)?name|observer(?:'s)?\s+name|"
    r"what\s+(?:is|was)\s+your\s+name|what's\s+your\s+name|"
    r"what\s+(?:do|should)\s+i\s+call\s+you|who\s+are\s+you|"
    r"(?:forget|clear|reset|remove|delete)\s+(?:your\s+name|(?:the\s+|my\s+)?observer(?:'s)?\s+name))\b",
    re.I
)


def strip_observer_wake_word(message):
    with PROCESS_LOCK:
        obs_name = memory_mgr.memory["user_profile"].get("observer_name", "").strip()

    if not obs_name:
        return message

    text = message.strip()
    escaped = re.escape(obs_name)

    lead_pattern = re.compile(
        rf"^(?:(?:hey|hi|hello|yo|ok|okay|excuse\s+me)\s+)?{escaped}[\s,!.:;-]+(.+)$",
        re.I
    )
    match = lead_pattern.match(text)
    if match and match.group(1).strip():
        text = match.group(1).strip()

    trail_pattern = re.compile(
        rf"^(.+?)[\s,;-]+{escaped}([!.?]*)$",
        re.I
    )
    match = trail_pattern.match(text)
    if match and match.group(1).strip():
        text = (match.group(1).strip() + match.group(2)).strip()

    return text

def is_observer_update_request(message):
    text = _normalise(message)
    return any(pattern.match(text) for pattern in OBSERVER_UPDATE_PATTERNS)


def update_observer_name_from_message(message):
    text = _normalise(message)
    for pattern in OBSERVER_UPDATE_PATTERNS:
        match = pattern.match(text)
        if not match:
            continue

        raw = match.group(1)
        first = re.split(r"\s*[,;!?]\s*|\s+(?:and|but|so)\s+", raw, maxsplit=1, flags=re.I)[0]
        candidate = _NAME_TRAILERS.sub("", first)
        candidate = clean_value(candidate, 40)

        if not candidate or not _NAME_VALID.match(candidate) or candidate.casefold() in _NAME_REJECT:
            return "I didn't catch that name. Try saying 'Your name is Jarvis' or 'Call yourself Atlas'."

        obs_name = candidate.title() if candidate.islower() or candidate.isupper() else candidate
        with PROCESS_LOCK:
            memory_mgr.memory["user_profile"]["observer_name"] = obs_name
            memory_mgr.save_memory()

        return (
            f"Understood! You can call me {obs_name} from now on—"
            f"for example, 'Hey {obs_name}, open notepad'."
        )

    return "Tell me what you'd like to name me, such as 'Your name is Jarvis'."


def get_observer_name():
    with PROCESS_LOCK:
        obs_name = memory_mgr.memory["user_profile"].get("observer_name", "")
    if obs_name:
        return f"You named me {obs_name}."
    return "I don't have a custom name yet. You can name me with 'Your name is ...' or 'Call yourself ...'."


def clear_observer_name():
    with PROCESS_LOCK:
        had_name = bool(memory_mgr.memory["user_profile"].get("observer_name"))
        memory_mgr.memory["user_profile"]["observer_name"] = ""
        memory_mgr.save_memory()
    if not had_name:
        return "I didn't have a custom observer name saved."
    return "I've cleared my custom name."


# ============================================================
# PREFERENCE HANDLERS
# ============================================================

def find_known_genre(value):
    lowered = value.casefold()
    prefs = memory_mgr.memory["preferences"]
    for category in ("book_genres", "music_genres"):
        for genre in prefs.get(category, []):
            if re.search(r"(?<!\w)" + re.escape(str(genre).casefold()) + r"(?!\w)", lowered):
                return str(genre), category
    return None, None


def _extract_preference_request(message):
    text = message.strip()
    negative_match = re.search(
        r"\b(?:i\s+(?:do\s+not\s+like|don't\s+like|dislike|hate)|"
        r"i\s+am\s+not\s+interested\s+in|i'm\s+not\s+into)\s+(.+)$",
        text, re.I
    )
    positive_match = re.search(
        r"\b(?:i\s+(?:really\s+)?(?:like|love|enjoy|prefer|am\s+interested\s+in|am\s+into)|"
        r"i'm\s+(?:really\s+)?(?:interested\s+in|into)|"
        r"remember\s+(?:that\s+)?i\s+(?:like|love|enjoy|prefer))\s+(.+)$",
        text, re.I
    )
    if not negative_match and not positive_match:
        return None, None

    is_negative = negative_match is not None
    value = clean_value((negative_match or positive_match).group(1))
    return is_negative, value


def _preference_genre(value):
    lowered = value.casefold()
    book_context = bool(re.search(r"\b(book|books|novel|novels|reading|fiction|horror|sci-fi|scifi|fantasy|mystery|thriller)\b", lowered))
    music_context = bool(re.search(r"\b(music|song|songs|artist|artists|band|bands|album|albums|rock|pop|jazz|classical)\b", lowered))
    genre, category = find_known_genre(value)
    cleaned_genre = re.sub(
        r"\b(?:books?|novels?|reading|music|songs?|artists?|bands?|albums?)\b",
        " ", value, flags=re.I
    )
    cleaned_genre = clean_value(cleaned_genre)
    if genre is None and cleaned_genre:
        category = "music_genres" if music_context else "book_genres"
        genre = cleaned_genre
    return genre, category


def _save_genre_preference(genre, category, is_negative):
    prefs = memory_mgr.memory["preferences"]
    with PROCESS_LOCK:
        if is_negative:
            if genre.casefold() not in [str(item).casefold() for item in prefs["disliked_genres"]]:
                prefs["disliked_genres"].append(genre)
            for key in ("book_genres", "music_genres"):
                prefs[key] = [
                    item for item in prefs[key]
                    if str(item).casefold() != genre.casefold()
                ]
            memory_mgr.save_memory()
            return f"I'll remember that you dislike {genre}."

        if genre.casefold() not in [str(item).casefold() for item in prefs[category]]:
            prefs[category].append(genre)
        prefs["disliked_genres"] = [
            item for item in prefs["disliked_genres"]
            if str(item).casefold() != genre.casefold()
        ]
        memory_mgr.save_memory()
    label = "book" if category == "book_genres" else "music"
    return f"I'll remember that you enjoy {genre} {label}."


def _save_interest_preference(value):
    interest = re.sub(
        r"\b(?:books?|novels?|reading|music|songs?|artists?|bands?|albums?)\b",
        " ", value, flags=re.I
    )
    interest = clean_value(interest)
    if not interest or len(interest.split()) > 5:
        return "I couldn't identify a concise interest. Try saying, 'I am interested in astronomy'."

    prefs = memory_mgr.memory["preferences"]
    with PROCESS_LOCK:
        if interest.casefold() not in [str(item).casefold() for item in prefs["interests"]]:
            prefs["interests"].append(interest)
            memory_mgr.save_memory()
            return f"I'll remember that you're interested in {interest}."
    return f"I already have {interest} in your interests."


def update_preferences_from_message(message):
    # Preserve the original eager validation of the preferences structure.
    _ = memory_mgr.memory["preferences"]
    is_negative, value = _extract_preference_request(message)
    if is_negative is None:
        return (
            "Tell me what you'd like me to remember. For example, "
            "'I enjoy astronomy' or 'I dislike horror books'."
        )
    if not value:
        return "What preference would you like me to remember?"

    genre, category = _preference_genre(value)
    if genre:
        return _save_genre_preference(genre, category, is_negative)
    if is_negative:
        return "I can currently save disliked book or music genres. Which genre did you mean?"
    return _save_interest_preference(value)

def get_preferences_summary():
    with PROCESS_LOCK:
        prof = memory_mgr.memory["user_profile"]
        prefs = memory_mgr.memory["preferences"]
        location = prof.get("location", {})
        saved_location = (
            f"{location.get('city', 'Unknown')}, {location.get('country', 'Unknown')}"
            if location.get("city") else "None saved"
        )

        def display(items):
            return ", ".join(str(item) for item in items) if items else "None saved"

        return (
            "Here are the preferences I have saved:\n"
            f"Name: {prof.get('preferred_name') or 'None saved'}\n"
            f"Form of address: {prof.get('honorific') or 'None saved'}\n"
            f"Observer name: {prof.get('observer_name') or 'None saved'}\n"
            f"Location: {saved_location}\n"
            f"Interests: {display(prefs.get('interests', []))}\n"
            f"Book genres: {display(prefs.get('book_genres', []))}\n"
            f"Music genres: {display(prefs.get('music_genres', []))}\n"
            f"Disliked genres: {display(prefs.get('disliked_genres', []))}"
        )


def clear_saved_preferences():
    with PROCESS_LOCK:
        prefs = memory_mgr.memory["preferences"]
        prefs["interests"] = []
        prefs["book_genres"] = []
        prefs["music_genres"] = []
        prefs["disliked_genres"] = []
        memory_mgr.save_memory()
    return (
        "I've cleared your saved interests and genre preferences. "
        "Your name, observer name, and location are unchanged."
    )


# ============================================================
# NAME AND FORM-OF-ADDRESS HANDLERS
# ============================================================

HONORIFICS = {
    "sir": "sir",
    "madam": "madam",
    "ma'am": "madam",
    "maam": "madam",
    "mam": "madam",
}
HONORIFIC_REGEX = r"sir|madam|ma'am|maam|mam"
ADDRESS_CHANCE = 0.25

_NAME_LEAD = (
    r"^(?:(?:hi|hey|hello|ok|okay|well|actually|so|oh|yes|no|"
    r"from\s+now\s+on|going\s+forward)[\s,!.]+)*"
    r"(?:(?:please|just|you\s+can|can\s+you|could\s+you|would\s+you|feel\s+free\s+to|"
    r"remember\s+to|i\s+want\s+you\s+to|i\s+would\s+like\s+you\s+to|i'd\s+like\s+you\s+to)\s+)*"
)

NAME_UPDATE_PATTERNS = [
    re.compile(_NAME_LEAD + r"(?:remember|save|set|change|update|store)\s+(?:that\s+)?my\s+name\s+(?:is|to|as)\s+(.+)$", re.I),
    re.compile(_NAME_LEAD + r"my\s+name(?:\s+is|'s)\s+(.+)$", re.I),
    re.compile(_NAME_LEAD + r"(?:address|refer\s+to|introduce)\s+me\s+as\s+(.+)$", re.I),
    re.compile(
        _NAME_LEAD + r"call\s+me\s+(?!(?:a|an|the|back|later|when|if|at|tomorrow|tonight|now|maybe)\b)(.+)$",
        re.I
    ),
    re.compile(
        _NAME_LEAD + r"(?:i\s+am\s+called|i'm\s+called|i\s+go\s+by|"
        r"(?:they|everyone|people|friends|family)\s+call\s+me)\s+(.+)$",
        re.I
    ),
]

NAME_REFERENCE = re.compile(
    r"\b(?:my\s+(?:saved\s+|stored\s+)?name|form\s+of\s+address|"
    r"what\s+(?:do|should)\s+you\s+call\s+me|what\s+am\s+i\s+called|"
    r"how\s+(?:do|should)\s+you\s+(?:address|call|refer\s+to)\s+me|"
    r"who\s+am\s+i|who\s+i\s+am|(?:address|refer\s+to)\s+me|"
    r"(?:stop|quit)\s+(?:calling|addressing)\s+me|(?:stop|quit)\s+using\s+my\s+name|"
    r"(?:don't|do\s+not)\s+(?:call|address)\s+me|"
    r"forget\s+(?:what\s+you\s+call\s+me|how\s+to\s+address\s+me))\b",
    re.I
)

_NAME_TRAILERS = re.compile(
    r"(?:\s+(?:from\s+now\s+on|from\s+here\s+on|going\s+forward|in\s+future|"
    r"in\s+the\s+future|instead|please|thanks|thank\s+you|okay|ok))+\s*$",
    re.I
)
_NAME_VALID = re.compile(r"^[^\W\d_][\w'.\-]*(?:\s[^\W\d_][\w'.\-]*){0,2}$")
_NAME_REJECT = {
    "a", "an", "the", "what", "who", "you", "it", "that", "this",
    "not", "nothing", "something", "myself", "me", "i",
}


def _normalise(message):
    return message.strip().replace("\u2019", "'")


def is_name_update_request(message):
    text = _normalise(message)
    return any(pattern.match(text) for pattern in NAME_UPDATE_PATTERNS)


def _first_pattern_match(patterns, text):
    for pattern in patterns:
        match = pattern.match(text)
        if match:
            return match
    return None


def _split_name_candidate(raw):
    """Split 'Alex, sir' into the candidate name and whatever follows it."""
    first = re.split(
        r"\s*[,;!?]\s*|\s+(?:and|but|so|because|since)\s+", raw, maxsplit=1, flags=re.I
    )[0]
    candidate = clean_value(_NAME_TRAILERS.sub("", first), 40)
    return candidate, raw[len(first):]


def _is_valid_name(candidate):
    return bool(_NAME_VALID.match(candidate)) and candidate.casefold() not in _NAME_REJECT


def _display_name(candidate):
    return candidate.title() if candidate.islower() or candidate.isupper() else candidate


def _honorific_in(text):
    found = re.search(rf"\b({HONORIFIC_REGEX})\b", text, re.I)
    return HONORIFICS[found.group(1).casefold()] if found else ""


def extract_name_request(message):
    match = _first_pattern_match(NAME_UPDATE_PATTERNS, _normalise(message))
    if not match:
        return "", ""

    candidate, remainder = _split_name_candidate(match.group(1))
    if not candidate or re.search(r"\bor\b", candidate, re.I):
        return "", ""
    if candidate.casefold() in HONORIFICS:
        return "", HONORIFICS[candidate.casefold()]
    if not _is_valid_name(candidate):
        return "", ""
    return _display_name(candidate), _honorific_in(remainder)


def _save_name_profile(name, honorific):
    """Store whichever parts were given and return the previously saved name."""
    with PROCESS_LOCK:
        prof = memory_mgr.memory["user_profile"]
        previous = prof.get("preferred_name", "")
        if name:
            prof["preferred_name"] = name
        if honorific:
            prof["honorific"] = honorific
        memory_mgr.save_memory()
    return previous


def _name_saved_reply(name, honorific, previous):
    if name and honorific:
        return (
            f"Pleasure to meet you, {name}. I'll call you {name}, "
            f"and {honorific} when the occasion calls for it."
        )
    if not name:
        return f"Of course. I'll address you as {honorific}."
    if previous and previous.casefold() != name.casefold():
        return f"Understood, I'll call you {name} from now on."
    return f"Nice to meet you, {name}! I'll remember that."


def update_name_from_message(message):
    name, honorific = extract_name_request(message)
    if not name and not honorific:
        return "I didn't catch that. Try 'My name is Alex' or 'Call me sir'."

    previous = _save_name_profile(name, honorific)
    return _name_saved_reply(name, honorific, previous)


def get_saved_name():
    with PROCESS_LOCK:
        prof = memory_mgr.memory["user_profile"]
        name = prof.get("preferred_name", "")
        honorific = prof.get("honorific", "")

    if name and honorific:
        return f"Your name is {name}, and I address you as {honorific} when I'm being formal."
    if name:
        return f"Your name is {name}."
    if honorific:
        return f"I don't have your name, but I address you as {honorific}."
    return "I don't have your name saved yet. Tell me with 'My name is ...' or 'Call me ...'."


def _clear_targets(message):
    """Decide what to forget. A bare request clears both; naming one part clears only that part."""
    text = _normalise(message).casefold()
    mentions_honorific = bool(re.search(rf"\b(?:{HONORIFIC_REGEX})\b", text))
    mentions_name = bool(re.search(r"\bname\b", text))
    return (not mentions_honorific or mentions_name,
            not mentions_name or mentions_honorific)


def _clear_name_profile(clear_name, clear_honorific):
    """Blank the chosen fields and report whether each one had a value."""
    with PROCESS_LOCK:
        prof = memory_mgr.memory["user_profile"]
        had_name = bool(prof.get("preferred_name"))
        had_honorific = bool(prof.get("honorific"))
        if clear_name:
            prof["preferred_name"] = ""
        if clear_honorific:
            prof["honorific"] = ""
        memory_mgr.save_memory()
    return had_name, had_honorific


def clear_saved_name(message=""):
    clear_name, clear_honorific = _clear_targets(message)
    had_name, had_honorific = _clear_name_profile(clear_name, clear_honorific)

    cleared = []
    if clear_name and had_name:
        cleared.append("your name")
    if clear_honorific and had_honorific:
        cleared.append("your form of address")
    if not cleared:
        return "I didn't have that saved, so there's nothing to clear."
    return f"I've forgotten {' and '.join(cleared)}."


def address_user(formal=None):
    with PROCESS_LOCK:
        prof = memory_mgr.memory["user_profile"]
        name = prof.get("preferred_name", "")
        honorific = prof.get("honorific", "")

    if name and honorific:
        use_honorific = formal if formal is not None else random.random() < 0.35
        return honorific.capitalize() if use_honorific else name
    if honorific:
        return honorific.capitalize()
    return name


def append_address(text, address):
    if not address:
        return text
    stripped = text.rstrip()
    ending = re.search(r"[.!?]+$", stripped)
    ending = ending.group(0) if ending else ""
    body = stripped[:len(stripped) - len(ending)]
    return f"{body}, {address}{ending or '.'}"


def _is_short_single_sentence(reply):
    if not isinstance(reply, str) or "\n" in reply or len(reply) > 80:
        return False
    return bool(re.search(r"[.!?]$", reply.strip())) and len(re.findall(r"[.!?]", reply)) <= 1


def personalize_reply(reply):
    if not _is_short_single_sentence(reply) or random.random() >= ADDRESS_CHANCE:
        return reply

    address = address_user()
    if not address or address.casefold() in reply.casefold():
        return reply
    return append_address(reply, address)


# ============================================================
# LOCATION HANDLERS
# ============================================================

def get_saved_location():
    with PROCESS_LOCK:
        location = memory_mgr.memory["user_profile"].get("location", {})
        city = location.get("city")
        country = location.get("country")
        if not city or not country:
            return "I don't currently have a location saved."
        return f"Your saved location is {city}, {country}."


def _extract_location_place(message):
    patterns = [
        r"\b(?:remember|save|set|change|update)\s+(?:that\s+)?(?:my\s+)?location"
        r"(?:\s+is|\s+to|\s+as)\s+(.+)$",
        r"\bmy\s+location\s+is\s+(.+)$",
        r"\b(?:i\s+live\s+in|i'm\s+based\s+in|i\s+am\s+based\s+in)\s+(.+)$"
    ]
    for pattern in patterns:
        match = re.search(pattern, message.strip(), re.I)
        if match:
            return clean_value(match.group(1))
    return None


def _select_location_result(results, requested_filter):
    if not results:
        return None
    if not requested_filter:
        return results[0]
    matches = [
        result for result in results
        if requested_filter.casefold() in result.get("country", "").casefold()
        or requested_filter.casefold() in result.get("country_code", "").casefold()
        or requested_filter.casefold() in result.get("admin1", "").casefold()
    ]
    return matches[0] if matches else results[0]


def _lookup_location(city):
    response = requests.get(
        "https://geocoding-api.open-meteo.com/v1/search",
        params={"name": city, "count": 10, "language": "en", "format": "json"},
        headers=HEADERS,
        timeout=10
    )
    response.raise_for_status()
    return response.json().get("results", [])


def _save_location_result(selected, city, requested_filter):
    new_location = {
        "city": selected.get("name", city),
        "country": selected.get("country") or selected.get("admin1") or requested_filter or "",
        "latitude": selected["latitude"],
        "longitude": selected["longitude"]
    }
    with PROCESS_LOCK:
        memory_mgr.memory["user_profile"]["location"] = new_location
        memory_mgr.save_memory()
    return new_location


def update_location_from_message(message):
    place = _extract_location_place(message)
    if not place:
        return "Tell me the city you'd like me to save, for example, 'Save my location as London' or 'I live in London, England'."

    parts = [part.strip() for part in place.split(",")]
    if len(parts) > 2 or not parts[0]:
        return "Please use the format 'City, Country' or just provide the city name."
    city = parts[0]
    requested_filter = parts[1] if len(parts) == 2 else None

    try:
        results = _lookup_location(city)
        if not results:
            return f"I couldn't find a location called {city}."
        selected = _select_location_result(results, requested_filter)
        new_location = _save_location_result(selected, city, requested_filter)
        return (
            f"Location updated successfully. I'll now use "
            f"{new_location['city']}, {new_location['country']} "
            "for weather and location-based features."
        )
    except requests.RequestException as error:
        print("Location lookup error:", error)
        return "I couldn't look up that location right now. Please check your connection and try again."
    except (KeyError, ValueError, TypeError) as error:
        print("Location data error:", error)
        return "I found the location, but couldn't retrieve its coordinates."


# ============================================================
# ROBUST WINDOW MANAGEMENT (MINIMIZE / MAXIMIZE / LIST)
# ============================================================

SW_MINIMIZE = 6
SW_MAXIMIZE = 3
SW_RESTORE = 9

def _get_window_long(hwnd, index):
    user32 = ctypes.windll.user32
    if hasattr(user32, "GetWindowLongPtrW"):
        return user32.GetWindowLongPtrW(hwnd, index)
    return user32.GetWindowLongW(hwnd, index)

def _get_valid_windows():
    user32 = ctypes.windll.user32
    windows = []
    
    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def enum_cb(hwnd, lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        buff = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buff, length + 1)
        title = buff.value.strip()
        if not title:
            return True
            
        # Exclude tool windows (WS_EX_TOOLWINDOW = 0x00000080)
        try:
            ex_style = _get_window_long(hwnd, -20)
            if ex_style & 0x00000080:
                return True
        except Exception:
            pass
            
        # Exclude background/overlay/creature script windows to prevent timeouts/freezing
        lower = title.casefold()
        if any(term in lower for term in ["creature", "autohotkey", "ahk", "default ime", "msctfime"]):
            return True
            
        windows.append({"hwnd": hwnd, "title": title})
        return True

    user32.EnumWindows(enum_cb, 0)
    return windows

def custom_list_windows():
    wins = _get_valid_windows()
    if not wins:
        return "No open application windows found."
    return "Open windows:\n" + "\n".join(f"- {w['title']}" for w in wins)

def custom_minimize_all():
    user32 = ctypes.windll.user32
    wins = _get_valid_windows()
    count = 0
    for w in wins:
        try:
            style = _get_window_long(w["hwnd"], -16) # GWL_STYLE
            if style & 0x00010000: # WS_MINIMIZEBOX
                user32.ShowWindow(w["hwnd"], SW_MINIMIZE)
                count += 1
        except Exception:
            pass
    return f"Minimized {count} windows."

def custom_maximize_all():
    user32 = ctypes.windll.user32
    wins = _get_valid_windows()
    count = 0
    for w in wins:
        try:
            style = _get_window_long(w["hwnd"], -16) # GWL_STYLE
            if style & 0x00020000: # WS_MAXIMIZEBOX
                user32.ShowWindow(w["hwnd"], SW_MAXIMIZE)
                count += 1
        except Exception:
            pass
    return f"Maximized {count} windows."

_ALL_WINDOWS_RE = re.compile(
    r"^(?:all|everything|every\s+(?:single\s+)?(?:windows?|apps?|thing)|all\s+(?:of\s+)?(?:my\s+|the\s+)?(?:open\s+)?(?:windows|apps|applications)"
    r"|all\s+of\s+them|them\s+all|everything\s+else)$", re.I)


def _window_target(query, verbs):
    """'please minimise the chrome window' -> 'chrome'."""
    value = re.sub(rf"^(?:please\s+)?(?:{verbs})\b\s*", "", str(query).strip(), flags=re.I)
    value = re.sub(r"^(?:(?:the|my|this|that|our|window|windows|for|of|up)\s+)+", "", value, flags=re.I)
    value = re.sub(r"\s+(?:window|windows|app|application|please)$", "", value, flags=re.I)
    return value.strip(" ,.;:-")


def custom_minimize_window(query):
    query = _window_target(query, r"minimi[sz]e|min")
    if not query or _ALL_WINDOWS_RE.match(query):
        return custom_minimize_all()
        
    wins = _get_valid_windows()
    if not wins:
        return "No open windows found to minimize."
        
    titles = [w["title"] for w in wins]
    match = process.extractOne(query, titles, scorer=fuzz.partial_ratio, score_cutoff=60)
    if not match:
        return f"I couldn't find an open window matching '{query}'."
        
    matched_title = match[0]
    target_win = next(w for w in wins if w["title"] == matched_title)
    
    try:
        user32 = ctypes.windll.user32
        style = _get_window_long(target_win["hwnd"], -16)
        if not (style & 0x00010000):
            return f"'{matched_title}' cannot be minimized."
        user32.ShowWindow(target_win["hwnd"], SW_MINIMIZE)
        return f"Minimized '{matched_title}'."
    except Exception as e:
        return f"Could not minimize '{matched_title}': {e}"

def custom_maximize_window(query):
    query = _window_target(query, r"maximi[sz]e|max")
    if not query or _ALL_WINDOWS_RE.match(query):
        return custom_maximize_all()
        
    wins = _get_valid_windows()
    if not wins:
        return "No open windows found to maximize."
        
    titles = [w["title"] for w in wins]
    match = process.extractOne(query, titles, scorer=fuzz.partial_ratio, score_cutoff=60)
    if not match:
        return f"I couldn't find an open window matching '{query}'."
        
    matched_title = match[0]
    target_win = next(w for w in wins if w["title"] == matched_title)
    
    try:
        user32 = ctypes.windll.user32
        style = _get_window_long(target_win["hwnd"], -16)
        if not (style & 0x00020000):
            return f"'{matched_title}' cannot be maximized."
        user32.ShowWindow(target_win["hwnd"], SW_MAXIMIZE)
        return f"Maximized '{matched_title}'."
    except Exception as e:
        return f"Could not maximize '{matched_title}': {e}"


# ============================================================
# RIVESCRIPT & INTENT ROUTER INITIALISATION
# ============================================================

rs = RiveScript(utf8=True)
brain_dir = BASE_DIR / "brain"

if brain_dir.exists():
    rs.load_directory(str(brain_dir))
    rs.sort_replies()
else:
    print("Warning: brain directory not found.")


def sync_rivescript_user():
    with PROCESS_LOCK:
        prof = memory_mgr.memory["user_profile"]
        name = prof.get("preferred_name", "")
        honorific = prof.get("honorific", "")
        obs_name = prof.get("observer_name", "")

    rs.set_uservar("localuser", "name", name or "undefined")
    rs.set_uservar("localuser", "honorific", honorific.capitalize() if honorific else "undefined")
    rs.set_uservar("localuser", "address", address_user(formal=False) or "undefined")
    rs.set_uservar("localuser", "botname", obs_name or "undefined")


router = IntentRouter({
    "is_observer_update_request": is_observer_update_request,
    "observer_reference_re": OBSERVER_REFERENCE,
    "is_name_update_request": is_name_update_request,
    "name_reference_re": NAME_REFERENCE,
})


# ============================================================
# WEATHER - OPEN METEO (CURRENT + 7-DAY FORECAST)
# ============================================================

WMO_WEATHER_CODES = {
    0: "clear skies", 1: "mainly clear skies", 2: "partly cloudy skies", 3: "overcast skies",
    45: "fog", 48: "depositing rime fog",
    51: "light drizzle", 53: "moderate drizzle", 55: "dense drizzle",
    61: "slight rain", 63: "moderate rain", 65: "heavy rain",
    71: "slight snowfall", 73: "moderate snowfall", 75: "heavy snowfall", 77: "snow grains",
    80: "slight rain showers", 81: "moderate rain showers", 82: "violent rain showers",
    85: "slight snow showers", 86: "heavy snow showers",
    95: "a thunderstorm", 96: "a thunderstorm with slight hail", 99: "a thunderstorm with heavy hail",
}

WEEKDAYS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
}


def _weekday_weather_target(text):
    for day_name, target_weekday in WEEKDAYS.items():
        if not re.search(rf"\b(?:on\s+|this\s+|next\s+)?{day_name}\b", text):
            continue
        today_weekday = datetime.now().weekday()
        offset = (target_weekday - today_weekday) % 7
        if offset == 0:
            if re.search(rf"\b(?:next|on)\s+{day_name}\b", text):
                offset = 7
            else:
                return "current", None
        return "day", offset
    return None


def _parse_weather_target(message):
    text = message.casefold().strip()
    if not text:
        return "current", None
    if re.search(r"\b(?:next\s+week|this\s+week|7[\s-]?day|seven[\s-]?day|weekly)\b", text):
        return "week", None
    if re.search(r"\b(?:tmr|tmrw|tomorrow)\b", text):
        return "day", 1

    in_days = re.search(r"\bin\s+(\d+)\s+days?\b", text)
    if in_days:
        offset = int(in_days.group(1))
        if offset == 0:
            return "current", None
        if 1 <= offset <= 7:
            return "day", offset
        return "out_of_range", None

    weekday_target = _weekday_weather_target(text)
    return weekday_target if weekday_target is not None else ("current", None)


def _format_current_weather(data, city):
    condition = WMO_WEATHER_CODES.get(data.get("weather_code"), "varied conditions")
    return (
        f"It's currently {data['temperature_2m']} degrees Celsius with {condition} "
        f"in {city}. It feels like {data['apparent_temperature']} degrees, "
        f"with {data['relative_humidity_2m']}% humidity and "
        f"wind speeds of {data['wind_speed_10m']} kilometres per hour."
    )


def _format_daily_weather(daily, offset, city):
    dt = datetime.strptime(daily["time"][offset], "%Y-%m-%d")
    day_label = "Tomorrow" if offset == 1 else dt.strftime("%A (%b %d)")
    condition = WMO_WEATHER_CODES.get(daily["weather_code"][offset], "varied conditions")
    return (
        f"{day_label} in {city}, expect {condition} with a high of "
        f"{daily['temperature_2m_max'][offset]}°C, a low of {daily['temperature_2m_min'][offset]}°C, "
        f"and a {daily['precipitation_probability_max'][offset]}% chance of precipitation."
    )


def _format_week_weather(daily, city):
    lines = [f"Here is the 7-day forecast for {city}:"]
    for i in range(1, min(8, len(daily["time"]))):
        dt = datetime.strptime(daily["time"][i], "%Y-%m-%d")
        day_name = "Tomorrow" if i == 1 else dt.strftime("%A")
        condition = WMO_WEATHER_CODES.get(daily["weather_code"][i], "varied conditions")
        lines.append(
            f"- {day_name}: {condition.capitalize()}, {daily['temperature_2m_min'][i]}°C to "
            f"{daily['temperature_2m_max'][i]}°C ({daily['precipitation_probability_max'][i]}% chance of rain)"
        )
    return "\n".join(lines)


def get_weather(message="", force_today=False):
    with PROCESS_LOCK:
        location = dict(memory_mgr.memory["user_profile"].get("location", {}))

    latitude = location.get("latitude")
    longitude = location.get("longitude")
    city = location.get("city", "your location")
    if latitude is None or longitude is None:
        return "Please tell me which city and country to use for your weather."

    mode, offset = ("current", None) if force_today else _parse_weather_target(message)
    if mode == "out_of_range":
        return "I can only provide weather forecasts up to 7 days ahead."

    try:
        if mode == "current":
            response = requests.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": latitude, "longitude": longitude,
                    "current": [
                        "temperature_2m", "relative_humidity_2m",
                        "apparent_temperature", "precipitation",
                        "weather_code", "wind_speed_10m"
                    ]
                },
                timeout=10
            )
            response.raise_for_status()
            return _format_current_weather(response.json()["current"], city)

        response = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": latitude, "longitude": longitude,
                "daily": ["weather_code", "temperature_2m_max", "temperature_2m_min", "precipitation_probability_max"],
                "timezone": "auto", "forecast_days": 8
            },
            timeout=10
        )
        response.raise_for_status()
        daily = response.json()["daily"]

        if mode == "day":
            return _format_daily_weather(daily, offset, city)

        return _format_week_weather(daily, city)

    except Exception as error:
        print("Weather error:", error)
        return "I couldn't retrieve the weather right now. Please check your internet connection."


# ============================================================
# NEWS, FACTS, JOKES, RIDDLES, WIKIPEDIA, RECOMMENDATIONS
# ============================================================

def get_news():
    import xml.etree.ElementTree as ET
    feeds = [
        "https://feeds.bbci.co.uk/news/world/rss.xml",
        "https://feeds.bbci.co.uk/news/technology/rss.xml"
    ]
    headlines = []
    for feed in feeds:
        try:
            response = requests.get(feed, headers=HEADERS, timeout=10)
            response.raise_for_status()
            root = ET.fromstring(response.content)
            for item in root.findall(".//item")[:5]:
                title = item.findtext("title")
                if title:
                    headlines.append(title)
        except Exception as error:
            print("RSS error:", error)

    if not headlines:
        return "I couldn't retrieve the latest news right now. Please check your internet connection."
    return "Here are some recent headlines:\n" + "\n".join(f"- {title}" for title in headlines[:5])


def get_fact():
    try:
        response = requests.get(
            "https://uselessfacts.jsph.pl/api/v2/facts/random",
            params={"language": "en"}, headers={"Accept": "application/json", **HEADERS}, timeout=10
        )
        response.raise_for_status()
        data = response.json()
        fact_text = str(data.get("text") or data.get("fact") or "").strip()
        if fact_text:
            return f"Did you know? {fact_text}"
    except Exception as error:
        print("Useless Facts API error:", error)

    try:
        response = requests.get("https://factfacts.com/api.php", headers=HEADERS, timeout=10)
        response.raise_for_status()
        fact_text = str((response.json().get("fact") or {}).get("text", "")).strip()
        if fact_text:
            return f"Did you know? {fact_text}"
    except Exception as error:
        print("FactFacts API error:", error)

    return "I couldn't retrieve a random fact right now. Please check your connection and try again."


def _fetch_joke_api():
    """Return a JokeAPI joke, or None when the provider has no usable result."""
    response = requests.get("https://v2.jokeapi.dev/joke/Any", params={"safe-mode": ""}, headers=HEADERS, timeout=10)
    response.raise_for_status()
    data = response.json()
    if data.get("error"):
        return None
    if data.get("type") == "single" and data.get("joke"):
        return str(data["joke"]).strip()
    if data.get("type") == "twopart" and data.get("setup") and data.get("delivery"):
        return f"{data['setup'].strip()}\n{data['delivery'].strip()}"
    return None


def _fetch_dad_joke():
    """Return a dad joke, or None when the provider has no usable result."""
    response = requests.get("https://icanhazdadjoke.com/", headers={"Accept": "application/json", **HEADERS}, timeout=10)
    response.raise_for_status()
    joke_text = str(response.json().get("joke", "")).strip()
    return joke_text or None


def get_joke():
    try:
        joke = _fetch_joke_api()
        if joke:
            return joke
    except Exception as error:
        print("JokeAPI error:", error)

    try:
        joke = _fetch_dad_joke()
        if joke:
            return joke
    except Exception as error:
        print("DadJoke API error:", error)

    return "I couldn't fetch a joke right now. Please check your connection and try again."


current_riddle = None


def _generate_riddle_hint(answer):
    cleaned = normalise_guess(answer)
    words = cleaned.split()
    if not words:
        return "Think carefully about the wording of the riddle."
    first_letter = words[0][0].upper()
    if len(words) == 1:
        return f"Here's a hint: the answer is a single word with {len(words[0])} letters, starting with '{first_letter}'."
    return f"Here's a hint: the answer has {len(words)} words, and the first word starts with '{first_letter}'."


def get_riddle():
    global current_riddle
    try:
        response = requests.get("https://riddles-api.vercel.app/random", headers=HEADERS, timeout=10)
        response.raise_for_status()
        data = response.json()
        question = str(data.get("riddle", "")).strip()
        answer = str(data.get("answer", "")).strip()
        if question and answer:
            current_riddle = {"question": question, "answer": answer, "hint": _generate_riddle_hint(answer)}
            return current_riddle["question"]
    except Exception as error:
        print("Riddle API error:", error)
    return "I couldn't fetch a riddle right now. Please check your connection and try again."


def normalise_guess(text):
    text = str(text).casefold().replace("\u2019", "'").strip(" \t\r\n.,!?;:\"'")
    text = re.sub(
        r"^(?:(?:ok|okay|um|hmm|well|so)[\s,]+)*"
        r"(?:(?:the|my)\s+answer\s+(?:to\s+(?:the|this)\s+riddle\s+)?(?:is|would\s+be|might\s+be)|answer\s*:)\s*",
        "", text
    )
    text = re.sub(
        r"^(?:i\s+(?:think|guess|bet|reckon)\s+(?:it'?s\s+|it\s+is\s+)?|could\s+it\s+be\s+|"
        r"it\s+(?:must|might|could)\s+be\s+|is\s+it\s+|maybe\s+|perhaps\s+|it'?s\s+|it\s+is\s+)",
        "", text
    )
    text = re.sub(r"^(?:a|an|the)\s+", "", text)
    return text.strip(" \t\r\n.,!?;:\"'")


def check_riddle(message):
    global current_riddle
    if not current_riddle:
        return "I haven't asked you a riddle yet."
    answer = current_riddle["answer"]
    if fuzz.ratio(normalise_guess(message), normalise_guess(answer)) >= 80:
        current_riddle = None
        return "Correct! Well done."
    return "Not quite! Try again, or ask me for a hint."


def reveal_riddle_answer():
    global current_riddle
    if not current_riddle:
        return "There isn't an active riddle."
    answer = current_riddle.get("answer", "I don't know!")
    current_riddle = None
    return f"The answer was: {answer}. The riddle has been cleared!"


_WIKI_LEADS = [
    r"(?:hey|hi|hello|ok|okay|so|um|please)\b[\s,]*",
    r"(?:can|could|would|will)\s+you\s+(?:please\s+)?",
    r"(?:do\s+you\s+know|i\s+(?:want|would\s+like|need)\s+to\s+(?:know|learn))\s+(?:about\s+)?",
    r"(?:what|who|where|when)(?:'s|s|\s+is|\s+are|\s+was|\s+were)(?:\s+|$)",
    r"what\s+does(?:\s+|$)",
    r"(?:what|who)\s+(?=(?:a|an|the)\s)",
    r"(?:tell|teach)\s+me\s+(?:more\s+)?about(?:\s+|$)",
    r"(?:explain|describe|define|look\s+up|search(?:\s+for)?|wiki(?:pedia)?(?:\s+search)?)(?:\s+|$)",
    r"(?:give\s+me\s+)?(?:info|information)\s+(?:on|about)(?:\s+|$)",
    r"(?:the\s+)?(?:meaning|definition)\s+of(?:\s+|$)",
]
_WIKI_TRAILERS = r"(?:\s+(?:mean|to\s+me|for\s+me|please|on\s+wikipedia))+$"


def extract_wikipedia_topic(message):
    topic = message.strip().replace("\u2019", "'")
    stripped_any = False
    changed = True
    while changed:
        changed = False
        for lead in _WIKI_LEADS:
            new_topic = re.sub(r"^" + lead, "", topic, flags=re.I)
            if new_topic != topic:
                topic, changed, stripped_any = new_topic, True, True
    if stripped_any:
        topic = re.sub(r"^(?:a|an|the)\s+", "", topic, flags=re.I)
    topic = topic.strip(" ?.!,")
    if stripped_any:
        topic = re.sub(r"\s+(?:is|are)$", "", topic, flags=re.I)
    topic = re.sub(_WIKI_TRAILERS, "", topic, flags=re.I)
    return topic.strip(" ?.!,")


def fetch_wikipedia_summary(title):
    url = "https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title.replace(" ", "_"), safe="")
    response = requests.get(url, headers=HEADERS, timeout=10)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json().get("extract") or ""


def find_wikipedia_title(topic):
    response = requests.get(
        "https://en.wikipedia.org/w/rest.php/v1/search/title",
        params={"q": topic, "limit": 1}, headers=HEADERS, timeout=10
    )
    response.raise_for_status()
    pages = response.json().get("pages", [])
    return pages[0].get("key") if pages else None


def search_wikipedia(message):
    topic = extract_wikipedia_topic(message)
    if not topic:
        return "What topic would you like to learn about?"
    try:
        extract = fetch_wikipedia_summary(topic)
        if extract is None:
            title = find_wikipedia_title(topic)
            if title:
                extract = fetch_wikipedia_summary(title)
        if extract is None:
            return f"I couldn't find '{topic}' on Wikipedia."
        if not extract:
            return "I found the page, but couldn't retrieve a summary."
        return extract[:1500]
    except Exception as error:
        print("Wikipedia error:", error)
        return "I couldn't access Wikipedia right now. Please check your internet connection."


def recommend_book(message):
    with PROCESS_LOCK:
        prefs = memory_mgr.memory["preferences"]
        disliked = {str(item).casefold() for item in prefs.get("disliked_genres", [])}
        genres = [item for item in prefs.get("book_genres", []) if str(item).casefold() not in disliked]

    requested = next((genre for genre in genres if genre.casefold() in message.casefold()), None)
    if not requested:
        requested = random.choice(genres) if genres else "fiction"

    try:
        response = requests.get(
            "https://openlibrary.org/search.json",
            params={"subject": requested, "limit": 10, "fields": "title,author_name,first_publish_year"},
            timeout=10
        )
        response.raise_for_status()
        books = response.json().get("docs", [])
        if not books:
            return f"I couldn't find any books matching {requested}."
        book = random.choice(books)
        title = book.get("title", "Unknown title")
        author = (book.get("author_name") or ["Unknown author"])[0]
        return f"I recommend {title} by {author} (via Open Library)."
    except Exception as error:
        print("Book error:", error)
        return "I couldn't retrieve book recommendations right now."


def recommend_music(message):
    with PROCESS_LOCK:
        prefs = memory_mgr.memory["preferences"]
        disliked = {str(item).casefold() for item in prefs.get("disliked_genres", [])}
        genres = [item for item in prefs.get("music_genres", []) if str(item).casefold() not in disliked]

    requested = next((genre for genre in genres if genre.casefold() in message.casefold()), None)
    if not requested:
        requested = random.choice(genres) if genres else "rock"

    try:
        response = requests.get(
            "https://musicbrainz.org/ws/2/artist/",
            params={"query": f'tag:"{requested}"', "fmt": "json", "limit": 20},
            headers=HEADERS, timeout=10
        )
        response.raise_for_status()
        artists = response.json().get("artists", [])
        if not artists:
            return f"I couldn't find artists associated with {requested}."
        artist = random.choice(artists)
        return f"You might enjoy {artist['name']} — they're associated with {requested} music."
    except Exception as error:
        print("Music error:", error)
        return "I couldn't retrieve music recommendations right now."


# ============================================================
# CALCULATOR, BRIEFING, AND APP / FILE LAUNCHER
# ============================================================

class CalcError(Exception):
    """A calculator problem whose message is safe to show to the user."""


_CALC_MAX_LENGTH = 200
_CALC_MAX_POW_BITS = 12000      # stops things like 9 ** 9 ** 9 from hanging the backend
_CALC_MAX_FACTORIAL = 1000
_CALC_CONSTANTS = {"pi": math.pi, "e": math.e, "tau": math.tau}
_CALC_INVERSE_TRIG = {"asin", "acos", "atan", "arcsin", "arccos", "arctan"}

_NUM = r"(?:\d+(?:\.\d+)?|\.\d+)"
_ATOM = rf"(?:{_NUM}|pi|e|tau)"


def _calc_pow(base, exponent):
    if isinstance(base, int) and isinstance(exponent, int) and exponent > 0:
        if abs(base).bit_length() * exponent > _CALC_MAX_POW_BITS:
            raise CalcError("That number would be too big for me to work out.")
    result = base ** exponent
    if isinstance(result, complex):
        raise CalcError("That doesn't have a real-number answer.")
    return result


OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: _calc_pow,
}
UNARY_OPERATORS = {ast.USub: operator.neg, ast.UAdd: operator.pos}


def _calc_whole(value, what):
    if isinstance(value, float):
        if not value.is_integer():
            raise CalcError(f"{what} needs a whole number.")
        return int(value)
    return value


def _calc_round(value, digits=0):
    digits = _calc_whole(digits, "Round's decimal places")
    if abs(digits) > 100:
        raise CalcError("That's too many decimal places.")
    if isinstance(value, int) and digits >= 0:
        return value
    try:
        # Round half away from zero (2.5 -> 3), not Python's "banker's" rounding (2.5 -> 2).
        rounded = Decimal(repr(value)).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return round(value, digits)
    return int(rounded) if digits <= 0 else float(rounded)


def _calc_factorial(value):
    value = _calc_whole(value, "Factorial")
    if value < 0:
        raise CalcError("Factorial isn't defined for negative numbers.")
    if value > _CALC_MAX_FACTORIAL:
        raise CalcError(f"I only do factorials up to {_CALC_MAX_FACTORIAL}.")
    return math.factorial(value)


def _calc_log(value, base=None):
    if base is None:
        return math.log10(value)  # log(100) = 2, like a calculator; use ln() for natural log
    return math.log(value, base)


def _calc_snap(value):
    """Clean up floating point dust such as sin(180 degrees) = 1.2e-16."""
    return 0.0 if abs(value) < 1e-12 else value


def _calc_functions(radians_mode):
    def to_rad(x):
        return x if radians_mode else math.radians(x)

    def from_rad(x):
        return x if radians_mode else math.degrees(x)

    def tan(x):
        result = math.tan(to_rad(x))
        if abs(result) > 1e14:
            raise CalcError("Tangent is undefined at that angle.")
        return _calc_snap(result)

    def f(fn, low=1, high=None):
        return (fn, low, low if high is None else high)

    funcs = {
        "sin": f(lambda x: _calc_snap(math.sin(to_rad(x)))),
        "cos": f(lambda x: _calc_snap(math.cos(to_rad(x)))),
        "tan": f(tan),
        "asin": f(lambda x: from_rad(math.asin(x))),
        "acos": f(lambda x: from_rad(math.acos(x))),
        "atan": f(lambda x: from_rad(math.atan(x))),
        "sinh": f(math.sinh), "cosh": f(math.cosh), "tanh": f(math.tanh),
        "sqrt": f(math.sqrt),
        "cbrt": f(lambda x: math.copysign(abs(x) ** (1.0 / 3.0), x)),
        "pow": f(_calc_pow, 2),
        "exp": f(math.exp),
        "ln": f(math.log),
        "log": f(_calc_log, 1, 2),
        "log10": f(math.log10),
        "log2": f(math.log2),
        "abs": f(abs),
        "round": f(_calc_round, 1, 2),
        "floor": f(math.floor),
        "ceil": f(math.ceil),
        "trunc": f(math.trunc),
        "factorial": f(_calc_factorial),
        "gcd": f(lambda a, b: math.gcd(_calc_whole(a, "GCD"), _calc_whole(b, "GCD")), 2),
        "lcm": f(lambda a, b: abs(_calc_whole(a, "LCM") * _calc_whole(b, "LCM"))
                 // (math.gcd(_calc_whole(a, "LCM"), _calc_whole(b, "LCM")) or 1), 2),
        "min": f(min, 1, 50),
        "max": f(max, 1, 50),
        "radians": f(math.radians),
        "degrees": f(math.degrees),
    }
    for short, long_name in (("asin", "arcsin"), ("acos", "arccos"), ("atan", "arctan")):
        funcs[long_name] = funcs[short]
    return funcs


_CALC_FUNC_NAMES = (
    "arcsin|arccos|arctan|asin|acos|atan|sinh|cosh|tanh|sin|cos|tan|sqrt|cbrt|exp|ln|"
    "log10|log2|log|abs|round|floor|ceil|trunc|factorial|radians|degrees"
)

_CALC_LEAD_IN = re.compile(
    r"^(?:(?:please|can\s+you|could\s+you)\s+)?"
    r"(?:calculate|compute|evaluate|work\s+out|solve|convert|what\s+is|what's|whats|how\s+much\s+is)\s+"
    r"(?:the\s+)?",
    re.I,
)

_CALC_PHRASES = [
    # angle conversions: "180 degrees to radians"
    (rf"(?<![\w.])({_ATOM})\s*(?:degrees?|deg|°)\s+(?:to|in|into)\s+(?:radians?|rads?)\b", r"radians(\1)"),
    (rf"(?<![\w.])({_ATOM})\s*(?:radians?|rads?)\s+(?:to|in|into)\s+(?:degrees?|deg)\b", r"degrees(\1)"),
    # percentages: "20% of 150"
    (rf"({_NUM})\s*(?:%|percent)\s+of\s+", r"(\1/100)*"),
    # operators in words
    (r"\bmultiplied\s+by\b|\btimes\b", "*"),
    (r"\bdivided\s+by\b", "/"),
    (r"\bplus\b", "+"),
    (r"\bminus\b", "-"),
    (r"\braised\s+to\s+the\s+power\s+of\b|\braised\s+to\b|\bto\s+the\s+power\s+of\b|\bto\s+the\s+power\b", "**"),
    (r"\bmod(?:ulo)?\b", "%"),
    (r"\bsquared\b", "**2"),
    (r"\bcubed\b", "**3"),
    (rf"(?<=[\d)])\s*x\s*(?=[\d(.])", "*"),
    # function names in words
    (rf"\blog(?:arithm)?\s+base\s+({_NUM})\s+of\s+({_NUM})", r"log(\2, \1)"),
    (rf"\blog\s+({_NUM})\s+base\s+({_NUM})", r"log(\1, \2)"),
    (r"\b(?:arc\s*sin(?:e)?|inverse\s+sin(?:e)?)\b", "asin"),
    (r"\b(?:arc\s*cos(?:ine)?|inverse\s+cos(?:ine)?)\b", "acos"),
    (r"\b(?:arc\s*tan(?:gent)?|inverse\s+tan(?:gent)?)\b", "atan"),
    (r"\bsine\b", "sin"),
    (r"\bcosine\b", "cos"),
    (r"\btangent\b", "tan"),
    (r"\bsquare\s+root\b|√", "sqrt"),
    (r"\bcube\s+root\b", "cbrt"),
    (r"\bnatural\s+log(?:arithm)?\b", "ln"),
    (r"\babsolute\s+value\b", "abs"),
    (r"\bceiling\b", "ceil"),
    (rf"\b({_CALC_FUNC_NAMES})\s+of\b", r"\1"),
    # "round 3.14159 to 2 decimals"
    (rf"\bround\s+(-?{_NUM})\s+to\s+({_NUM})\s+(?:decimal(?:\s+places?)?|decimals|dp|digits?|places?)\b", r"round(\1, \2)"),
    # "sqrt 16", "sin 30", "floor 3.7" -> function call syntax
    (rf"\b({_CALC_FUNC_NAMES})\s+(-?{_ATOM})(?![\w.(])", r"\1(\2)"),
    # "5!"
    (rf"({_NUM})\s*!", r"factorial(\1)"),
    # implicit multiplication: 2(3+4), (1+2)(3+4), 2pi
    (rf"(?<![\w.])({_NUM})\s*\(", r"\1*("),
    (r"\)\s*\(", ")*("),
    (rf"(?<![\w.])({_NUM})\s*(pi|tau)\b", r"\1*\2"),
]
_CALC_PHRASES = [(re.compile(pattern), repl) for pattern, repl in _CALC_PHRASES]


def _calc_prepare(expression):
    """Turn a natural-language maths request into (python_expression, radians_mode)."""
    expr = _CALC_LEAD_IN.sub("", expression.strip().casefold()).strip(" ?.")
    expr = (expr.replace("π", "pi").replace("×", "*").replace("÷", "/")
                .replace("−", "-").replace("^", "**"))

    if len(expr) > _CALC_MAX_LENGTH:
        raise CalcError("That expression is too long for me.")

    # Run phrase rewrites first so "180 degrees to radians" isn't mistaken for a unit choice.
    for pattern, repl in _CALC_PHRASES[:2]:
        expr = pattern.sub(repl, expr)

    # Angle unit for sin/cos/tan and their inverses: degrees unless radians are mentioned.
    # "degrees(" / "radians(" followed by a bracket are the conversion functions, not units.
    unit_word = r"(?:radians?|rads?|degrees?|deg)\b(?!\s*\()"
    uses_radians = re.search(r"\b(?:radians?|rads?)\b(?!\s*\()", expr) is not None
    uses_degrees = re.search(r"(?:\b(?:degrees?|deg)\b|°)(?!\s*\()", expr) is not None
    if uses_radians and uses_degrees:
        raise CalcError("Please use either degrees or radians in one calculation, not both.")
    expr = re.sub(r"\b(?:in\s+|as\s+)?" + unit_word + r"|°", " ", expr)

    for pattern, repl in _CALC_PHRASES[2:]:
        expr = pattern.sub(repl, expr)

    return expr.strip(), uses_radians


def _calc_evaluate(node, funcs):
    if isinstance(node, ast.Expression):
        return _calc_evaluate(node.body, funcs)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in _CALC_CONSTANTS:
            return _CALC_CONSTANTS[node.id]
        raise CalcError(f"I don't know what '{node.id}' means in a calculation.")
    if isinstance(node, ast.UnaryOp) and type(node.op) in UNARY_OPERATORS:
        return UNARY_OPERATORS[type(node.op)](_calc_evaluate(node.operand, funcs))
    if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
        return OPERATORS[type(node.op)](_calc_evaluate(node.left, funcs), _calc_evaluate(node.right, funcs))
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.keywords:
            raise CalcError("Unsupported expression")
        name = node.func.id
        if name not in funcs:
            raise CalcError(f"I don't know the function '{name}'.")
        fn, low, high = funcs[name]
        args = [_calc_evaluate(arg, funcs) for arg in node.args]
        if not low <= len(args) <= high:
            expected = str(low) if low == high else f"{low} to {high}"
            raise CalcError(f"{name} needs {expected} value(s) in brackets.")
        return fn(*args)
    raise CalcError("Unsupported expression")


def _calc_format_int(value):
    if abs(value).bit_length() > 100:  # roughly 30+ digits: show scientific notation
        return format(Decimal(value), ".10e")
    return str(value)


def _calc_format_float(value):
    if math.isnan(value) or math.isinf(value):
        raise CalcError("That doesn't have a usable answer.")
    value = float(f"{value:.12g}")  # trims floating point noise: 0.1 + 0.2 -> 0.3
    if value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return repr(value)


def _calc_format(value):
    if isinstance(value, bool):
        raise CalcError("Unsupported expression")
    if isinstance(value, complex):
        raise CalcError("That doesn't have a real-number answer.")
    if isinstance(value, int):
        return _calc_format_int(value)
    return _calc_format_float(value)


# Checked in order, mirroring the except-clause order they replace.
_CALC_ERROR_MESSAGES = (
    (ZeroDivisionError, "I can't divide by zero."),
    (OverflowError, "That number is too big for me to work with."),
    (ValueError, "That's outside what that function can handle (for example, the square root of a negative number)."),
)
_CALC_FALLBACK_MESSAGE = (
    "I couldn't calculate that. Try something like '2 ^ 8', 'sin 30 degrees', "
    "'sqrt 144' or 'round 3.14159 to 2 decimals'."
)


def _calc_error_message(error):
    if isinstance(error, CalcError):
        return str(error)
    for error_type, message in _CALC_ERROR_MESSAGES:
        if isinstance(error, error_type):
            return message
    return _CALC_FALLBACK_MESSAGE


def _calc_unit_suffix(body, radians_mode):
    """Make inverse trig answers unambiguous, since degrees are the default."""
    if isinstance(body, ast.Call) and isinstance(body.func, ast.Name) and body.func.id in _CALC_INVERSE_TRIG:
        return " radians" if radians_mode else " degrees"
    return ""


def calculate(expression):
    try:
        expr, radians_mode = _calc_prepare(expression)
        tree = ast.parse(expr, mode="eval")
        result = _calc_format(_calc_evaluate(tree, _calc_functions(radians_mode)))
        return result + _calc_unit_suffix(tree.body, radians_mode)
    except Exception as error:  # every failure is turned into a message that is safe to show
        return _calc_error_message(error)


def morning_briefing():
    """Build a compact daily digest with plain-text headings and one divider."""
    today = datetime.now().strftime("%A, %B %d, %Y")
    greeting = append_address("Good morning!", address_user(formal=True))
    fact = get_fact().strip()
    weather = get_weather(force_today=True).strip()
    news = get_news().strip()

    # Avoid duplicating the introductory phrase under TOP STORIES.
    news = re.sub(
        r"^Here are some recent headlines:\s*",
        "",
        news,
        flags=re.I
    ).strip()

    return "\n".join([
        "DAILY BRIEFING",
        today,
        "",
        greeting,
        "Here’s your daily overview.",
        "[[OBSERVER_BRIEFING_RULE_V1]]",
        "THE DAILY FACT",
        fact,
        "WEATHER",
        weather,
        "TOP STORIES",
        news,
        "That’s your briefing. Have a great day!",
    ])


_SHORTCUT_CACHE = None
IGNORED_DIRS = {"node_modules", ".git", ".venv", "venv", "__pycache__", ".idea", ".vscode", "appdata", "$recycle.bin", "windows"}


def _iter_shortcut_entries(base_path):
    supported_extensions = (".lnk", ".url", ".appref-ms")
    for root, _dirs, files in os.walk(base_path):
        for filename in files:
            if not filename.casefold().endswith(supported_extensions):
                continue
            yield os.path.splitext(filename)[0], os.path.join(root, filename)


def _start_menu_shortcuts():
    start_menu_paths = [
        os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs"),
        os.path.expandvars(r"%AppData%\Microsoft\Windows\Start Menu\Programs")
    ]
    for base_path in start_menu_paths:
        if os.path.isdir(base_path):
            yield from _iter_shortcut_entries(base_path)

def _get_cached_shortcuts():
    global _SHORTCUT_CACHE
    if _SHORTCUT_CACHE is None:
        _SHORTCUT_CACHE = list(_start_menu_shortcuts())
    return _SHORTCUT_CACHE


def _prepare_search_directories(directories, current_depth, max_depth):
    if current_depth >= max_depth:
        return []
    return [directory for directory in directories
            if not directory.startswith(".") and directory.casefold() not in IGNORED_DIRS]


def _scan_directories(root, directories, target_lower):
    """Return (exact match, first partial match) among the directory names."""
    partial = None
    for directory in directories:
        lowered = directory.casefold()
        path = os.path.join(root, directory)
        if lowered == target_lower:
            return path, partial
        if partial is None and target_lower in lowered:
            partial = path
    return None, partial


def _scan_files(root, files, target_lower):
    """Return (exact match, first partial match) among the file names."""
    partial = None
    for filename in files:
        lowered = filename.casefold()
        path = os.path.join(root, filename)
        if lowered == target_lower or Path(filename).stem.casefold() == target_lower:
            return path, partial
        if partial is None and target_lower in lowered:
            partial = path
    return None, partial


def _match_search_entries(root, directories, files, target_lower):
    exact_folder, partial_folder = _scan_directories(root, directories, target_lower)
    if exact_folder:
        return (exact_folder, "folder"), partial_folder, None

    exact_file, partial_file = _scan_files(root, files, target_lower)
    if exact_file:
        return (exact_file, "file"), partial_folder, partial_file
    return None, partial_folder, partial_file


def _fast_find_target(roots, target_name, max_depth=4):
    target_lower = target_name.casefold()
    partial_folder = None
    partial_file = None
    for base in roots:
        base_depth = len(Path(base).parts)
        for root, dirs, files in os.walk(base):
            current_depth = len(Path(root).parts) - base_depth
            dirs[:] = _prepare_search_directories(dirs, current_depth, max_depth)
            exact, found_folder, found_file = _match_search_entries(
                root, dirs, files, target_lower
            )
            if exact:
                return exact
            if partial_folder is None:
                partial_folder = found_folder
            if partial_file is None:
                partial_file = found_file

    if partial_folder:
        return partial_folder, "folder"
    if partial_file:
        return partial_file, "file"
    return None, None

def _open_known_folder(raw_target):
    if re.search(r"[\\/:]", raw_target):
        return None, raw_target
    cleaned = strip_determiners(raw_target) or raw_target
    folder_word = re.sub(r"\s+(?:folder|directory|dir)$", "", cleaned, flags=re.I).casefold()
    if folder_word not in _KNOWN_FOLDERS:
        return None, cleaned
    folder = Path.home() / _KNOWN_FOLDERS[folder_word]
    if not folder.is_dir():
        return None, cleaned
    try:
        os.startfile(str(folder))
        return f"Opening {folder.name}!", cleaned
    except OSError as error:
        return f"I found {folder}, but Windows couldn't open it: {error}", cleaned


def _open_existing_path(raw_target):
    candidate = Path(os.path.expandvars(os.path.expanduser(raw_target)))
    try:
        if not candidate.exists():
            return None
        os.startfile(str(candidate.resolve()))
        return f"Opening {candidate.name or str(candidate)}!"
    except (OSError, ValueError) as error:
        return f"I found that path, but Windows couldn't open it: {error}"


def _launch_builtin_app(target, display_target):
    builtin = {
        "notepad": "notepad.exe", "calculator": "calc.exe", "calc": "calc.exe",
        "paint": "mspaint.exe", "file explorer": "explorer.exe", "explorer": "explorer.exe",
        "task manager": "taskmgr.exe", "command prompt": "cmd.exe", "terminal": "wt.exe",
        "files": "explorer.exe", "file manager": "explorer.exe", "this pc": "explorer.exe",
        "my computer": "explorer.exe", "cmd": "cmd.exe", "command line": "cmd.exe",
        "powershell": "powershell.exe", "snipping tool": "snippingtool.exe", "control panel": "control.exe",
        "settings": "ms-settings:", "windows settings": "ms-settings:",
    }
    executable = builtin.get(target)
    if executable is None:
        return None
    import subprocess
    try:
        if executable.endswith(":"):
            os.startfile(executable)
        else:
            subprocess.Popen([executable])
        return f"Opening {display_target}!"
    except OSError:
        return None


def _matching_shortcut(target, shortcuts):
    if not shortcuts:
        return None
    names = [name for name, _path in shortcuts]
    lowered_names = [name.casefold() for name in names]
    match = process.extractOne(target, lowered_names, scorer=fuzz.ratio, score_cutoff=78)
    if not match and len(target) >= 3:
        partial = [name for name in lowered_names if re.search(rf"\b{re.escape(target)}\b", name)]
        if partial:
            match = (min(partial, key=len), 100)
    if not match:
        return None
    return shortcuts[lowered_names.index(match[0])]


def _launch_matching_shortcut(target):
    match = _matching_shortcut(target, _get_cached_shortcuts())
    if not match:
        return None
    display_name, shortcut_path = match
    try:
        os.startfile(shortcut_path)
        return f"Opening {display_name}!"
    except OSError:
        return None


def _launch_filesystem_target(raw_target):
    found_path, kind = _fast_find_target(_default_search_roots(), raw_target, max_depth=4)
    if not found_path:
        return None
    try:
        os.startfile(found_path)
        return f"Opening {kind} {Path(found_path).name} ({found_path})!"
    except OSError as error:
        return f"I found {found_path}, but Windows couldn't open it: {error}"


def find_and_launch_app(app_name):
    raw_target = str(app_name).strip().strip(chr(34) + chr(39) + "“”")
    if not raw_target:
        return "Tell me which application, file, or folder you'd like me to open."

    folder_result, raw_target = _open_known_folder(raw_target)
    if folder_result is not None:
        return folder_result

    path_result = _open_existing_path(raw_target)
    if path_result is not None:
        return path_result

    target = raw_target.casefold().strip()
    for launch in (
        lambda: _launch_builtin_app(target, raw_target),
        lambda: _launch_matching_shortcut(target),
        lambda: _launch_filesystem_target(raw_target),
    ):
        result = launch()
        if result is not None:
            return result

    return (
        f"I couldn't find '{raw_target}' as a file, folder, or installed application. "
        "You can provide its full path in quotation marks."
    )


def _extract_quoted_path(message):
    match = re.search(r'["“](.+?)["”]', message)
    return Path(os.path.expandvars(os.path.expanduser(match.group(1)))) if match else None


def _default_search_roots():
    home = Path.home()
    return [p for p in (home / "Desktop", home / "Documents", home / "Downloads") if p.exists()]


def search_files_from_message(message):
    quoted = _extract_quoted_path(message)
    root = quoted if quoted and quoted.is_dir() else None
    name_match = re.search(r'\b(?:called|named|file)\s+([A-Za-z0-9_. -]+?)(?:\s+in\s+|\s+on\s+|$)', message, re.I)
    name = name_match.group(1).strip(" .") if name_match else None
    ext_match = re.search(r'\b(pdf|docx?|xlsx?|pptx?|txt|csv|png|jpe?g|zip)\b', message, re.I)
    extension = ext_match.group(1) if ext_match else None
    results = []
    roots = [root] if root else _default_search_roots()
    for base in roots:
        results.extend(search_files(base, name=name, extension=extension, limit=15))
    if not results:
        return "I couldn't find matching files in Desktop, Documents, or Downloads."
    return "I found these files:\n" + "\n".join(f"- {item['name']} — {item['path']}" for item in results[:15])


def search_folders_from_message(message):
    quoted = _extract_quoted_path(message)
    roots = [quoted] if quoted and quoted.is_dir() else [Path.home()]
    words = re.findall(r'[A-Za-z0-9_-]+', message)
    ignored = {"find", "folder", "folders", "search", "for", "where", "is", "my", "the", "project"}
    query = next((w for w in reversed(words) if w.casefold() not in ignored), "")
    results = []
    for base in roots:
        results.extend(search_folders(base, query=query, limit=15))
    if not results:
        return "I couldn't find a matching folder."
    return "Matching folders:\n" + "\n".join(f"- {p}" for p in results[:15])


def summarize_from_message(message):
    path = _extract_quoted_path(message)
    if path is None:
        match = re.search(r'\b(?:folder|file)\s+(.+)$', message, re.I)
        if match:
            candidate = Path(os.path.expandvars(os.path.expanduser(match.group(1).strip().strip('"'))))
            if candidate.exists():
                path = candidate
    if path is None:
        known, _label = _folder_from_message(message)
        path = known
    if path is None:
        return 'Please give me a folder or file path in quotation marks, for example: summarise "C:\\Users\\You\\Downloads".'
    return summarize_path(path)

# ----- Folder helpers shared by the file adapters -----

_KNOWN_FOLDERS = {
    "downloads": "Downloads", "download": "Downloads", "documents": "Documents", "desktop": "Desktop",
    "pictures": "Pictures", "photos": "Pictures", "music": "Music", "videos": "Videos",
}


def _folder_from_message(message):
    """A quoted path, or a well-known folder in the user's home. Returns (Path or None, label)."""
    quoted = _extract_quoted_path(message)
    if quoted is not None:
        return (quoted if quoted.is_dir() else None), str(quoted)
    for word, folder in _KNOWN_FOLDERS.items():
        if re.search(rf"\b{word}\b", message, re.I):
            path = Path.home() / folder
            return (path if path.is_dir() else None), folder
    return None, ""


# ============================================================
# INTENT DISPATCHER
# ============================================================

def dispatch_intent(intent, message):
    if intent == "location_query":
        return get_saved_location()
    if intent == "location_update":
        return update_location_from_message(message)
    if intent == "observer_query":
        return get_observer_name()
    if intent == "observer_update":
        return update_observer_name_from_message(message)
    if intent == "observer_clear":
        return clear_observer_name()
    if intent == "name_query":
        return get_saved_name()
    if intent == "name_update":
        return update_name_from_message(message)
    if intent == "name_clear":
        return clear_saved_name(message)
    if intent == "preferences_query":
        return get_preferences_summary()
    if intent == "preferences_clear":
        return clear_saved_preferences()
    if intent == "preferences_update":
        return update_preferences_from_message(message)
    if intent == "memory_query":
        return memory_mgr.get_full_memory_summary()
    if intent == "memory_remember_fact":
        match = re.match(r"^(?:please\s+)?(?:remember\s+(?:that|this)|make\s+a\s+note\s+that|note\s+that)\s+(.+)$", message.strip(), re.I)
        return memory_mgr.remember_fact(match.group(1) if match else message)
    if intent == "memory_correct":
        match = re.search(r"(?:change|update|correct)\s+(?:memory|fact|note|that)?\s*(.+?)\s+(?:to|into)\s+(.+)$", message.strip(), re.I)
        if match:
            return memory_mgr.correct_memory(match.group(1), match.group(2))
        return "Tell me what to update, e.g. 'Correct fact: old info to new info'."
    if intent == "memory_forget":
        match = re.match(r"^(?:please\s+)?forget\s+(?:about\s+|that\s+)?(.+)$", message.strip(), re.I)
        return memory_mgr.forget_memory_item(match.group(1) if match else "")
    if intent == "weather":
        return get_weather(message)
    if intent == "news":
        return get_news()
    if intent == "fact":
        return get_fact()
    if intent == "joke":
        return get_joke()
    if intent == "riddle":
        return get_riddle()
    if intent == "riddle_hint":
        return current_riddle.get("hint", "I don't have a hint for this riddle.") if current_riddle else "There isn't an active riddle at the moment."
    if intent == "riddle_reveal":
        return reveal_riddle_answer()
    if intent == "riddle_answer":
        return check_riddle(message)
    if intent == "wikipedia":
        return search_wikipedia(message)
    if intent == "books":
        return recommend_book(message)
    if intent == "music":
        return recommend_music(message)
    if intent == "calculator":
        return calculate(message)
    if intent == "app_launch":
        match = re.search(
            r"\b(?:open(?:\s+up)?|launch|start|run|fire\s+up|boot\s+up|bring\s+up|pull\s+up)\s+(.+)$|\bget\s+(.+?)\s+up\b",
            message, re.I
        )
        target = (match.group(1) or match.group(2)).strip() if match else None
        return find_and_launch_app(target) if target else "Which application would you like me to open?"
    if intent == "morning":
        return morning_briefing()
    if intent == "file_search":
        return search_files_from_message(message)
    if intent == "folder_search":
        return search_folders_from_message(message)
    if intent == "file_summary":
        return summarize_from_message(message)
    if intent == "window_list":
        return custom_list_windows()
    if intent == "window_minimize_all":
        return custom_minimize_all()
    if intent == "window_maximize_all":
        return custom_maximize_all()
    return None


# ============================================================
# YOUTUBE MUSIC CHECK  (for the Observer's headphones)
# ============================================================
# The AHK script sends "__YTMUSIC__:<browser tab title>". We look the video up
# on the YouTube Data API and answer "music" (category 10), "other" or
# "unknown" (not looked up yet / no API key / lookup failed). Answers are cached
# on disk, so each song is only looked up once.
#
# Setup: create a free key (Google Cloud Console -> enable "YouTube Data API v3"
# -> Credentials -> API key) and put it in  data/youtube_api_key.txt  or in the
# YOUTUBE_API_KEY environment variable.
# Quota: 10,000 units/day free; a NEW song costs 101, so ~99 new songs a day.

YT_API = "https://www.googleapis.com/youtube/v3"
YT_MUSIC_CATEGORY_ID = "10"
YT_CACHE_FILE = DATA_DIR / "youtube_music_cache.json"
YT_KEY_FILE = DATA_DIR / "youtube_api_key.txt"

_yt_lock = threading.Lock()      # separate from PROCESS_LOCK so chat is never blocked
_yt_inflight = set()
_yt_retry_after = {}
_yt_quota_until = 0.0
_yt_warned_no_key = False
_yt_cache = {}


def _yt_load_cache():
    global _yt_cache
    try:
        data = json.loads(YT_CACHE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            _yt_cache = {k: v for k, v in data.items() if v in ("music", "other")}
    except (OSError, ValueError):
        _yt_cache = {}


def _yt_save_cache():
    try:
        tmp = YT_CACHE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_yt_cache, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, YT_CACHE_FILE)
    except OSError:
        pass


def _yt_api_key():
    key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if key:
        return key
    try:
        return YT_KEY_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _yt_clean_title(raw):
    """'(3) Song - Artist - YouTube - Brave'  ->  'Song - Artist'"""
    t = (raw or "").strip()
    t = re.sub(r"^\(\d+\)\s*", "", t)                      # notification count
    t = re.sub(r"\s+-\s+YouTube\b.*$", "", t, flags=re.I)  # site + browser name
    return t.strip()


def _yt_norm(text):
    return re.sub(r"\W+", "", html.unescape(text or "").casefold())


def _yt_get(path, params):
    response = requests.get(f"{YT_API}/{path}", params=params, headers=HEADERS, timeout=8)
    response.raise_for_status()
    return response.json()


def _yt_find_exact_video_id(items, title):
    """Select the first exact normalized title match, preserving API order."""
    wanted = _yt_norm(title)
    for item in items:
        if _yt_norm(item.get("snippet", {}).get("title", "")) == wanted:
            return item.get("id", {}).get("videoId")
    return None


def _yt_warn_missing_key():
    global _yt_warned_no_key
    if _yt_warned_no_key:
        return
    _yt_warned_no_key = True
    print(f"[YOUTUBE] No API key found. Put one in {YT_KEY_FILE} to enable music detection by category.", flush=True)


def _yt_fetch_category(title, key):
    """Search for the exact title, then read that video's category. None if it can't be matched."""
    found = _yt_get("search", {"part": "snippet", "q": title, "type": "video", "maxResults": 5, "key": key})

    video_id = _yt_find_exact_video_id(found.get("items", []), title)
    if not video_id:
        print(f"[YOUTUBE] No exact title match for {title!r}", flush=True)
        return None

    items = _yt_get("videos", {"part": "snippet", "id": video_id, "key": key}).get("items", [])
    if not items:
        return None

    category = items[0].get("snippet", {}).get("categoryId")
    return "music" if category == YT_MUSIC_CATEGORY_ID else "other"


def _yt_note_http_error(error):
    global _yt_quota_until
    status = error.response.status_code if error.response is not None else 0
    print(f"[YOUTUBE] API error {status}", flush=True)
    if status in (403, 429):                 # quota used up, bad key or rate limit
        _yt_quota_until = time.time() + 3600


def _yt_lookup(title):
    """Returns 'music', 'other', or None if it could not be worked out."""
    key = _yt_api_key()
    if not key:
        _yt_warn_missing_key()
        return None

    try:
        return _yt_fetch_category(title, key)
    except requests.HTTPError as error:
        _yt_note_http_error(error)
    except (requests.RequestException, ValueError, KeyError) as error:
        print(f"[YOUTUBE] Lookup failed: {error}", flush=True)
    return None


def _yt_worker(title, key_norm):
    result = None
    try:
        result = _yt_lookup(title)
    finally:
        with _yt_lock:
            _yt_inflight.discard(key_norm)
            if result:
                _yt_cache[key_norm] = result
                _yt_save_cache()
                print(f"[YOUTUBE] {title!r} -> {result}", flush=True)
            else:
                _yt_retry_after[key_norm] = time.time() + 600


def classify_youtube_title(raw_title):
    """'music', 'other' or 'unknown'. Never blocks: a cache miss starts a background lookup."""
    title = _yt_clean_title(raw_title)
    if not title:
        return "unknown"

    key_norm = _yt_norm(title)
    now = time.time()

    with _yt_lock:
        if key_norm in _yt_cache:
            return _yt_cache[key_norm]
        if key_norm in _yt_inflight or now < _yt_retry_after.get(key_norm, 0) or now < _yt_quota_until:
            return "unknown"
        _yt_inflight.add(key_norm)

    threading.Thread(target=_yt_worker, args=(title, key_norm), daemon=True).start()
    return "unknown"


_yt_load_cache()


# ============================================================
# MAIN 10-STEP MESSAGE PROCESSOR
# ============================================================

def _prepare_message(raw_text):
    text = strip_observer_wake_word(raw_text)
    productivity_reply = productivity.handle(text)
    lookup_result = lookups.handle(text) if productivity_reply is None else None
    cleaned_text = correct_typos(text)
    if cleaned_text != text:
        print(f"[TYPO] {text!r} -> {cleaned_text!r}")
    text = cleaned_text
    command_text = fix_command_typos(normalize_command(text, greetings=False))
    return text, command_text, productivity_reply, lookup_result


def _classify_window_command(command_text):
    lowered_text = command_text.casefold()
    math_call = bool(re.search(r"\b(?:min|max)\s*\(", lowered_text))
    is_question = bool(re.match(
        r"^(?:what|how|why|when|where|who|which|does|do|did|is|are|was|were|should)\b",
        lowered_text
    ))
    if re.search(r"\b(?:list|show|display|see|get)\s+(?:me\s+)?(?:all\s+)?(?:(?:my|the|your)\s+)?(?:open\s+|running\s+)?(?:windows?|apps|applications|programs)\b"
                 r"|\bwhat\s+(?:windows|apps|applications|programs)\b|\bwhat(?:'s|\s+is)\s+(?:currently\s+)?open\b", lowered_text):
        return "window_list", custom_list_windows(), "windows"

    if math_call or is_question:
        return None
    if re.search(r"\bminimi[sz]e\b|^(?:please\s+)?min\b", lowered_text):
        if re.search(r"\b(?:all|everything|every\s+windows?)\b", lowered_text):
            return "window_minimize_all", custom_minimize_all(), "windows"
        return "window_minimize", custom_minimize_window(command_text), "windows"
    if re.search(r"\bmaximi[sz]e\b|^(?:please\s+)?max\b", lowered_text):
        if re.search(r"\b(?:all|everything|every\s+windows?)\b", lowered_text):
            return "window_maximize_all", custom_maximize_all(), "windows"
        return "window_maximize", custom_maximize_window(command_text), "windows"
    return None


def _classify_message(text, command_text, context):
    window_result = _classify_window_command(command_text)
    if window_result is not None:
        intent, raw_result, topic = window_result
        return intent, True, topic, raw_result, text

    semantic_frame = semantic_engine.interpret(text, context)
    semantic_text = semantic_frame.get("normalized_text", text)

    # Recognise compound requests, but don't let the legacy single-command
    # router accidentally treat the entire sentence as one application name.
    # Multi-command execution will be added only with per-step validation.
    if semantic_frame.get("is_multi_action"):
        return "semantic_multi_action", False, "multi_action", None, text

    # Resolve short follow-ups and explicit corrections before the ordinary
    # router sees them (otherwise "open it" could be interpreted literally).
    if semantic_text != text and semantic_frame.get("is_actionable"):
        semantic_intent, semantic_is_command, semantic_topic = router.classify(
            semantic_text, context, has_active_riddle=bool(current_riddle)
        )
        if semantic_is_command and semantic_intent:
            return semantic_intent, semantic_is_command, semantic_topic, None, semantic_text

    intent, is_command, topic = router.classify(
        text, context, has_active_riddle=bool(current_riddle)
    )
    if not is_command and command_text != text:
        alt_intent, alt_is_command, alt_topic = router.classify(
            command_text, context, has_active_riddle=bool(current_riddle)
        )
        if alt_is_command and alt_intent is not None:
            return alt_intent, alt_is_command, alt_topic, None, command_text

    # Semantic fallback is deliberately conservative: it may recover a clear,
    # present-tense application-launch request, but cannot override existing routes.
    if intent is None:
        if semantic_frame.get("suggested_intent") == "app_launch":
            return "app_launch", True, "apps", None, semantic_text
    return intent, is_command, topic, None, text


def _execute_classified_command(intent, is_command, text, raw_result):
    if not is_command or intent is None:
        return None
    if raw_result is None and "window_" not in intent:
        raw_result = dispatch_intent(intent, text)
    if raw_result is None:
        return None
    memory_mgr.last_command_executed = intent
    return dialogue.wrap_command_response(intent, raw_result, text)



def _describe_multi_action_request(text):
    frame = semantic_engine.interpret(text)
    actions = frame.get("actions", [])
    if not actions:
        return "I can tell you asked for multiple actions, but I couldn't separate them reliably."
    descriptions = []
    for item in actions:
        action = item.get("action", "action")
        target = item.get("target")
        descriptions.append(f"{action}" + (f" {target}" if target else ""))
    return (
        "I understood this as multiple steps: " + "; then ".join(descriptions)
        + ". I haven't run them yet because multi-step execution needs its own validation."
    )

def _generate_message_reply(intent, text, context):
    handlers = {
        "semantic_multi_action": lambda: _describe_multi_action_request(text),
        "chat_greeting": lambda: dialogue.handle_greeting(text),
        "chat_goodbye": dialogue.handle_goodbye,
        "chat_ack": lambda: dialogue.handle_acknowledgement(text, context),
        "chat_smalltalk": lambda: dialogue.handle_smalltalk(text),
        "chat_followup_reply": lambda: dialogue.handle_followup_reply(text, context),
        "mood_query": dialogue.handle_mood_query,
    }
    handler = handlers.get(intent)
    if handler:
        return handler()

    sync_rivescript_user()
    rs_reply = rs.reply("localuser", text)
    if rs_reply.startswith("EXEC_APP:") and re.match(
        r"^(?:EXEC_APP:\s*)?(?:up\b|talking\b|chatting\b|a\s+(?:conversation|chat)\b|the\s+conversation\b|to\s+me\b|with\s+me\b|about\b|more\b|a\s+bit\b|over\b|again\b)",
        rs_reply, re.I
    ):
        reply = dialogue.handle_fallback(text, "I'm not sure how to respond to that.", context)
        return personalize_reply(reply)
    if rs_reply.startswith("EXEC_APP:"):
        app = rs_reply.replace("EXEC_APP:", "").strip()
        raw_result = find_and_launch_app(app)
        return dialogue.wrap_command_response("app_launch", raw_result, text)
    reply = dialogue.handle_fallback(text, rs_reply, context)
    return personalize_reply(reply)


def _record_message_turn(text, reply, intent, topic, is_command):
    memory_mgr.record_turn(text, reply, intent, topic)
    memory_mgr.touch_interaction()
    if topic and topic not in ("identity", "memory", "apps", "files", "windows", "productivity", "lookup"):
        memory_mgr.record_topic_mention(topic, snippet=text if not is_command else None)
    dialogue.update_mood_after_turn(intent, text)


def process_message(message):
    raw_text = (message or "").strip()
    if not raw_text:
        return "I didn't catch that."
    if raw_text == "__WEATHER__":
        return get_weather(force_today=True)
    if raw_text == "__MORNING__":
        return dispatch_intent("morning", raw_text)

    text, command_text, productivity_reply, lookup_result = _prepare_message(raw_text)
    context = memory_mgr.get_recent_context_summary()
    command_succeeded = False
    if productivity_reply is not None:
        reply = dialogue.wrap_command_response("productivity", productivity_reply, text)
        intent, is_command, topic = "productivity", True, "productivity"
        raw_result = None
        command_succeeded = True
    elif lookup_result is not None:
        reply, intent = lookup_result
        is_command, topic, raw_result = True, "lookup", None
        command_succeeded = True
    else:
        intent, is_command, topic, raw_result, text = _classify_message(
            text, command_text, context
        )
        reply = None

    print(f"[ROUTE] mood={dialogue.current_mood} | intent={intent} | cmd={is_command} | topic={topic}")
    if reply is None:
        reply = _execute_classified_command(intent, is_command, text, raw_result)
        command_succeeded = bool(is_command and reply is not None)
    if reply is None:
        reply = _generate_message_reply(intent, text, context)

    _record_message_turn(text, reply, intent, topic, is_command)
    semantic_engine.observe_turn(text, intent=intent, executed=command_succeeded)
    return reply


# ============================================================
# HTTP SERVER
# ============================================================

MAX_REQUEST_BYTES = 64 * 1024


class CreatureHandler(BaseHTTPRequestHandler):
    server_version = "ObserverBackend/1.0"
    sys_version = ""

    def _send_text(self, status, message):
        payload = str(message).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        route = urllib.parse.urlsplit(self.path).path
        if route == "/health":
            self._send_text(200, "Creature backend online")
        elif route == "/idle":
            # Reminders that have come due take priority over idle chatter.
            due = productivity.pop_due()
            if due:
                idle_msg = "\n".join(due)
            else:
                with PROCESS_LOCK:
                    idle_msg = dialogue.get_idle_dialogue() or ""
            self._send_text(200, idle_msg)
        elif route == "/due":
            # Cheap endpoint the Observer can poll every few seconds: empty body unless something fired.
            self._send_text(200, "\n".join(productivity.pop_due()))
        else:
            self._send_text(404, "Not found")

    def _read_post_message(self):
        """Validate and decode a POST body; return None after sending an error."""
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            self._send_text(411, "Content-Length is required.")
            return None
        try:
            length = int(raw_length)
        except (TypeError, ValueError):
            self._send_text(400, "Invalid Content-Length.")
            return None

        if length < 0:
            self._send_text(400, "Invalid Content-Length.")
            return None
        if length > MAX_REQUEST_BYTES:
            self._send_text(413, "Request is too large.")
            return None

        try:
            body = self.rfile.read(length)
            if len(body) != length:
                self._send_text(400, "Incomplete request body.")
                return None
            return body.decode("utf-8").strip()
        except UnicodeDecodeError:
            self._send_text(400, "Request body must be valid UTF-8.")
            return None

    def do_POST(self):
        message = self._read_post_message()
        if message is None:
            return

        # Which media session (Spotify, a browser tab ...) is playing right now. Answered from a cache.
        if message == "__MEDIA__":
            self._send_text(200, media_control.status_line())
            return

        # Music check from the Observer: answered straight away, outside PROCESS_LOCK.
        if message.startswith("__YTMUSIC__:"):
            self._send_text(200, classify_youtube_title(message[len("__YTMUSIC__:"):]))
            return

        print(f"[REQUEST] Received {len(message)} characters", flush=True)
        try:
            with PROCESS_LOCK:
                reply = process_message(message)
            response = str(reply)
            print(f"[REPLY] Sent {len(response)} characters", flush=True)
            self._send_text(200, response)
        except Exception:
            import traceback
            traceback.print_exc()
            try:
                self._send_text(500, "An internal backend error occurred.")
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

    def log_message(self, format, *args):
        print("[HTTP]", format % args, flush=True)


# ============================================================
# STARTUP
# ============================================================

def run_server():
    server = ThreadingHTTPServer(("127.0.0.1", 8765), CreatureHandler)
    server.daemon_threads = True
    print("Observer backend running at http://127.0.0.1:8765", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nObserver backend shutting down...", flush=True)
    finally:
        server.server_close()
        print("Observer backend stopped.", flush=True)


if __name__ == "__main__":
    run_server()