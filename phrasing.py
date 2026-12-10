"""
phrasing.py - shared helpers that make command phrasing forgiving.

The command handlers (productivity.py, lookups.py, backend.py) match whole sentences,
so "unpause my music" or "could you please set a timer for me" used to fall through
even though "unpause music" worked. normalize_command() strips the conversational
wrapping around a command and leaves the core request:

    "Hey Observer, could you please unpause my music for me?"  ->  "unpause my music"
    "I'd like you to set a timer for 5 minutes, thanks"        ->  "set a timer for 5 minutes"

Handlers still decide what the cleaned text means; this only removes noise. If
cleaning would leave nothing, the original text is returned unchanged.
"""

import re

# Words that open a polite / chatty wrapper around a command.
_GREETING = r"(?:hey|hi|hello|yo|ok|okay|so|um+|uh+|hmm+|alright)"
_ADDRESS = r"(?:observer|buddy|friend|creature|pal)"
_WRAPPER = (
    r"(?:"
    r"(?:can|could|would|will)\s+(?:you|u|ya)(?:\s+please)?(?:\s+kindly)?(?:\s+just)?(?!\s+(?:like|rather|ever|marry)\b)"
    r"|would\s+you\s+mind(?:\s+(?:to|if\s+you))?"
    r"|do\s+me\s+a\s+(?:favou?r|solid)\s+and"
    r"|go\s+ahead\s+and"
    r"|(?:i|we)\s+(?:want|need|would\s+like)\s+you\s+to"
    r"|(?:i|we)'?d\s+like\s+you\s+to"
    r"|(?:could|can|may)\s+i\s+(?:please\s+)?(?:have|get)"
    r"|(?:i\s+)?(?:wanna|want\s+to|need\s+to|would\s+like\s+to|have\s+to|gotta|got\s+to)"
    r"|i'?d\s+like\s+to"
    r"|let'?s"
    r"|(?:please|pls|plz|kindly|just)"
    r")"
)

# "I want to ..." / "I need to ..." only count as a command wrapper when a command verb follows.
_NEEDS_VERB = re.compile(
    r"^(?:i\s+)?(?:wanna|want\s+to|need\s+to|would\s+like\s+to|have\s+to|gotta|got\s+to|let'?s)\s+|^i'?d\s+like\s+to\s+",
    re.I)
_COMMAND_VERBS = re.compile(
    r"^(?:set|start|begin|make|create|add|put|remove|delete|clear|cancel|stop|show|list|read|check|open|launch|run|"
    r"mute|unmute|un-?pause|pause|resume|continue|play|skip|lock|sleep|minimi[sz]e|maximi[sz]e|turn|take|write|jot|"
    r"note|mark|tick|cross|find|search|look|translate|convert|define|focus|do|hear|know|see|get|give|tell|go|switch|"
    r"bring|pull|fire|load|raise|lower|increase|decrease|reduce|bump|crank|dismiss|wake|remind|how|what)\b", re.I)

_LEAD_RE = re.compile(
    rf"^(?:{_GREETING}[\s,.!:;-]+|{_ADDRESS}[\s,.!:;-]+|{_WRAPPER}[\s,.!:;-]+)", re.I)

_TRAIL_RE = re.compile(
    r"(?:[\s,.!;:-]+(?:"
    r"for\s+me|for\s+us|right\s+now|right\s+away|straight\s+away|immediately|now|asap|"
    r"if\s+you\s+(?:can|don'?t\s+mind|could)|thanks(?:\s+(?:a\s+lot|so\s+much))?|thank\s+you|thx|ty|cheers|"
    r"please|pls|plz|would\s+you|will\s+you|can\s+you|could\s+you|ok(?:ay)?|buddy|friend|creature|observer|pal"
    r"))+\s*$", re.I)

_JOIN_RE = (
    (re.compile(r"\bun[\s-]pause\b", re.I), "unpause"),
    (re.compile(r"\bre[\s-]sume\b", re.I), "resume"),
)


def normalize_command(text, greetings=True, max_passes=6):
    """Return `text` with polite/filler wrapping removed. Never returns an empty string."""
    original = str(text or "")
    cleaned = original.replace("\u2019", "'").strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        return original

    for pattern, replacement in _JOIN_RE:
        cleaned = pattern.sub(replacement, cleaned)

    for _ in range(max_passes):
        before = cleaned
        match = _LEAD_RE.match(cleaned)
        if match:
            lead = match.group(0).strip(" ,.!:;-").lower()
            rest = cleaned[match.end():].strip()
            keep_greeting = (not greetings) and re.fullmatch(_GREETING + r"|" + _ADDRESS, lead)
            soft_want = _NEEDS_VERB.match(cleaned)
            if keep_greeting:
                break
            if soft_want and not _COMMAND_VERBS.match(rest):
                break
            if rest:
                cleaned = rest
        cleaned = _TRAIL_RE.sub("", cleaned.rstrip(" .!?,;")).strip(" ,.;:-")
        if cleaned == before:
            break

    cleaned = cleaned.rstrip(" .!?,;")
    return cleaned or original.strip()


def strip_determiners(text):
    """'my music' -> 'music', 'the spotify app' -> 'spotify'. Used for app / window names."""
    value = re.sub(r"^(?:up\s+)?(?:the|my|our|this|that|a|an|your|some)\s+", "", text.strip(), flags=re.I)
    value = re.sub(r"\s+(?:app|application|program|window|windows|please)$", "", value, flags=re.I)
    return value.strip(" ,.;:-")


# ---------------------------------------------------------------------------
# Typo tolerance for command words
# ---------------------------------------------------------------------------
# Only words that are rarely typed on purpose in normal chat. A typo is fixed when the word is one
# transposition away (any length), or one edit away for longer words, so "timre", "pasue" and
# "minimze" work while real words such as "time" or "cause" are never rewritten.
COMMAND_WORDS = (
    "pause", "unpause", "resume", "volume", "timer", "timers", "alarm", "alarms", "remind", "reminder", "reminders",
    "minimize", "maximize", "minimise", "maximise", "louder", "quieter", "unmute", "pomodoro", "previous",
    "spotify", "notes", "convert", "translate", "synonym", "synonyms", "antonym", "antonyms", "definition",
    "desktop", "playback", "countdown",
)


def _osa_distance(a, b):
    """Edit distance where swapping two neighbouring letters counts as one edit."""
    rows = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) + 1):
        rows[i][0] = i
    for j in range(len(b) + 1):
        rows[0][j] = j
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            rows[i][j] = min(rows[i - 1][j] + 1, rows[i][j - 1] + 1, rows[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                rows[i][j] = min(rows[i][j], rows[i - 2][j - 2] + 1)
    return rows[-1][-1]


def _fix_word(word):
    lowered = word.lower()
    if len(lowered) < 4 or lowered in COMMAND_WORDS:
        return word
    for target in COMMAND_WORDS:
        if abs(len(target) - len(lowered)) > 1:
            continue
        if _osa_distance(lowered, target) != 1:
            continue
        same_letters = len(target) == len(lowered) and sorted(target) == sorted(lowered)
        if same_letters or (len(target) >= 6 and len(lowered) >= 5):
            return target.capitalize() if word[0].isupper() else target
    return word


def fix_command_typos(text):
    """'set a timre for 5 minutes' -> 'set a timer for 5 minutes'. Leaves quoted text and paths alone."""
    value = str(text or "")
    if re.search(r"[\"\u201c\u201d]|[A-Za-z]:\\|\\\\|/", value):
        return value
    return re.sub(r"[A-Za-z]+", lambda m: _fix_word(m.group(0)), value)
