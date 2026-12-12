"""Characterization tests for lookups.py.

All HTTP is faked, so these run offline. They pin the user-visible replies of the
conversion, dictionary / thesaurus and translation handlers, and the failure
paths (network errors, 404s, malformed JSON, rate limits) of each service.
"""

import pytest
import requests

import lookups
from lookups import Lookups


class FakeResponse:
    def __init__(self, data=None, status=200, bad_json=False):
        self._data = data
        self.status_code = status
        self.ok = status < 400
        self._bad_json = bad_json

    def json(self):
        if self._bad_json:
            raise ValueError("not json")
        return self._data


class FakeNet:
    """Routes requests.get by URL substring to a response, a callable, or an exception."""

    def __init__(self):
        self.routes = []          # [(substring, [responses...])]
        self.calls = []           # [(url, params)]

    def on(self, substring, *responses):
        self.routes.append((substring, list(responses)))

    def __call__(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, params))
        for substring, queue in self.routes:
            if substring in url:
                item = queue.pop(0) if len(queue) > 1 else queue[0]
                if isinstance(item, Exception):
                    raise item
                if callable(item):
                    return item(params)
                return item
        raise AssertionError(f"unexpected request to {url}")

    def urls(self):
        return [url for url, _ in self.calls]


@pytest.fixture
def net(monkeypatch):
    fake = FakeNet()
    monkeypatch.setattr(lookups.requests, "get", fake)
    return fake


@pytest.fixture
def lk():
    return Lookups()


def _boom():
    return requests.ConnectionError("down")


# ---------------------------------------------------------------- handle / dispatch

@pytest.mark.parametrize("message", ["", None, "   ", "x" * 301, "hello there", "what time is it"])
def test_handle_ignores_unrelated_or_oversized_messages(lk, message):
    assert lk.handle(message) is None


def test_handle_strips_please_and_returns_intent(lk):
    assert lk.handle("convert 5 km to miles please!") == ("5 km = 3.1069 miles", "conversion")


def test_handle_fixes_typos_on_second_pass(lk):
    reply, intent = lk.handle("convret 5 km to miles")
    assert intent == "conversion" and reply.startswith("5 km = 3.1069")


# ---------------------------------------------------------------- unit conversion

@pytest.mark.parametrize("message, expected", [
    ("convert 5 km to miles", "5 km = 3.1069 miles"),
    ("how many feet in a mile", "1 mile = 5,280 feet"),
    ("how many cm are in 2 m", "2 m = 200 cm"),
    ("what is 100 f in c", "100 °F = 37.7778 °C"),
    ("convert 0 celsius to kelvin", "0 °C = 273.15 K"),
    ("convert 1,500 g to kg", "1,500 g = 1.5 kg"),
    ("convert an inch to cm", "1 inch = 2.54 cm"),
    ("convert 1 tb to gb", "1 tb = 1,000 gb"),
])
def test_unit_conversions(lk, message, expected):
    assert lk.handle(message) == (expected, "conversion")


def test_unit_dimension_mismatch_message(lk):
    reply, intent = lk.handle("convert 5 kg to km")
    assert intent == "conversion"
    assert reply == "I can't convert mass to length. kg and km measure different things."


def test_conversion_with_unknown_units_is_not_ours(lk):
    assert lk._h_conversion("convert 5 blorps to zonks") is None


def test_conversion_with_one_known_unit_and_one_unknown_is_not_ours(lk):
    assert lk._h_conversion("convert 5 km to zonks") is None


def test_same_currency_needs_no_network(lk, net):
    assert lk._h_conversion("convert 5 usd to usd") == "5 USD is 5 USD, same currency."
    assert net.calls == []


def test_currency_symbol_is_rewritten_to_code(lk, net):
    net.on("frankfurter", FakeResponse({"rates": {"EUR": 0.5}, "date": "2024-01-02"}))
    reply = lk._h_conversion("$10 to eur")
    assert reply == "10 USD = 5 EUR (1 USD = 0.5000 EUR, ECB rate from 2024-01-02)"


# ---------------------------------------------------------------- currency rates

def test_rate_is_cached_between_calls(lk, net):
    net.on("frankfurter", FakeResponse({"rates": {"EUR": 0.9}, "date": "d"}))
    assert lk._rate("USD", "EUR") == (0.9, "d")
    assert lk._rate("USD", "EUR") == (0.9, "d")
    assert len(net.calls) == 1


def test_rate_cache_expires(lk, net, monkeypatch):
    net.on("frankfurter", FakeResponse({"rates": {"EUR": 0.9}, "date": "d1"}),
           FakeResponse({"rates": {"EUR": 0.8}, "date": "d2"}))
    clock = [1000.0]
    monkeypatch.setattr(lookups.time, "time", lambda: clock[0])
    assert lk._rate("USD", "EUR") == (0.9, "d1")
    clock[0] += lookups.RATE_CACHE_SECONDS + 1
    assert lk._rate("USD", "EUR") == (0.8, "d2")


def test_rate_defaults_date_when_missing(lk, net):
    net.on("frankfurter", FakeResponse({"rates": {"EUR": 2}}))
    assert lk._rate("USD", "EUR") == (2.0, "today")


def test_rate_falls_back_to_second_url_after_network_error(lk, net):
    net.on("api.frankfurter.dev", _boom())
    net.on("api.frankfurter.app", FakeResponse({"rates": {"EUR": 3}, "date": "d"}))
    assert lk._rate("USD", "EUR") == (3.0, "d")
    assert len(net.calls) == 2


@pytest.mark.parametrize("first", [
    FakeResponse(status=500),
    FakeResponse(bad_json=True),
    FakeResponse({"rates": {}}),                       # KeyError
    FakeResponse({"rates": {"EUR": "abc"}}),           # ValueError
    FakeResponse(None),                                # TypeError
])
def test_rate_skips_bad_responses_and_tries_next_url(lk, net, first):
    net.on("api.frankfurter.dev", first)
    net.on("api.frankfurter.app", FakeResponse({"rates": {"EUR": 4}, "date": "d"}))
    assert lk._rate("USD", "EUR") == (4.0, "d")


def test_rate_unsupported_on_404(lk, net):
    net.on("frankfurter", FakeResponse(status=404))
    with pytest.raises(lookups._Unsupported):
        lk._rate("USD", "XYZ")
    assert len(net.calls) == 2


def test_rate_unsupported_flag_survives_later_network_error(lk, net):
    net.on("api.frankfurter.dev", FakeResponse(status=422))
    net.on("api.frankfurter.app", _boom())
    with pytest.raises(lookups._Unsupported):
        lk._rate("USD", "XYZ")


def test_rate_unavailable_when_everything_fails(lk, net):
    net.on("api.frankfurter.dev", _boom())
    net.on("api.frankfurter.app", FakeResponse(status=503))
    with pytest.raises(lookups._Unavailable):
        lk._rate("USD", "EUR")


def test_failed_rate_is_not_cached(lk, net):
    net.on("frankfurter", _boom(), _boom(), FakeResponse({"rates": {"EUR": 1.5}, "date": "d"}))
    with pytest.raises(lookups._Unavailable):
        lk._rate("USD", "EUR")
    assert lk._rate("USD", "EUR") == (1.5, "d")


def test_convert_currency_replies(lk, net):
    net.on("frankfurter", FakeResponse(status=404))
    assert lk._convert_currency(5, "USD", "XYZ").startswith("I don't have rates for USD or XYZ.")
    lk2 = Lookups()
    net.routes.clear()
    net.on("frankfurter", _boom())
    assert lk2._convert_currency(5, "USD", "EUR") == \
        "I couldn't reach the exchange-rate service just now. Try again in a moment."


# ---------------------------------------------------------------- dictionary

def _entry(phonetic=None, phonetics=(), meanings=()):
    entry = {"meanings": list(meanings)}
    if phonetic is not None:
        entry["phonetic"] = phonetic
    entry["phonetics"] = list(phonetics)
    return entry


def _meaning(part, *definitions, **extra):
    return {"partOfSpeech": part, "definitions": list(definitions), **extra}


def test_define_full_reply(lk, net):
    net.on("dictionaryapi", FakeResponse([_entry(
        phonetic="/hɛˈloʊ/",
        meanings=[
            _meaning("noun",
                     {"definition": " A greeting. ", "example": " Hello there! "},
                     {"definition": " Another sense. "}),
            _meaning("verb", {"definition": "To greet."}),
        ])]))
    assert lk.handle("define Hello") == (
        "hello /hɛˈloʊ/\n"
        "noun: A greeting.\n"
        "   e.g. \"Hello there!\"\n"
        "   also: Another sense.\n"
        "verb: To greet.", "dictionary")
    assert net.urls() == ["https://api.dictionaryapi.dev/api/v2/entries/en/hello"]


def test_define_phonetic_comes_from_phonetics_list_then_later_entries(lk, net):
    net.on("dictionaryapi", FakeResponse([
        _entry(phonetics=[{"audio": "x"}], meanings=[_meaning("noun", {"definition": "a"})]),
        _entry(phonetics=[{"text": ""}, {"text": "/b/"}], meanings=[]),
    ]))
    assert lk._define("word") == "word /b/\nnoun: a"


def test_define_without_phonetic_has_no_trailing_space(lk, net):
    net.on("dictionaryapi", FakeResponse([_entry(meanings=[_meaning("noun", {"definition": "a"})])]))
    assert lk._define("Word").splitlines()[0] == "word"


def test_define_merges_parts_of_speech_across_entries_and_limits_to_three(lk, net):
    net.on("dictionaryapi", FakeResponse([
        _entry(meanings=[_meaning("noun", {"definition": "n1"}), _meaning("verb", {"definition": "v1"})]),
        _entry(meanings=[_meaning("noun", {"definition": "n2"}), _meaning("adjective", {"definition": "a1"}),
                         _meaning("adverb", {"definition": "r1"})]),
    ]))
    assert lk._define("x") == "x\nnoun: n1\n   also: n2\nverb: v1\nadjective: a1"


def test_define_missing_part_of_speech_is_labelled_word(lk, net):
    net.on("dictionaryapi", FakeResponse([_entry(meanings=[{"definitions": [{"definition": "d"}]}])]))
    assert lk._define("x") == "x\nword: d"


def test_define_skips_also_line_when_second_definition_is_empty(lk, net):
    net.on("dictionaryapi", FakeResponse([_entry(meanings=[
        _meaning("noun", {"definition": "d1"}, {"definition": ""})])]))
    assert lk._define("x") == "x\nnoun: d1"


def test_define_entry_without_definitions(lk, net):
    net.on("dictionaryapi", FakeResponse([_entry(meanings=[])]))
    assert lk._define("zzz") == "I found 'zzz' but no definitions came with it."


@pytest.mark.parametrize("response, expected", [
    (FakeResponse(status=404), "I couldn't find 'zzz' in the dictionary. Check the spelling?"),
    (FakeResponse([]), "I couldn't find 'zzz' in the dictionary. Check the spelling?"),
    (FakeResponse({"title": "No Definitions Found"}), "I couldn't find 'zzz' in the dictionary. Check the spelling?"),
    (FakeResponse(status=500), "I couldn't reach the dictionary just now. Try again in a moment."),
    (FakeResponse(bad_json=True), "I couldn't reach the dictionary just now. Try again in a moment."),
    (_boom(), "I couldn't reach the dictionary just now. Try again in a moment."),
])
def test_define_failure_replies(lk, net, response, expected):
    net.on("dictionaryapi", response)
    assert lk._define("zzz") == expected


@pytest.mark.parametrize("message", [
    "define serendipity", "what is the definition of serendipity", "meaning of the word serendipity",
    "what does serendipity mean", "dictionary entry for serendipity",
])
def test_dictionary_phrasings_route_to_define(lk, net, message):
    net.on("dictionaryapi", FakeResponse([_entry(meanings=[_meaning("noun", {"definition": "luck"})])]))
    assert lk.handle(message) == ("serendipity\nnoun: luck", "dictionary")


@pytest.mark.parametrize("message", ["define it", "what does life mean", "synonyms for you", "antonym of that"])
def test_non_words_are_not_looked_up(lk, net, message):
    assert lk._h_dictionary(message) is None
    assert net.calls == []


# ---------------------------------------------------------------- synonyms / antonyms

def _words(*names):
    return FakeResponse([{"word": n} for n in names])


def test_synonyms_from_datamuse(lk, net):
    net.on("datamuse", _words("glad", "joyful", "cheerful", "happy"))
    assert lk.handle("synonyms for Happy") == ("Synonyms for happy: glad, joyful, cheerful", "dictionary")
    assert net.calls[0][1] == {"rel_syn": "happy", "max": 12}


def test_antonyms_use_rel_ant_and_never_supplement(lk, net):
    net.on("datamuse", _words("sad"))
    assert lk.handle("antonym of happy") == ("Antonyms for happy: sad", "dictionary")
    assert len(net.calls) == 1 and net.calls[0][1] == {"rel_ant": "happy", "max": 12}


def test_few_synonyms_are_topped_up_with_means_like(lk, net):
    def route(params):
        return _words("glad", "joyful") if "rel_syn" in params else _words("glad", "Happy", "elated")
    net.on("datamuse", route)
    assert lk._related("happy", "synonyms") == "Synonyms for happy: glad, joyful, elated"
    assert [call[1] for call in net.calls] == [
        {"rel_syn": "happy", "max": 12}, {"ml": "happy", "max": 12}]


def test_related_is_capped_at_ten_and_deduplicated(lk, net):
    net.on("datamuse", _words(*[f"w{i}" for i in range(6)], "w0", *[f"w{i}" for i in range(6, 12)]))
    reply = lk._related("x", "synonyms")
    assert reply == "Synonyms for x: " + ", ".join(f"w{i}" for i in range(10))


def test_related_falls_back_to_dictionaryapi_lists(lk, net):
    net.on("datamuse", _words())
    net.on("dictionaryapi", FakeResponse([_entry(meanings=[
        _meaning("adjective", {"definition": "d", "synonyms": ["cheery", "Glad"]}, synonyms=["merry"]),
    ])]))
    assert lk._related("glad", "synonyms") == "Synonyms for glad: merry, cheery"


def test_related_fallback_reads_antonyms_key_for_antonyms(lk, net):
    net.on("datamuse", _words())
    net.on("dictionaryapi", FakeResponse([_entry(meanings=[
        _meaning("adjective", {"definition": "d", "antonyms": ["sad"]}, synonyms=["nope"])])]))
    assert lk._related("glad", "antonyms") == "Antonyms for glad: sad"


@pytest.mark.parametrize("dictionary_response", [FakeResponse(status=404), FakeResponse(status=500), _boom()])
def test_related_gives_up_politely_when_nothing_found(lk, net, dictionary_response):
    net.on("datamuse", _boom())
    net.on("dictionaryapi", dictionary_response)
    assert lk._related("zzz", "synonyms") == "I couldn't find any synonyms for 'zzz'."


def test_related_dictionary_fallback_with_no_lists_gives_up(lk, net):
    net.on("datamuse", _words())
    net.on("dictionaryapi", FakeResponse([_entry(meanings=[_meaning("noun", {"definition": "d"})])]))
    assert lk._related("zzz", "antonyms") == "I couldn't find any antonyms for 'zzz'."


@pytest.mark.parametrize("response", [
    _boom(), FakeResponse(status=500), FakeResponse(bad_json=True),
    FakeResponse({"word": "x"}), FakeResponse([5]), FakeResponse(None),
])
def test_datamuse_swallows_failures(net, response):
    net.on("datamuse", response)
    assert Lookups._datamuse({"ml": "x"}) == []


def test_datamuse_skips_non_dict_string_items(net):
    net.on("datamuse", FakeResponse([{"word": "x"}, "oops"]))
    assert Lookups._datamuse({"ml": "x"}) == ["x"]


def test_datamuse_ignores_items_without_word(net):
    net.on("datamuse", FakeResponse([{"word": "a"}, {"score": 1}, {"word": "b"}]))
    assert Lookups._datamuse({"ml": "x"}) == ["a", "b"]


# ---------------------------------------------------------------- translation

def _mm(text, status=200):
    return FakeResponse({"responseData": {"translatedText": text}, "responseStatus": status})


@pytest.mark.parametrize("message", [
    "translate hello to spanish",
    "how do you say hello in spanish",
    "how to say hello in spanish",
    "what is hello in spanish",
    "say hello in spanish",
    "what's the spanish word for hello",
    "spanish for hello",
    "translate hello into spanish",
])
def test_translation_phrasings(lk, net, message):
    net.on("mymemory", _mm("hola"))
    assert lk.handle(message) == ("Spanish: hola", "translation")
    assert net.calls[0][1] == {"q": "hello", "langpair": "en|es"}


def test_translate_from_explicit_source(lk, net):
    net.on("mymemory", _mm("bonjour"))
    assert lk.handle("translate hola from spanish to french") == ("French: bonjour", "translation")
    assert net.calls[0][1]["langpair"] == "es|fr"


def test_translate_to_english_autodetects(lk, net):
    net.on("mymemory", _mm("hello"))
    assert lk._translate("hola", None, "english") == "English: hello"
    assert net.calls[0][1]["langpair"] == "Autodetect|en"


def test_translate_same_language(lk, net):
    assert lk._translate("hola", "Spanish", "spanish") == "That's already spanish."
    assert net.calls == []


def test_translate_empty_and_oversized_input(lk, net):
    assert lk._translate('  ""  ', None, "spanish") == "What should I translate?"
    assert lk._translate("a" * 451, None, "spanish") == \
        "That's too long for me to translate in one go. Try a shorter phrase."
    assert lk._translate("é" * 226, None, "spanish").startswith("That's too long")   # 452 bytes
    assert net.calls == []


def test_translate_strips_quotes_and_unescapes_html(lk, net):
    net.on("mymemory", _mm("  l&#39;eau &amp; vin "))
    assert lk._translate("\u201cwater and wine\u201d", None, "french") == "French: l'eau & vin"
    assert net.calls[0][1]["q"] == "water and wine"


def test_translate_sends_contact_email_when_configured(lk, net, monkeypatch):
    monkeypatch.setenv("CREATURE_TRANSLATE_EMAIL", "me@example.com")
    net.on("mymemory", _mm("hola"))
    lk._translate("hello", None, "spanish")
    assert net.calls[0][1]["de"] == "me@example.com"


def test_translate_omits_email_param_by_default(lk, net, monkeypatch):
    monkeypatch.delenv("CREATURE_TRANSLATE_EMAIL", raising=False)
    net.on("mymemory", _mm("hola"))
    lk._translate("hello", None, "spanish")
    assert "de" not in net.calls[0][1]


@pytest.mark.parametrize("response", [
    _boom(),
    FakeResponse(bad_json=True),
    FakeResponse({}),
    FakeResponse({"responseData": {}}),
    FakeResponse(None),
    FakeResponse({"responseData": {"translatedText": "x"}, "responseStatus": "oops"}),
])
def test_translate_unreachable_replies(lk, net, response):
    net.on("mymemory", response)
    assert lk._translate("hello", None, "spanish") == \
        "I couldn't reach the translation service just now. Try again in a moment."


@pytest.mark.parametrize("response", [
    _mm("MYMEMORY WARNING: YOU USED ALL AVAILABLE FREE TRANSLATIONS FOR TODAY."),
    _mm("anything", status=429),
    _mm("anything", status="429"),
])
def test_translate_quota_reply(lk, net, response):
    net.on("mymemory", response)
    assert lk._translate("hello", None, "spanish") == (
        "I've used up today's free translations. "
        "They reset daily (set CREATURE_TRANSLATE_EMAIL to raise the limit).")


@pytest.mark.parametrize("response", [_mm("x", status=403), _mm("", status=200), _mm("   ")])
def test_translate_failure_reply(lk, net, response):
    net.on("mymemory", response)
    assert lk._translate("hello", None, "spanish") == "I couldn't translate that one."


def test_translate_status_defaults_to_ok_when_absent(lk, net):
    net.on("mymemory", FakeResponse({"responseData": {"translatedText": "hola"}}))
    assert lk._translate("hello", None, "spanish") == "Spanish: hola"


def test_translate_unknown_language_gets_helpful_reply(lk, net):
    reply, intent = lk.handle("translate hello to klingonese")
    assert intent == "translation"
    assert reply.startswith("I don't know the language 'klingonese'.")


def test_translate_unknown_language_requires_language_like_suffix(lk, net):
    assert lk._h_translation("translate hello to bed") is None


def test_long_what_is_phrases_are_left_to_other_handlers(lk, net):
    assert lk._h_translation("what is the meaning of life and everything else in spanish") is None
    assert net.calls == []
