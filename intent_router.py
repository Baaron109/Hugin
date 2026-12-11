import re
from rapidfuzz import fuzz, process


# Keep this list aligned with the functions accepted by backend.calculate().
_CALC_ROUTER_FUNCTIONS = (
    "arcsin|arccos|arctan|asin|acos|atan|sinh|cosh|tanh|sin|cos|tan|"
    "sqrt|cbrt|pow|exp|ln|log10|log2|log|abs|round|floor|ceil|trunc|"
    "factorial|gcd|lcm|min|max|radians|degrees"
)
_CALC_ROUTER_FUNC_CALL_RE = re.compile(
    rf"\b(?:{_CALC_ROUTER_FUNCTIONS})\s*\(",
    re.I,
)
_CALC_ROUTER_FUNC_WORD_RE = re.compile(
    rf"\b(?:{_CALC_ROUTER_FUNCTIONS})\s+(?:of\s+)?-?\d",
    re.I,
)
_CALC_ROUTER_RAW_RE = re.compile(r"[\d\s+\-*/().,^%!π×÷−]+")
_CALC_ROUTER_WORD_OPERATOR_RE = re.compile(
    r"\b(?:plus|minus|times|multiplied\s+by|divided\s+by|"
    r"raised\s+to(?:\s+the\s+power(?:\s+of)?)?|to\s+the\s+power(?:\s+of)?|"
    r"mod(?:ulo)?|squared|cubed)\b",
    re.I,
)
_CALC_ROUTER_NL_RE = re.compile(
    r"\b(?:\d+(?:\.\d+)?\s*(?:%|percent)\s+of\s+\d|"
    r"(?:square|cube)\s+root\s+of\s+-?\d|"
    r"(?:natural\s+)?log(?:arithm)?\s+of\s+-?\d|"
    r"(?:arc\s+|inverse\s+)?(?:sine|sin|cosine|cos|tangent|tan)\s+(?:of\s+)?-?\d|"
    r"round\s+-?\d+(?:\.\d+)?\s+to\s+\d+\s+(?:decimal|decimals|places|digits|dp)|"
    r"-?\d+(?:\.\d+)?\s*(?:degrees?|deg|°)\s+(?:to|in|into)\s+radians?|"
    r"-?\d+(?:\.\d+)?\s*(?:radians?|rads?)\s+(?:to|in|into)\s+degrees?)\b",
    re.I,
)
_CALC_ROUTER_CONSTANT_RE = re.compile(r"\b(?:pi|tau|e)\b", re.I)


def _has_natural_language_calculation(value: str) -> bool:
    """Recognise spoken arithmetic and named calculator functions."""
    if _CALC_ROUTER_WORD_OPERATOR_RE.search(value):
        return bool(re.search(r"\d", value))
    if _CALC_ROUTER_FUNC_WORD_RE.search(value) or _CALC_ROUTER_NL_RE.search(value):
        return True
    return bool(
        _CALC_ROUTER_CONSTANT_RE.search(value)
        and re.search(r"\d|[+\-*/^]", value)
    )


def _looks_like_calculation(text: str) -> bool:
    """Recognise expressions and the natural-language forms handled by calculate()."""
    value = text.strip().casefold()
    if not value:
        return False

    # A calculator function call is unambiguous, especially min(...) and max(...).
    if _CALC_ROUTER_FUNC_CALL_RE.search(value):
        return True

    # Bare arithmetic and expressions containing calculator constants.
    if _CALC_ROUTER_RAW_RE.fullmatch(value):
        return bool(re.search(r"\d", value) or _CALC_ROUTER_CONSTANT_RE.search(value))

    if _has_natural_language_calculation(value):
        return True

    # Explicit calculator verbs are valid even when the expression is malformed;
    # the calculator can then return its own helpful error.
    return bool(re.search(r"\b(?:calculate|compute|evaluate|work\s+out)\b", value))


# ============================================================
# TYPO CORRECTION & NORMALISATION
# ============================================================

TYPO_VOCABULARY = [
    # Weather & Time
    "weather", "forecast", "temperature", "humidity", "raining", "sunny", "cloudy", "windy",
    "tomorrow", "today", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    # Information & Entertainment
    "news", "headlines", "fact", "trivia", "riddle", "puzzle", "answer", "hint", "clue", "reveal",
    "joke", "jokes", "funny", "laugh",
    "wikipedia", "explain", "describe", "define",
    "recommend", "suggest", "book", "books", "novel", "music", "song", "album", "artist",
    # Memory & Identity
    "location", "city", "country", "preferences", "interests", "genres", "remember", "forget",
    "memory", "memories", "correct", "update",
    "observer", "assistant", "yourself", "address", "honorific", "madam",
    # Desktop & Math
    "calculate", "compute", "evaluate", "multiplied", "divided", "plus", "minus",
    "squared", "cubed", "modulo", "percent", "percentage", "factorial", "radians", "degrees",
    "sine", "cosine", "tangent", "arcsin", "arccos", "arctan", "logarithm", "ceiling",
    "open", "launch", "start", "notepad", "calculator", "paint",
    "morning", "briefing", "daily", "summary",
    "folder", "directory", "file", "document", "spreadsheet", "presentation",
    "desktop", "downloads", "documents", "explorer", "terminal", "task",
    "manager", "chrome", "firefox", "edge", "word", "excel", "powerpoint",
    "outlook", "vscode", "visual", "studio", "code", "discord", "steam",
    "spotify", "photoshop", "settings", "control", "panel", "command",
    "prompt", "browser", "media", "player",
    # Conversational
    "hello", "morning", "afternoon", "evening", "goodbye", "thanks", "interesting",
    "bored", "hobbies", "hobby", "favourite", "favorite", "mood", "feeling"
]

_TYPO_VOCABULARY_SET = frozenset(TYPO_VOCABULARY)

_PRESERVE_TAIL_RE = re.compile(
    r"^(.*?\b(?:my\s+name\s+is|call\s+me|your\s+name\s+is|call\s+yourself|name\s+(?:you|the\s+observer|my\s+observer)|"
    r"location\s+(?:is|to)|live\s+in|based\s+in|moved\s+to|"
    r"remember\s+that|forget\s+about|forget|"
    r"about|explain|describe|define|who\s+is|who\s+was|what\s+is|what\s+are)\s+)(.+)$",
    re.I
)

CONTRACTIONS = {
    "whats": "what is",
    "what's": "what is",
    "whatre": "what are",
    "what're": "what are",
    "whos": "who is",
    "who's": "who is",
    "whore": "who are",
    "who're": "who are",
    "wheres": "where is",
    "where's": "where is",
    "whens": "when is",
    "when's": "when is",
    "whys": "why is",
    "why's": "why is",
    "hows": "how is",
    "how's": "how is",
    "howre": "how are",
    "how're": "how are",
    "im": "i am",
    "i'm": "i am",
    "ive": "i have",
    "i've": "i have",
    "ill": "i will",
    "i'll": "i will",
    "id": "i would",
    "i'd": "i would",
    "dont": "do not",
    "don't": "do not",
    "doesnt": "does not",
    "doesn't": "does not",
    "didnt": "did not",
    "didn't": "did not",
    "cant": "cannot",
    "can't": "cannot",
    "couldnt": "could not",
    "couldn't": "could not",
    "wouldnt": "would not",
    "wouldn't": "would not",
    "shouldnt": "should not",
    "shouldn't": "should not",
    "isnt": "is not",
    "isn't": "is not",
    "arent": "are not",
    "aren't": "are not",
    "wasnt": "was not",
    "wasn't": "was not",
    "werent": "were not",
    "weren't": "were not",
    "its": "it is",
    "it's": "it is",
    "thats": "that is",
    "that's": "that is",
    "theres": "there is",
    "there's": "there is",
    "youre": "you are",
    "you're": "you are",
    "youve": "you have",
    "you've": "you have",
    "youll": "you will",
    "you'll": "you will",
    "theyre": "they are",
    "they're": "they are",
    "lets": "let us",
    "let's": "let us",
    "tmr": "tomorrow",
    "tmrw": "tomorrow",
    "pls": "please",
    "plz": "please",
    "thx": "thanks",
    "u": "you",
    "r": "are",
    "ur": "your",
}

_CONTRACTION_RE = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in sorted(CONTRACTIONS, key=len, reverse=True)) + r")\b",
    re.I
)


def expand_contractions(text: str) -> str:
    """Expand apostrophe-free contractions and shorthand while preserving casing."""
    def _replace(match):
        word = match.group(0)
        expanded = CONTRACTIONS[word.casefold()]
        return expanded.capitalize() if word[0].isupper() else expanded

    return _CONTRACTION_RE.sub(_replace, text)

def correct_typos(message: str) -> str:
    """Expand contractions and fix minor spelling errors while preserving proper nouns and paths."""
    text = message.strip()
    if not text:
        return text

    # Preserve file paths and extensions
    if re.search(r"(?:[A-Za-z]:\\|\\\\|/)|\.[A-Za-z0-9]{1,12}(?:$|\s)", text):
        return text

    # Preserve raw arithmetic
    if re.fullmatch(r"[\d\s+\-*/().]+", text):
        return text

    text = expand_contractions(text)

    match = _PRESERVE_TAIL_RE.match(text)
    if match:
        head, tail = match.group(1), match.group(2)
        return _correct_segment(head) + tail

    return _correct_segment(text)

def _correct_segment(segment: str) -> str:
    tokens = re.findall(r"[A-Za-z']+|[^A-Za-z']+", segment)
    corrected = []
    for token in tokens:
        if not token.isalpha() or len(token) < 4:
            corrected.append(token)
            continue
        lowered = token.casefold()
        if lowered in _TYPO_VOCABULARY_SET:
            corrected.append(token)
            continue
        match = process.extractOne(lowered, TYPO_VOCABULARY, scorer=fuzz.ratio, score_cutoff=82)
        if match:
            word = match[0].capitalize() if token[0].isupper() else match[0]
            corrected.append(word)
        else:
            corrected.append(token)
    return "".join(corrected)


# ============================================================
# RULE-BASED INTENT ROUTER
# ============================================================

class IntentRouter:
    """
    Lightweight rule-based, regex, synonym, and fuzzy phrase router.
    Replaces embedding models with deterministic, zero-startup-latency classification.
    """

    SYNONYM_GROUPS = {
        "weather": {"weather", "forecast", "temperature", "rain", "raining", "sunny", "cloudy", "windy", "snow", "humidity", "storm", "climate"},
        "news": {"news", "headlines", "current events", "world events", "top stories", "breaking"},
        "fact": {"fact", "facts", "trivia", "did you know"},
        "joke": {"joke", "jokes", "funny", "laugh", "humour", "humor"},
        "riddle": {"riddle", "riddles", "puzzle", "brain teaser", "brainteaser"},
        "books": {"book", "books", "novel", "novels", "read", "reading", "author"},
        "music": {"music", "song", "songs", "album", "albums", "artist", "band", "bands", "listen"},
        "launch": {"open", "launch", "start", "run"},
        "calc": {"calculate", "compute", "evaluate", "work out", "solve", "plus", "minus", "multiplied", "divided", "times"}
    }

    FUZZY_INTENT_PHRASES = {
        "weather": [
            "what is the weather", "tell me the weather", "weather forecast please",
            "is it raining", "how hot is it", "how cold is it", "will it rain tomorrow"
        ],
        "news": [
            "show me the latest news", "what is the latest news", "give me a news update",
            "what is happening in the world", "latest headlines"
        ],
        "fact": [
            "tell me an interesting fact", "give me a random fact", "tell me something interesting",
            "give me some trivia", "surprise me with knowledge"
        ],
        "joke": [
            "tell me a joke", "say something funny", "make me laugh", "give me another joke"
        ],
        "riddle": [
            "give me a riddle", "tell me a riddle", "ask me a riddle", "give me a puzzle"
        ],
        "morning": [
            "give me my morning briefing", "start my daily briefing", "morning update", "daily summary"
        ],
        "books": [
            "recommend a book", "suggest a novel", "what should i read", "find me something to read"
        ],
        "music": [
            "recommend music", "suggest a song", "recommend an artist", "find me something to listen to"
        ],
        "memory_query": [
            "what do you remember", "what do you know about me", "show my memories",
            "what have you remembered", "list what you remember"
        ],
        "mood_query": [
            "how are you feeling", "what is your mood", "how are you doing today", "are you okay"
        ]
    }

    # Conversational intents
    GREETING_RE = re.compile(
        r"^(?:hi|hello|hey|hiya|howdy|greetings|yo|sup|good\s+(?:morning|afternoon|evening|day))"
        r"(?:\s+(?:there|again|buddy|friend|creature))?[!.?,\s]*$",
        re.I
    )
    GOODBYE_RE = re.compile(
        r"^(?:bye|goodbye|good\s+bye|see\s+you(?:\s+later|\s+soon)?|cya|take\s+care|"
        r"good\s+night|goodnight|got\s+to\s+go|gotta\s+go|i'm\s+leaving|leaving\s+now|"
        r"talk\s+to\s+you\s+later|ttyl|farewell)[!.?,\s]*$",
        re.I
    )
    ACK_RE = re.compile(
        r"^(?:thanks|thank\s+you(?:\s+so\s+much|\s+very\s+much)?|thx|ty|cheers|"
        r"ok|okay|k|alright|got\s+it|i\s+see|makes\s+sense|fair\s+enough|cool|nice|"
        r"(?:that's|that\s+is)\s+(?:interesting|cool|neat|good|helpful)|interesting)[!.?,\s]*$",
        re.I
    )
    SMALLTALK_RE = re.compile(
        r"\b(?:i'm\s+bored|i\s+am\s+bored|so\s+bored|boring\s+day|"
        r"what\s+are\s+your\s+hobbies|do\s+you\s+have\s+hobbies|what\s+do\s+you\s+like\s+to\s+do|"
        r"what\s+are\s+you\s+doing|what's\s+up|how\s+is\s+your\s+day|"
        r"tell\s+me\s+about\s+yourself|what\s+do\s+you\s+enjoy|favourite\s+subject|favorite\s+subject)\b",
        re.I
    )

    def __init__(self, helpers: dict):
        """
        helpers contains callables from backend for name/observer checks:
        - is_observer_update_request
        - observer_reference_re
        - is_name_update_request
        - name_reference_re
        """
        self.helpers = helpers

    # Desktop file actions (read-only: search and summarise).
    _FOLDER_WORDS = r"(?:folder|directory|downloads?|documents?|desktop|pictures|photos|music|videos)"

    def _desktop_file_intent(self, raw: str, norm: str) -> str | None:
        has_path = bool(re.search(r'["\u201c].+?["\u201d]', raw))
        if re.search(r"\b(?:summari[sz]e|summary\s+of|what(?:'s|\s+is)\s+in|how\s+big\s+is|size\s+of|inspect)\b", norm) and (
                has_path or re.search(rf"\b{self._FOLDER_WORDS}\b|\bfile\b", norm)):
            return "file_summary"
        if re.search(r"\b(?:find|search\s+for|look\s+for|locate|where\s+is)\b", norm) and re.search(r"\bfolders?\b", norm):
            return "folder_search"
        if re.search(r"\b(?:find|search\s+for|look\s+for|locate)\b", norm) and re.search(
                r"\b(?:files?|pdfs?|docx?|xlsx?|spreadsheets?|presentations?)\b|\.[a-z0-9]{2,4}\b", norm):
            return "file_search"
        return None

    def classify(self, message: str, context: dict, has_active_riddle: bool = False) -> tuple[str | None, bool, str | None]:
        """
        Returns (intent, is_functional_command, detected_topic).
        """
        raw = message.strip()
        text = raw.casefold()
        norm = text.replace("\u2019", "'")

        for classifier in (
            self._classify_priority_intents,
            self._classify_contextual_intents,
            self._classify_fallback_intents,
        ):
            result = classifier(raw, norm, text, context, has_active_riddle)
            if result is not None:
                return result

        return None, False, None

    def _classify_priority_intents(self, raw, norm, text, context, has_active_riddle):
        """Run high-priority desktop, identity, preference, and riddle rules."""
        result = self._classify_desktop_intent(raw, norm, text)
        if result is not None:
            return result
        result = self._classify_identity_memory_intent(raw, norm, text)
        if result is not None:
            return result
        result = self._classify_location_preferences_intent(text)
        if result is not None:
            return result
        result = self._classify_app_launch_intent(raw)
        if result is not None:
            return result
        return self._classify_riddle_intent(raw, norm, text, has_active_riddle)

    def _classify_desktop_intent(self, raw, norm, text):
        if re.search(r"\b(minimi[sz]e)\b", text) and re.search(r"\b(all|every)\b", text):
            return "window_minimize_all", True, "windows"
        if re.search(r"\b(show|list|display)\b", text) and re.search(r"\b(open )?windows?\b", text):
            return "window_list", True, "windows"

        file_intent = self._desktop_file_intent(raw, norm)
        if file_intent:
            return file_intent, True, "files"

        # Keep calculator recognition ahead of broad identity and keyword rules.
        if _looks_like_calculation(raw):
            return "calculator", True, "math"
        return None

    def _classify_identity_memory_intent(self, raw, norm, text):
        result = self._classify_identity_intent(raw, norm, text)
        if result is not None:
            return result
        return self._classify_memory_intent(norm)

    def _classify_identity_intent(self, raw, norm, text):
        if self.helpers["is_observer_update_request"](raw):
            return "observer_update", True, "identity"
        if self.helpers["observer_reference_re"].search(norm):
            if re.search(r"\b(clear|forget|delete|remove|erase|reset)\b", norm):
                return "observer_clear", True, "identity"
            return "observer_query", True, "identity"

        if self.helpers["is_name_update_request"](raw):
            return "name_update", True, "identity"
        if self.helpers["name_reference_re"].search(norm):
            if re.search(r"\b(clear|forget|delete|remove|erase|reset|stop|quit|don't|do\s+not)\b", norm):
                return "name_clear", True, "identity"
            if re.search(r"\b(what|who|how|do\s+you|tell|say|show)\b", text):
                return "name_query", True, "identity"
            return "name_update", True, "identity"
        return None

    def _classify_memory_intent(self, norm):
        memory_correction = re.match(
            r"^(?:actually[,\s]+)?(?:correct|update|change)\s+(?:memory|fact|that)\b", norm
        ) or (
            re.search(r"\bchange\s+.+?\s+to\s+.+$", norm)
            and re.search(r"\b(memory|fact|note|remembered)\b", norm)
        )
        if memory_correction:
            return "memory_correct", True, "memory"

        if re.match(
            r"^(?:please\s+)?(?:remember\s+(?:that|this)|make\s+a\s+note\s+that|note\s+that)\s+(.+)$",
            norm,
        ):
            # Standard preferences are handled by the preference rules below.
            if not re.search(r"\bremember\s+(?:that\s+)?i\s+(?:like|love|enjoy|prefer|dislike|hate)\b", norm):
                return "memory_remember_fact", True, "memory"

        if re.search(
            r"\b(what\s+do\s+you\s+remember|what\s+do\s+you\s+know\s+about\s+me|show\s+(?:me\s+)?(?:your\s+)?memor(?:y|ies))\b",
            norm,
        ):
            return "memory_query", True, "memory"

        if re.match(r"^(?:please\s+)?forget\s+(?:about\s+|that\s+)?(.+)$", norm):
            if not re.search(r"\b(my\s+name|your\s+name|my\s+preferences|my\s+interests|location)\b", norm):
                return "memory_forget", True, "memory"
        return None

    def _classify_location_preferences_intent(self, text):
        has_location = bool(re.search(r"\b(location|city|town|country|live in|based in|moved to)\b", text))
        has_change = bool(re.search(r"\b(remember|save|set|change|update|switch|move|clear|forget|delete|remove)\b", text))
        has_question = bool(re.search(r"\b(what|where|which|show|list|tell|display|do you know)\b", text))

        if has_location and (
            has_change
            or re.search(r"\b(?:i\s+live\s+in|i'm\s+based\s+in|i\s+am\s+based\s+in|moved\s+to)\b", text)
        ):
            return "location_update", True, "location"
        if has_location and has_question and not has_change:
            return "location_query", True, "location"

        preference_request = re.search(
            r"\b(i\s+(?:really\s+)?(?:like|love|enjoy|prefer|dislike|hate|do\s+not\s+like|don't\s+like|don't\s+enjoy)|"
            r"i\s+am\s+not\s+interested\s+in|i'm\s+not\s+(?:interested\s+in|into)|"
            r"remember\s+(?:that\s+)?i\s+(?:like|love|enjoy|prefer|dislike|hate|do\s+not\s+like|don't\s+like))\b",
            text,
        )
        if preference_request and not re.search(r"\b(talking\s+to\s+you|chatting|this\s+weather|that\s+joke)\b", text):
            return "preferences_update", True, "preferences"
        return None

    def _classify_app_launch_intent(self, raw):
        if re.match(
            r"^\s*(?:(?:open|launch|start|run)(?:\s+up)?|fire\s+up|boot\s+up|bring\s+up|pull\s+up)\s+"
            r"(?!(?:up|talking|chatting|a\s+conversation|to\s+me|with\s+me|about|more|a\s+bit|and|for|\d)\b).+$",
            raw,
            re.I,
        ):
            return "app_launch", True, "apps"
        return None

    def _classify_riddle_intent(self, raw, norm, text, has_active_riddle):
        if not has_active_riddle:
            return None
        if re.search(r"\b(hints?|clues?)\b", norm):
            return "riddle_hint", True, "riddle"
        if re.search(
            r"\b(give\s*up|giving\s+up|i\s+quit|surrender|stumped|reveal|skip|solution)\b"
            r"|\b(?:can't|cannot|can\s+not)\s+(?:solve|figure|work)\b"
            r"|\b(?:what(?:'s|s|\s+is|\s+was)|tell\s+me|show\s+me|just\s+tell\s+me)\s+(?:me\s+)?the\s+answer\b",
            norm,
        ):
            return "riddle_reveal", True, "riddle"
        if self._looks_like_riddle_answer(norm, text, raw):
            return "riddle_answer", True, "riddle"
        return None

    def _looks_like_riddle_answer(self, norm, text, raw):
        explicit_answer = re.search(
            r"^(?:(?:ok|okay|um|hmm|well|so)[\s,]+)*"
            r"(?:(?:(?:the|my)\s+answer\s+(?:to\s+(?:the|this)\s+riddle\s+)?(?:is|would\s+be|might\s+be))"
            r"|answer\s*:|i\s+(?:think|guess|bet|reckon)\b|could\s+it\s+be\b|"
            r"it\s+(?:must|might|could)\s+be\s+|is\s+it\s+(?:a|an|the)\b)",
            norm,
        )
        short_non_greeting = (
            len(text) < 60
            and not self.GREETING_RE.match(raw)
            and not self.GOODBYE_RE.match(raw)
        )
        return bool(explicit_answer or short_non_greeting)

    def _classify_contextual_intents(self, raw, norm, text, context, has_active_riddle):
        result = self._classify_contextual_followup(text, context)
        if result is not None:
            return result
        return self._classify_conversational_intent(raw, norm, text, context)

    def _classify_contextual_followup(self, text, context):
        current_topic = context.get("current_topic")
        if current_topic == "weather" and re.search(
            r"\b(tomorrow|tmr|this\s+week|next\s+week|monday|tuesday|wednesday|thursday|friday|saturday|sunday|how\s+about)\b",
            text,
        ):
            return "weather", True, "weather"
        if current_topic in ("joke", "fact", "riddle") and re.search(r"\b(another|one\s+more|again|more)\b", text):
            return current_topic, True, current_topic
        if current_topic in ("books", "music") and re.search(r"\b(another|different|something\s+else|more)\b", text):
            return current_topic, True, current_topic
        return None

    def _classify_conversational_intent(self, raw, norm, text, context):
        if self.GREETING_RE.match(raw):
            return "chat_greeting", False, None
        if self.GOODBYE_RE.match(raw):
            return "chat_goodbye", False, None
        if self.ACK_RE.match(raw):
            return "chat_ack", False, context.get("current_topic")
        if self.SMALLTALK_RE.search(norm):
            return "chat_smalltalk", False, "smalltalk"
        return self._classify_keyword_intents(text)

    def _classify_keyword_intents(self, text):
        result = self._classify_briefing_weather_news(text)
        if result is not None:
            return result
        result = self._classify_joke_riddle_fact(text)
        if result is not None:
            return result
        return self._classify_recommendation_intent(text)

    def _classify_briefing_weather_news(self, text):
        if re.search(r"\b(morning\s+briefing|daily\s+briefing|daily\s+update|daily\s+summary)\b", text):
            return "morning", True, "briefing"
        if self._matches_synonyms(text, "weather") and not re.search(r"\b(song|music|book|movie)\b", text):
            return "weather", True, "weather"
        if self._matches_synonyms(text, "news") and not re.search(r"\b(good\s+news|bad\s+news\s+is)\b", text):
            return "news", True, "news"
        return None

    def _classify_joke_riddle_fact(self, text):
        if self._matches_synonyms(text, "joke") and not re.search(r"\bwhat\s+is\s+a\s+joke\b", text):
            return "joke", True, "joke"
        if self._matches_synonyms(text, "riddle") and not re.search(r"\bwhat\s+is\s+a\s+riddle\b", text):
            return "riddle", True, "riddle"
        if self._matches_synonyms(text, "fact") and re.search(r"\b(tell|give|share|random|interesting|another|some)\b", text):
            return "fact", True, "fact"
        return None

    def _classify_recommendation_intent(self, text):
        if re.search(r"\b(recommend|suggest|find\s+me|what\s+should\s+i)\b", text):
            if self._matches_synonyms(text, "books"):
                return "books", True, "books"
            if self._matches_synonyms(text, "music"):
                return "music", True, "music"
        return None

    def _classify_fallback_intents(self, raw, norm, text, context, has_active_riddle):
        if _looks_like_calculation(raw):
            return "calculator", True, "math"

        encyclopedia_match = re.search(
            r"^(?:(?:hey|hi|hello|ok|okay|so|um|please)[\s,]+)*"
            r"(?:(?:can|could|would)\s+you\s+(?:please\s+)?(?:tell\s+me|explain|describe)\s+)?"
            r"(?:who|what|where|when)(?:'s|s|\s+is|\s+are|\s+was|\s+were)\s+"
            r"(?!(?:my|your|this|that|there|it|he|she|they|we|you|i|up|wrong|happening|going|new|the\s+weather|the\s+news|your\s+mood)\b)\S",
            norm,
        ) or re.match(r"^(?:explain|describe|define|tell\s+me\s+about|look\s+up)\s+.+$", norm)
        if encyclopedia_match:
            topic_guess = re.sub(
                r"^(?:who|what|where|when|explain|describe|define|tell\s+me\s+about|look\s+up)\s+",
                "",
                norm,
            ).strip(" ?.")
            return "wikipedia", True, topic_guess or "knowledge"

        best_intent, best_score = self._fuzzy_match_intent(norm)
        if best_intent and best_score >= 80:
            is_cmd = not best_intent.startswith("chat_")
            return best_intent, is_cmd, best_intent

        if context.get("last_bot_question") and len(raw.split()) <= 15:
            return "chat_followup_reply", False, context.get("current_topic")
        return None

    def _matches_synonyms(self, text: str, group_name: str) -> bool:
        words = self.SYNONYM_GROUPS.get(group_name, set())
        for w in words:
            if re.search(r"\b" + re.escape(w) + r"\b", text):
                return True
        return False

    def _fuzzy_match_intent(self, text: str) -> tuple[str | None, float]:
        best_intent = None
        best_score = 0.0
        for intent, phrases in self.FUZZY_INTENT_PHRASES.items():
            match = process.extractOne(text, phrases, scorer=fuzz.token_set_ratio)
            if match and match[1] > best_score:
                best_score = float(match[1])
                best_intent = intent
        return best_intent, best_score
