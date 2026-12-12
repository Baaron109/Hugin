"""
lookups.py - quick-answer skills for the desktop creature backend.

  1. Unit conversion (offline) and currency conversion (Frankfurter / ECB rates)
  2. Dictionary definitions (dictionaryapi.dev), synonyms and antonyms (Datamuse)
  3. Translation (MyMemory)

None of these need an API key.

Usage from backend.py:

    lookups = Lookups()
    result = lookups.handle(user_text)     # (reply, intent) or None if the message isn't for us

`intent` is one of "conversion", "dictionary" or "translation", so the dialogue
engine can tune mood for each.

Optional: set the environment variable CREATURE_TRANSLATE_EMAIL to any real email
address and MyMemory raises the free translation quota from 5,000 to 50,000
characters per day.
"""

import html
import logging
import os
import re
import time

import requests

from phrasing import fix_command_typos, normalize_command

log = logging.getLogger(__name__)

HEADERS = {"User-Agent": "DesktopCreature/1.0 (personal desktop assistant)"}
HTTP_TIMEOUT = 6
RATE_CACHE_SECONDS = 600
RATE_URLS = ("https://api.frankfurter.dev/v1/latest", "https://api.frankfurter.app/latest")


class _Unsupported(Exception):
    """The service doesn't know this currency / word."""


class _Unavailable(Exception):
    """The service couldn't be reached."""


# ============================================================
# UNIT TABLE
# ============================================================

_UNITS = {}                       # alias -> (dimension, factor to the dimension's base unit, display name)


def _add(dimension, display, factor, *aliases):
    for alias in (display.lower(),) + tuple(a.lower() for a in aliases):
        _UNITS.setdefault(alias, (dimension, factor, display))


# length (base: metre)
_add("length", "mm", 0.001, "millimeter", "millimeters", "millimetre", "millimetres")
_add("length", "cm", 0.01, "centimeter", "centimeters", "centimetre", "centimetres")
_add("length", "m", 1.0, "meter", "meters", "metre", "metres")
_add("length", "km", 1000.0, "kilometer", "kilometers", "kilometre", "kilometres", "kms")
_add("length", "in", 0.0254, "inch", "inches", '"')
_add("length", "ft", 0.3048, "foot", "feet", "'")
_add("length", "yd", 0.9144, "yard", "yards")
_add("length", "mi", 1609.344, "mile", "miles")
_add("length", "nmi", 1852.0, "nautical mile", "nautical miles")
# mass (base: kilogram)
_add("mass", "mg", 1e-6, "milligram", "milligrams")
_add("mass", "g", 0.001, "gram", "grams", "gramme", "grammes")
_add("mass", "kg", 1.0, "kilogram", "kilograms", "kilo", "kilos")
_add("mass", "tonne", 1000.0, "tonnes", "metric ton", "metric tons")
_add("mass", "oz", 0.028349523125, "ounce", "ounces")
_add("mass", "lb", 0.45359237, "lbs", "pound", "pounds")
_add("mass", "st", 6.35029318, "stone", "stones")
_add("mass", "US ton", 907.18474, "ton", "tons", "short ton", "short tons")
# volume (base: litre; US customary unless it says imperial)
_add("volume", "ml", 0.001, "milliliter", "milliliters", "millilitre", "millilitres")
_add("volume", "cl", 0.01, "centiliter", "centiliters", "centilitre", "centilitres")
_add("volume", "dl", 0.1, "deciliter", "deciliters", "decilitre", "decilitres")
_add("volume", "l", 1.0, "liter", "liters", "litre", "litres")
_add("volume", "m3", 1000.0, "cubic meter", "cubic meters", "cubic metre", "cubic metres", "m\u00b3")
_add("volume", "tsp", 0.00492892159375, "teaspoon", "teaspoons")
_add("volume", "tbsp", 0.01478676478125, "tablespoon", "tablespoons")
_add("volume", "fl oz", 0.0295735295625, "floz", "fluid ounce", "fluid ounces")
_add("volume", "cup", 0.2365882365, "cups")
_add("volume", "pint", 0.473176473, "pints", "pt")
_add("volume", "quart", 0.946352946, "quarts", "qt")
_add("volume", "gallon", 3.785411784, "gallons", "gal")
_add("volume", "imperial pint", 0.56826125, "imperial pints", "uk pint", "uk pints")
_add("volume", "imperial gallon", 4.54609, "imperial gallons", "uk gallon", "uk gallons")
# area (base: square metre)
_add("area", "m\u00b2", 1.0, "m2", "sq m", "sqm", "square meter", "square meters", "square metre", "square metres")
_add("area", "cm\u00b2", 1e-4, "cm2", "sq cm", "square centimeter", "square centimeters", "square centimetre", "square centimetres")
_add("area", "km\u00b2", 1e6, "km2", "sq km", "square kilometer", "square kilometers", "square kilometre", "square kilometres")
_add("area", "ha", 10000.0, "hectare", "hectares")
_add("area", "acre", 4046.8564224, "acres")
_add("area", "ft\u00b2", 0.09290304, "ft2", "sq ft", "sqft", "square foot", "square feet")
_add("area", "in\u00b2", 0.00064516, "in2", "sq in", "square inch", "square inches")
_add("area", "yd\u00b2", 0.83612736, "yd2", "sq yd", "square yard", "square yards")
_add("area", "mi\u00b2", 2589988.110336, "mi2", "sq mi", "square mile", "square miles")
# speed (base: m/s)
_add("speed", "m/s", 1.0, "mps", "meters per second", "metres per second")
_add("speed", "km/h", 1 / 3.6, "kph", "kmh", "kmph", "km per hour", "kilometers per hour", "kilometres per hour")
_add("speed", "mph", 0.44704, "mi/h", "miles per hour")
_add("speed", "knot", 0.514444444, "knots", "kt", "kts")
_add("speed", "ft/s", 0.3048, "fps", "feet per second")
_add("speed", "mach", 340.29)
# time (base: second)
_add("time", "ms", 0.001, "millisecond", "milliseconds")
_add("time", "s", 1.0, "sec", "secs", "second", "seconds")
_add("time", "min", 60.0, "mins", "minute", "minutes")
_add("time", "h", 3600.0, "hr", "hrs", "hour", "hours")
_add("time", "day", 86400.0, "days")
_add("time", "week", 604800.0, "weeks")
_add("time", "month", 2629800.0, "months")
_add("time", "year", 31557600.0, "years", "yr", "yrs")
# digital storage (base: byte)
_add("data", "bit", 0.125, "bits")
_add("data", "byte", 1.0, "bytes")
_add("data", "kB", 1e3, "kb", "kilobyte", "kilobytes")
_add("data", "MB", 1e6, "mb", "megabyte", "megabytes")
_add("data", "GB", 1e9, "gb", "gigabyte", "gigabytes")
_add("data", "TB", 1e12, "tb", "terabyte", "terabytes")
_add("data", "PB", 1e15, "pb", "petabyte", "petabytes")
_add("data", "KiB", 1024.0, "kib", "kibibyte", "kibibytes")
_add("data", "MiB", 1024.0 ** 2, "mib", "mebibyte", "mebibytes")
_add("data", "GiB", 1024.0 ** 3, "gib", "gibibyte", "gibibytes")
_add("data", "TiB", 1024.0 ** 4, "tib", "tebibyte", "tebibytes")
_add("data", "kbit", 125.0, "kilobit", "kilobits", "kbps")
_add("data", "Mbit", 125000.0, "mbit", "megabit", "megabits", "mbps")
_add("data", "Gbit", 125000000.0, "gbit", "gigabit", "gigabits", "gbps")
# energy (base: joule)
_add("energy", "J", 1.0, "joule", "joules")
_add("energy", "kJ", 1000.0, "kj", "kilojoule", "kilojoules")
_add("energy", "cal", 4.184, "small calorie", "small calories")
_add("energy", "kcal", 4184.0, "kilocalorie", "kilocalories", "calorie", "calories")
_add("energy", "Wh", 3600.0, "wh", "watt hour", "watt hours")
_add("energy", "kWh", 3.6e6, "kwh", "kilowatt hour", "kilowatt hours")
_add("energy", "BTU", 1055.05585262, "btu", "btus")
# pressure (base: pascal)
_add("pressure", "Pa", 1.0, "pa", "pascal", "pascals")
_add("pressure", "kPa", 1000.0, "kpa", "kilopascal", "kilopascals")
_add("pressure", "bar", 1e5, "bars")
_add("pressure", "mbar", 100.0, "millibar", "millibars", "hpa", "hectopascal", "hectopascals")
_add("pressure", "psi", 6894.757293168, "pounds per square inch")
_add("pressure", "atm", 101325.0, "atmosphere", "atmospheres")
_add("pressure", "mmHg", 133.322387415, "mmhg", "torr")
# temperature (affine - handled separately)
_add("temperature", "\u00b0C", 0.0, "c", "celsius", "centigrade")
_add("temperature", "\u00b0F", 0.0, "f", "fahrenheit")
_add("temperature", "K", 0.0, "k", "kelvin")


def _find_unit(raw):
    text = raw.lower().strip().strip(".?!,")
    text = text.replace("\u00b0", "")
    text = re.sub(r"^(?:degrees?|deg)\s+", "", text)
    text = re.sub(r"^(?:the|some)\s+", "", text)
    text = re.sub(r"\s+", " ", text)
    if not text:
        return None
    if text in _UNITS:
        return _UNITS[text]
    if text.endswith("s") and text[:-1] in _UNITS:
        return _UNITS[text[:-1]]
    return None


def _to_celsius(value, unit):
    if unit == "\u00b0C":
        return value
    if unit == "\u00b0F":
        return (value - 32) * 5 / 9
    return value - 273.15


def _from_celsius(value, unit):
    if unit == "\u00b0C":
        return value
    if unit == "\u00b0F":
        return value * 9 / 5 + 32
    return value + 273.15


def _convert_units(amount, src, dst):
    dim_a, factor_a, name_a = src
    dim_b, factor_b, name_b = dst
    if dim_a == "temperature":
        return _from_celsius(_to_celsius(amount, name_a), name_b)
    return amount * factor_a / factor_b


def _parse_amount(amount_text):
    amount_text = (amount_text or "1").lower()
    if amount_text in ("a", "an", "one"):
        return 1.0
    return float(amount_text.replace(",", ""))


def _fmt(value):
    if value == 0:
        return "0"
    magnitude = abs(value)
    if magnitude >= 1e12 or magnitude < 1e-4:
        return f"{value:.4g}"
    return f"{value:,.4f}".rstrip("0").rstrip(".")


# ============================================================
# CURRENCY NAMES
# ============================================================

_ECB_CODES = set(
    "AUD BGN BRL CAD CHF CNY CZK DKK EUR GBP HKD HUF IDR ILS INR ISK JPY KRW MXN MYR NOK NZD "
    "PHP PLN RON SEK SGD THB TRY USD ZAR".split())

_CURRENCY_NAMES = {
    "dollar": "USD", "dollars": "USD", "buck": "USD", "bucks": "USD", "us dollar": "USD", "us dollars": "USD",
    "american dollar": "USD", "american dollars": "USD",
    "euro": "EUR", "euros": "EUR",
    "pound sterling": "GBP", "pounds sterling": "GBP", "british pound": "GBP", "british pounds": "GBP",
    "sterling": "GBP", "quid": "GBP",
    "yen": "JPY", "japanese yen": "JPY",
    "yuan": "CNY", "renminbi": "CNY", "rmb": "CNY", "chinese yuan": "CNY",
    "franc": "CHF", "francs": "CHF", "swiss franc": "CHF", "swiss francs": "CHF",
    "rupee": "INR", "rupees": "INR", "indian rupee": "INR", "indian rupees": "INR",
    "won": "KRW", "korean won": "KRW",
    "peso": "MXN", "pesos": "MXN", "mexican peso": "MXN", "mexican pesos": "MXN",
    "real": "BRL", "reais": "BRL", "brazilian real": "BRL",
    "rand": "ZAR", "lira": "TRY", "turkish lira": "TRY",
    "zloty": "PLN", "zlotys": "PLN", "baht": "THB", "shekel": "ILS", "shekels": "ILS",
    "ringgit": "MYR", "rupiah": "IDR", "forint": "HUF", "koruna": "CZK", "leu": "RON",
    "canadian dollar": "CAD", "canadian dollars": "CAD",
    "australian dollar": "AUD", "australian dollars": "AUD",
    "new zealand dollar": "NZD", "new zealand dollars": "NZD", "nz dollar": "NZD", "nz dollars": "NZD",
    "hong kong dollar": "HKD", "hong kong dollars": "HKD",
    "singapore dollar": "SGD", "singapore dollars": "SGD",
}
_CURRENCY_SYMBOLS = {"$": "USD", "\u20ac": "EUR", "\u00a3": "GBP", "\u00a5": "JPY"}
_POUND_WORDS = {"pound", "pounds", "quid"}


def _find_currency(raw):
    text = raw.strip().strip(".?!,")
    lowered = re.sub(r"\s+", " ", text.lower())
    if lowered in _CURRENCY_NAMES:
        return _CURRENCY_NAMES[lowered]
    if lowered in _POUND_WORDS:
        return "GBP"
    if re.fullmatch(r"[A-Za-z]{3}", text):
        code = text.upper()
        if code in _ECB_CODES or text.isupper():          # lower-case unknown 3-letter words stay words
            return code
    return None


# ============================================================
# LANGUAGES
# ============================================================

_LANGUAGES = {
    "english": "en", "spanish": "es", "french": "fr", "german": "de", "italian": "it",
    "portuguese": "pt", "dutch": "nl", "greek": "el", "turkish": "tr", "russian": "ru",
    "ukrainian": "uk", "polish": "pl", "czech": "cs", "slovak": "sk", "hungarian": "hu",
    "romanian": "ro", "bulgarian": "bg", "serbian": "sr", "croatian": "hr", "swedish": "sv",
    "norwegian": "no", "danish": "da", "finnish": "fi", "arabic": "ar", "hebrew": "he",
    "persian": "fa", "farsi": "fa", "hindi": "hi", "urdu": "ur", "bengali": "bn",
    "chinese": "zh-CN", "mandarin": "zh-CN", "traditional chinese": "zh-TW", "cantonese": "zh-TW",
    "japanese": "ja", "korean": "ko", "vietnamese": "vi", "thai": "th", "indonesian": "id",
    "malay": "ms", "filipino": "tl", "tagalog": "tl", "swahili": "sw", "latin": "la",
    "irish": "ga", "welsh": "cy", "icelandic": "is", "catalan": "ca", "albanian": "sq",
}
def _language_pair(src_name, dst_name):
    """(source code, target code) for MyMemory; the source is guessed when not given."""
    dst = _LANGUAGES[dst_name.lower()]
    if src_name:
        return _LANGUAGES[src_name.lower()], dst
    return ("en" if dst != "en" else "Autodetect"), dst


_LANG_ALT = "|".join(sorted((re.escape(name) for name in _LANGUAGES), key=len, reverse=True))

# ============================================================
# PATTERNS
# ============================================================

_AMT = r"(?P<amt>-?\d[\d,]*(?:\.\d+)?|-?\.\d+|an?|one)"
_RX_CONVERT = re.compile(
    r"^(?:please\s+)?(?:(?:convert|change|turn|express|put|what(?:'s|\s+is)|whats|how\s+much\s+(?:is|are)|"
    rf"how\s+(?:far|long|heavy|tall|big|much)\s+is)\s+)?{_AMT}\s*"
    r"(?P<src>[^\d\s][^\s]*(?:\s+[^\s]+){0,3}?)\s+(?:worth\s+)?(?:to|in|into|as|equals?)\s+(?P<dst>[^\s].*)$", re.I)
_RX_HOW_MANY = re.compile(
    rf"^(?:please\s+)?how\s+many\s+(?P<dst>[^\d\s][^\s]*(?:\s+[^\s]+){{0,3}}?)\s+(?:are\s+|is\s+)?(?:in|is)\s+(?:{_AMT}\s*)?(?P<src>[^\d\s].*)$", re.I)
_RX_CURRENCY_SYMBOL = re.compile(r"([$\u20ac\u00a3\u00a5])\s*(\d[\d,]*(?:\.\d+)?)")

_WORD = r"(?P<w>[a-z][a-z'-]*(?:\s[a-z][a-z'-]*)?)"
_ASK = (r"(?:(?:what(?:'s|\s+is|\s+are)|give\s+me|list|find|show\s+me|tell\s+me|get\s+me|i\s+need|got)\s+)?"
        r"(?:(?:some|a|an|the|another|any)\s+)?")
_RX_DEFINE = re.compile(
    r"^(?:please\s+)?(?:define|definition\s+of|(?:(?:what(?:'s|\s+is)|look\s*up|find|get|give\s+me|tell\s+me)\s+)?(?:the\s+)?(?:definition|meaning)\s+of|"
    r"dictionary\s+entry\s+for)"
    rf"\s+(?:the\s+)?(?:word\s+)?{_WORD}$", re.I)
_RX_MEANS = re.compile(
    rf"^(?:please\s+)?(?:(?:tell|show)\s+me\s+)?what(?:\s+does|\s+do|'s|\s+is)?\s+(?:the\s+word\s+)?{_WORD}\s+means?$", re.I)
_RX_SYNONYM = re.compile(
    rf"^(?:please\s+)?{_ASK}(?:synonyms?(?:\s+(?:for|of|to))?|(?:different|other|similar|alternative|better|fancier|simpler)\s+words?\s+(?:for|of|to)|"
    r"another\s+word\s+(?:for|of|to)|words?\s+(?:that\s+mean|meaning|like|similar\s+to)(?:\s+the\s+same\s+as)?|"
    rf"other\s+words?\s+for)\s+{_WORD}$", re.I)
_RX_ANTONYM = re.compile(
    rf"^(?:please\s+)?{_ASK}(?:antonyms?(?:\s+(?:for|of|to))?|opposites?(?:\s+word)?(?:\s+(?:of|for|to))?|"
    r"word\s+(?:that\s+means\s+)?(?:the\s+)?opposite\s+(?:of|to))"
    rf"\s+{_WORD}$", re.I)
_NOT_WORDS = {"that", "this", "it", "he", "she", "they", "you", "we", "i", "these", "those", "which", "what", "who",
              "life", "love", "me", "my"}

_RX_TRANSLATE_FROM = re.compile(
    rf"^(?:please\s+)?translate\s+(?P<text>.+?)\s+from\s+(?P<src>{_LANG_ALT})\s+(?:in)?to\s+(?P<dst>{_LANG_ALT})$", re.I)
_RX_TRANSLATE = re.compile(rf"^(?:please\s+)?translate\s+(?P<text>.+?)\s+(?:in)?to\s+(?P<dst>{_LANG_ALT})$", re.I)
_RX_TRANSLATE_UNKNOWN = re.compile(r"^(?:please\s+)?translate\s+.+?\s+(?:in)?to\s+(?P<bad>[a-z]+)$", re.I)
_RX_HOW_SAY = re.compile(
    rf"^(?:please\s+)?how\s+(?:do\s+(?:you|i|we)|would\s+(?:you|i)|can\s+(?:i|you)|should\s+i|to)\s+say\s+(?P<text>.+?)\s+in\s+(?P<dst>{_LANG_ALT})$", re.I)
_RX_LANG_FOR = re.compile(
    rf"^(?:please\s+)?(?:what(?:'s|\s+is)\s+)?(?:the\s+)?(?P<dst>{_LANG_ALT})\s+(?:word\s+|translation\s+)?(?:for|of)\s+(?P<text>.+)$", re.I)
_RX_WHAT_IS_IN = re.compile(
    rf"^(?:please\s+)?(?:what(?:'s|\s+is)|say)\s+(?P<text>.+?)\s+in\s+(?P<dst>{_LANG_ALT})$", re.I)


class Lookups:
    def __init__(self):
        self._rate_cache = {}            # (base, quote) -> (rate, date, fetched_at)

    # ---------- public ----------

    def handle(self, message):
        text = str(message or "").replace("\u2019", "'")
        text = re.sub(r"\s+", " ", text).strip()
        text = re.sub(r"[,\s]*\bplease$", "", text, flags=re.I).rstrip(" .!?")
        if not text or len(text) > 300:
            return None
        text = normalize_command(text)      # "could you convert 5 km to miles for me?" -> "convert 5 km to miles"
        result = self._dispatch(text)
        if result is None:                  # second chance for typos: "convret 5 km to miles"
            fixed = fix_command_typos(text)
            if fixed != text:
                result = self._dispatch(fixed)
        return result

    def _dispatch(self, text):
        for handler, intent in ((self._h_conversion, "conversion"),
                                (self._h_dictionary, "dictionary"),
                                (self._h_translation, "translation")):
            reply = handler(text)
            if reply is not None:
                return reply, intent
        return None

    # ---------- conversion ----------

    def _h_conversion(self, text):
        text = _RX_CURRENCY_SYMBOL.sub(lambda m: f"{m.group(2)} {_CURRENCY_SYMBOLS[m.group(1)]}", text)

        match = _RX_CONVERT.match(text) or _RX_HOW_MANY.match(text)
        if not match:
            return None

        amount = _parse_amount(match.group("amt"))
        src_raw, dst_raw = match.group("src"), match.group("dst")

        src_unit, dst_unit = _find_unit(src_raw), _find_unit(dst_raw)
        if src_unit and dst_unit:
            return self._convert_known_units(amount, (src_raw, src_unit), (dst_raw, dst_unit))

        src_cur, dst_cur = _find_currency(src_raw), _find_currency(dst_raw)
        if src_cur and dst_cur:
            return self._convert_currency(amount, src_cur, dst_cur)
        return None

    def _convert_known_units(self, amount, source, target):
        (src_raw, src_unit), (dst_raw, dst_unit) = source, target
        if src_unit[0] != dst_unit[0]:
            return f"I can't convert {src_unit[0]} to {dst_unit[0]}. {src_raw.strip()} and {dst_raw.strip()} measure different things."
        result = _convert_units(amount, src_unit, dst_unit)
        return f"{_fmt(amount)} {self._label(src_raw, src_unit)} = {_fmt(result)} {self._label(dst_raw, dst_unit)}"

    @staticmethod
    def _label(raw, unit):
        if unit[0] == "temperature":
            return unit[2]
        return re.sub(r"\s+", " ", raw.strip().strip(".?!,")).lower()

    def _convert_currency(self, amount, src, dst):
        if src == dst:
            return f"{_fmt(amount)} {src} is {_fmt(amount)} {dst}, same currency."
        try:
            rate, date = self._rate(src, dst)
        except _Unsupported:
            return (f"I don't have rates for {src} or {dst}. I use European Central Bank rates, "
                    "which cover about 30 major currencies (no crypto).")
        except _Unavailable:
            return "I couldn't reach the exchange-rate service just now. Try again in a moment."
        return f"{_fmt(amount)} {src} = {_fmt(amount * rate)} {dst} (1 {src} = {rate:.4f} {dst}, ECB rate from {date})"

    def _rate(self, base, quote):
        key = (base, quote)
        cached = self._cached_rate(key)
        if cached:
            return cached

        unsupported = False
        for url in RATE_URLS:
            try:
                rate, date = self._fetch_rate(url, base, quote)
            except _Unsupported:
                unsupported = True
            except _Unavailable:
                log.debug("rate lookup via %s failed for %s->%s", url, base, quote)
            else:
                self._rate_cache[key] = (rate, date, time.time())
                return rate, date
        raise (_Unsupported() if unsupported else _Unavailable())

    def _cached_rate(self, key):
        cached = self._rate_cache.get(key)
        if cached and time.time() - cached[2] < RATE_CACHE_SECONDS:
            return cached[0], cached[1]
        return None

    @staticmethod
    def _fetch_rate(url, base, quote):
        try:
            response = requests.get(url, params={"base": base, "symbols": quote}, headers=HEADERS, timeout=HTTP_TIMEOUT)
        except requests.RequestException:
            raise _Unavailable()
        if response.status_code in (404, 422):
            raise _Unsupported()
        if not response.ok:
            raise _Unavailable()
        try:
            data = response.json()
            return float(data["rates"][quote]), data.get("date", "today")
        except (ValueError, KeyError, TypeError):
            raise _Unavailable()

    # ---------- dictionary / synonyms / antonyms ----------

    def _h_dictionary(self, text):
        match = _RX_SYNONYM.match(text)
        if match and self._real_word(match.group("w")):
            return self._related(match.group("w"), "synonyms")
        match = _RX_ANTONYM.match(text)
        if match and self._real_word(match.group("w")):
            return self._related(match.group("w"), "antonyms")
        match = _RX_DEFINE.match(text) or _RX_MEANS.match(text)
        if match and self._real_word(match.group("w")):
            return self._define(match.group("w"))
        return None

    @staticmethod
    def _real_word(word):
        return not set(word.lower().split()) & _NOT_WORDS

    def _dictionary_entries(self, word):
        try:
            response = requests.get(f"https://api.dictionaryapi.dev/api/v2/entries/en/{requests.utils.quote(word.lower())}",
                                    headers=HEADERS, timeout=HTTP_TIMEOUT)
        except requests.RequestException:
            raise _Unavailable()
        if response.status_code == 404:
            raise _Unsupported()
        if not response.ok:
            raise _Unavailable()
        try:
            data = response.json()
        except ValueError:
            raise _Unavailable()
        if not isinstance(data, list) or not data:
            raise _Unsupported()
        return data

    def _define(self, word):
        try:
            entries = self._dictionary_entries(word)
        except _Unsupported:
            return f"I couldn't find '{word}' in the dictionary. Check the spelling?"
        except _Unavailable:
            return "I couldn't reach the dictionary just now. Try again in a moment."

        by_part = self._group_by_part(entries)
        if not by_part:
            return f"I found '{word}' but no definitions came with it."

        lines = [f"{word.lower()} {self._first_phonetic(entries)}".strip()]
        for part, definitions in list(by_part.items())[:3]:
            lines.extend(self._format_part(part, definitions))
        return "\n".join(lines)

    @staticmethod
    def _first_phonetic(entries):
        phonetic = ""
        for entry in entries:
            phonetic = entry.get("phonetic") or next((p.get("text") for p in entry.get("phonetics", []) if p.get("text")), "")
            if phonetic:
                break
        return phonetic

    @staticmethod
    def _group_by_part(entries):
        by_part = {}
        for entry in entries:
            for meaning in entry.get("meanings", []):
                part = meaning.get("partOfSpeech") or "word"
                by_part.setdefault(part, []).extend(meaning.get("definitions", []))
        return by_part

    @staticmethod
    def _format_part(part, definitions):
        first = definitions[0]
        lines = [f"{part}: {first.get('definition', '').strip()}"]
        if first.get("example"):
            lines.append(f"   e.g. \"{first['example'].strip()}\"")
        if len(definitions) > 1 and definitions[1].get("definition"):
            lines.append(f"   also: {definitions[1]['definition'].strip()}")
        return lines

    def _related(self, word, kind):
        relation = "rel_syn" if kind == "synonyms" else "rel_ant"
        words = self._datamuse({relation: word.lower()})
        if kind == "synonyms" and len(words) < 3:
            self._add_similar_meaning(words, word)
        if not words:                                   # last resort: dictionaryapi's own lists
            words = self._dictionary_related(word, kind)
        words = list(dict.fromkeys(w for w in words if w.lower() != word.lower()))[:10]
        if not words:
            return f"I couldn't find any {kind} for '{word}'."
        return f"{kind.capitalize()} for {word.lower()}: {', '.join(words)}"

    def _add_similar_meaning(self, words, word):
        """Top up a short synonym list (in place) with Datamuse's 'means like' matches."""
        for extra in self._datamuse({"ml": word.lower()}):
            if extra not in words and extra.lower() != word.lower():
                words.append(extra)

    def _dictionary_related(self, word, kind):
        try:
            entries = self._dictionary_entries(word)
        except (_Unsupported, _Unavailable):
            log.debug("dictionaryapi had no %s for %r", kind, word)
            return []
        words = []
        for meaning in (m for entry in entries for m in entry.get("meanings", [])):
            words.extend(meaning.get(kind, []))
            for definition in meaning.get("definitions", []):
                words.extend(definition.get(kind, []))
        return words

    @staticmethod
    def _datamuse(params):
        try:
            response = requests.get("https://api.datamuse.com/words", params={**params, "max": 12},
                                    headers=HEADERS, timeout=HTTP_TIMEOUT)
            if response.ok:
                return [item["word"] for item in response.json() if "word" in item]
        except (requests.RequestException, ValueError, KeyError, TypeError):
            log.debug("datamuse lookup failed for %s", params, exc_info=True)
        return []

    # ---------- translation ----------

    def _h_translation(self, text):
        match = _RX_TRANSLATE_FROM.match(text)
        if match:
            return self._translate(match.group("text"), match.group("src"), match.group("dst"))
        for rx in (_RX_TRANSLATE, _RX_HOW_SAY, _RX_WHAT_IS_IN, _RX_LANG_FOR):
            match = rx.match(text)
            if match:
                if rx in (_RX_WHAT_IS_IN, _RX_LANG_FOR) and len(match.group("text").split()) > 6:
                    return None
                return self._translate(match.group("text"), None, match.group("dst"))
        match = _RX_TRANSLATE_UNKNOWN.match(text)
        if match and re.search(r"(?:ish|ese|ian|ean|ic|ali|ino|an|on)$", match.group("bad"), re.I):
            return (f"I don't know the language '{match.group('bad')}'. I can translate to and from "
                    "English, Spanish, French, German, Italian, Greek, Turkish, Russian, Arabic, Chinese, "
                    "Japanese, Korean and about 30 more.")
        return None

    def _translate(self, phrase, src_name, dst_name):
        phrase = phrase.strip().strip("\"'\u201c\u201d")
        if not phrase:
            return "What should I translate?"
        if len(phrase.encode("utf-8")) > 450:
            return "That's too long for me to translate in one go. Try a shorter phrase."

        src, dst = _language_pair(src_name, dst_name)
        if src == dst:
            return f"That's already {dst_name.lower()}."

        try:
            translated, status = self._mymemory_request(phrase, src, dst)
        except _Unavailable:
            return "I couldn't reach the translation service just now. Try again in a moment."
        return self._translation_reply(dst_name, translated, status)

    @staticmethod
    def _mymemory_request(phrase, src, dst):
        params = {"q": phrase, "langpair": f"{src}|{dst}"}
        email = os.environ.get("CREATURE_TRANSLATE_EMAIL")
        if email:
            params["de"] = email
        try:
            response = requests.get("https://api.mymemory.translated.net/get", params=params,
                                    headers=HEADERS, timeout=HTTP_TIMEOUT)
            data = response.json()
            translated = html.unescape(str(data["responseData"]["translatedText"])).strip()
            status = int(data.get("responseStatus", 200))
        except (requests.RequestException, ValueError, KeyError, TypeError):
            raise _Unavailable()
        return translated, status

    @staticmethod
    def _translation_reply(dst_name, translated, status):
        if "MYMEMORY WARNING" in translated.upper() or status == 429:
            return ("I've used up today's free translations. "
                    "They reset daily (set CREATURE_TRANSLATE_EMAIL to raise the limit).")
        if status != 200 or not translated:
            return "I couldn't translate that one."
        return f"{dst_name.title()}: {translated}"