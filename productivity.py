"""
productivity.py - extra skills for the desktop creature backend.

  1. Reminders, timers, alarms and a pomodoro cycle
  2. To-do / shopping lists and quick notes
  3. Media keys, volume, lock, sleep, show desktop

Usage from backend.py:

    productivity = Productivity(DATA_DIR)
    reply = productivity.handle(user_text)      # str, or None if it isn't for us
    due   = productivity.pop_due()              # list[str] of reminders that have fired

Reminders are stored in data/productivity.json, so they survive restarts. Nothing
fires on its own: the backend calls pop_due() whenever the Observer polls /idle or
/due, and anything overdue is delivered on the next poll.
"""

import ctypes
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import media_control
from phrasing import fix_command_typos, normalize_command

try:
    from rapidfuzz import fuzz, process
except ImportError:  # the backend already needs rapidfuzz; stay importable without it
    fuzz = process = None


MAX_ACTIVE_REMINDERS = 50
MAX_DURATION_SECONDS = 7 * 86400
MISSED_GRACE_SECONDS = 180

# ============================================================
# TIME PARSING
# ============================================================

_WORD_NUMBERS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
}
_UNIT_SECONDS = {
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
    "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
    "day": 86400, "days": 86400,
}
_ONES = "one|two|three|four|five|six|seven|eight|nine"
_NUM = (
    rf"(?:(?:twenty|thirty|forty|fifty)[\s-]+(?:{_ONES})|\d+(?:\.\d+)?|an?|"
    r"sixty|fifty|forty|thirty|twenty|fifteen|twelve|eleven|ten|"
    rf"{_ONES})"
)
_UNIT = r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|s|m|h)\b"
_HALF = r"half\s+(?:an?\s+)?(?:hour|minute)"
_TOKEN = rf"(?:{_HALF}|{_NUM}\s*{_UNIT}(?:\s+and\s+a\s+half\b)?)"
_DURATION = rf"{_TOKEN}(?:(?:\s*,\s*|\s+and\s+|\s+){_TOKEN})*"

_RX_IN_DURATION = re.compile(rf"\b(?:in|after|for)\s+(?P<dur>{_DURATION})", re.I)
_RX_ANY_DURATION = re.compile(rf"(?<![\w.])(?P<dur>{_DURATION})", re.I)
_RX_NUM_UNIT = re.compile(rf"(?P<num>{_NUM})\s*(?P<unit>{_UNIT})(?P<half>\s+and\s+a\s+half\b)?", re.I)

_WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
             "friday": 4, "saturday": 5, "sunday": 6}
_RX_DAY = re.compile(
    r"\b(?:(?P<rel>tomorrow|tonight|today)|"
    r"(?:(?:on|this|next)\s+)?(?P<wd>monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b",
    re.I,
)
_RX_NOON = re.compile(r"\b(?:at\s+)?(?P<word>noon|midnight)\b", re.I)
_RX_CLOCK_AT = re.compile(
    r"\b(?:at|by|around|for)\s+(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>[ap]\.?m\.?)?(?![\w:])", re.I)
_RX_CLOCK_AMPM = re.compile(
    r"(?<![\w:.])(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>[ap]\.?m\.?)(?!\w)", re.I)
_RX_CLOCK_24H = re.compile(r"(?<![\w:.])(?P<h>[01]?\d|2[0-3]):(?P<m>[0-5]\d)(?![\w:])", re.I)


def _number(token):
    token = token.lower().strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", token):
        return float(token)
    parts = re.split(r"[\s-]+", token)
    return float(sum(_WORD_NUMBERS.get(part, 0) for part in parts))


def _parse_duration(text):
    """'1 hour 30 minutes', 'half an hour', 'an hour and a half' -> seconds (int) or None."""
    text = text.lower()
    total = 0.0
    if re.search(r"half\s+(?:an?\s+)?hour", text):
        total += 1800
    elif re.search(r"half\s+(?:an?\s+)?minute", text):
        total += 30
    text = re.sub(_HALF, " ", text)
    for match in _RX_NUM_UNIT.finditer(text):
        unit = match.group("unit")
        if unit in ("s", "m", "h") and not match.group("num")[0].isdigit():
            continue                                   # "a m" is not "1 minute"
        seconds = _UNIT_SECONDS[unit]
        total += _number(match.group("num")) * seconds
        if match.group("half"):
            total += seconds / 2
    return int(total) if total >= 1 else None


def _clock_hours(h, ap):
    """Possible 24h hours for a spoken clock time. None if invalid."""
    if ap:
        if not 1 <= h <= 12:
            return None
        return [h % 12 + (12 if ap[0].lower() == "p" else 0)]
    if h > 23:
        return None
    if h == 0 or h > 12:
        return [h]
    return [h % 12, h % 12 + 12]


def _resolve_clock(hours, minute, now, day):
    """Earliest future datetime matching one of `hours`:`minute`, honouring a day constraint."""
    if minute > 59:
        return None
    if day and day[0] == "tonight":
        evening = [x for x in hours if x >= 12]
        hours = evening or hours
        day_offsets = [0]
    elif day is None:
        day_offsets = [0, 1]
    elif day[0] == "offset":
        day_offsets = [day[1]]
    else:                                              # weekday
        ahead = (day[1] - now.weekday()) % 7
        day_offsets = [ahead, ahead + 7]

    best = None
    for offset in day_offsets:
        for hour in hours:
            candidate = (now + timedelta(days=offset)).replace(hour=hour, minute=minute, second=0, microsecond=0)
            if candidate > now and (best is None or candidate < best):
                best = candidate
    return best


def _find_when(text, now):
    """Find a time in free text. Returns (datetime, spans_to_remove, relative_seconds|None) or None."""
    match = _RX_IN_DURATION.search(text)
    if match:
        seconds = _parse_duration(match.group("dur"))
        if seconds:
            return now + timedelta(seconds=seconds), [match.span()], seconds

    spans = []
    day = None
    day_match = _RX_DAY.search(text)
    if day_match:
        if day_match.group("rel"):
            rel = day_match.group("rel").lower()
            day = ("tonight",) if rel == "tonight" else ("offset", 1 if rel == "tomorrow" else 0)
        else:
            day = ("weekday", _WEEKDAYS[day_match.group("wd").lower()])
        spans.append(day_match.span())

    hours = minute = None
    clock_span = None
    noon = _RX_NOON.search(text)
    if noon:
        hours, minute, clock_span = [12 if noon.group("word").lower() == "noon" else 0], 0, noon.span()
    else:
        for rx in (_RX_CLOCK_AT, _RX_CLOCK_AMPM, _RX_CLOCK_24H):
            found = rx.search(text)
            if not found:
                continue
            ap = found.groupdict().get("ap")
            hours = _clock_hours(int(found.group("h")), ap)
            minute = int(found.group("m") or 0)
            clock_span = found.span()
            break
        if clock_span and hours is None:
            return None

    if clock_span:
        spans.append(clock_span)
        when = _resolve_clock(hours, minute, now, day)
        return (when, spans, None) if when else None

    if day and day[0] in ("offset", "weekday") and day != ("offset", 0):
        when = _resolve_clock([9], 0, now, day)        # "remind me tomorrow to ..." -> 9 AM
        return (when, spans, None) if when else None
    return None


def _strip_spans(text, spans):
    for start, end in sorted(spans, reverse=True):
        text = text[:start] + " " + text[end:]
    return re.sub(r"\s+", " ", text).strip()


def _clean_reminder_body(text):
    body = re.sub(r"^(?:please\s+)?(?:remind\s+me|set\s+(?:a\s+)?reminder|reminder)\s*", "", text, flags=re.I)
    body = re.sub(r"^(?:(?:to|about|that|for|:|-)\s+)+", "", body.strip(), flags=re.I)
    body = re.sub(r"\s+(?:in|at|by|on|for|and|to|around)\s*$", "", body, flags=re.I)
    return body.strip(" ,.;:-")


_CANON_REMINDER_PREFIX = re.compile(
    r"^(?:please\s+)?(?:(?:set|create|make|add|put|schedule|give\s+me|get\s+me|(?:i\s+)?(?:need|want))\s+(?:me\s+|us\s+)?(?:up\s+)?"
    r"(?:an?\s+|another\s+|new\s+|the\s+)*reminder\b|remind\s+myself\b|remind\s+me\b|reminder\b)\s*", re.I)


def _canonical_reminder(text):
    """Rewrite the many ways of asking for a reminder into 'remind me ...' so one parser handles them all."""
    match = re.match(r"^(?:please\s+)?don'?t\s+(?:let\s+me\s+forget|forget)\s+(?:to\s+)?(?P<rest>.+)$", text, re.I)
    if match:
        return "remind me to " + match.group("rest")
    match = re.match(r"^(?:please\s+)?(?:tell|ping|notify|alert|nudge)\s+me\s+(?P<rest>.+)$", text, re.I)
    if match:
        return "remind me " + match.group("rest")
    match = _CANON_REMINDER_PREFIX.match(text)
    if match:
        return "remind me " + text[match.end():]
    return text


# ============================================================
# FORMATTING
# ============================================================

def _fmt_seconds(seconds):
    seconds = max(0, int(round(seconds)))
    parts = []
    for name, size in (("day", 86400), ("hour", 3600), ("minute", 60), ("second", 1)):
        count, seconds = divmod(seconds, size)
        if count:
            parts.append(f"{count} {name}{'s' if count != 1 else ''}")
    return " and ".join(parts[:2]) if parts else "0 seconds"


def _fmt_clock(moment):
    return moment.strftime("%I:%M %p").lstrip("0")


def _describe_due(moment, now):
    days = (moment.date() - now.date()).days
    clock = _fmt_clock(moment)
    if days <= 0:
        return f"at {clock}"
    if days == 1:
        return f"tomorrow at {clock}"
    if days < 7:
        return f"on {moment.strftime('%A')} at {clock}"
    return f"on {moment.strftime('%b %d')} at {clock}"


# ============================================================
# MEDIA / SYSTEM HELPERS (Windows)
# ============================================================

_VK_VOLUME_MUTE, _VK_VOLUME_DOWN, _VK_VOLUME_UP = 0xAD, 0xAE, 0xAF
_VK_MEDIA_NEXT, _VK_MEDIA_PREV, _VK_MEDIA_PLAY_PAUSE = 0xB0, 0xB1, 0xB3
_VK_LWIN, _VK_D = 0x5B, 0x44
_KEYEVENTF_KEYUP = 0x0002
_VOLUME_STEP_PERCENT = 2                                # one volume key press on Windows 10/11


def _tap(vk, times=1, delay=0.004):
    user32 = ctypes.windll.user32
    for _ in range(times):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)
        if times > 1:
            time.sleep(delay)


def _windows_only(action):
    def wrapper(*args, **kwargs):
        if not hasattr(ctypes, "windll"):
            return "That only works on Windows."
        return action(*args, **kwargs)
    return wrapper


@_windows_only
def _volume_change(direction, percent):
    percent = max(1, min(int(percent), 100))
    presses = max(1, round(percent / _VOLUME_STEP_PERCENT))
    _tap(_VK_VOLUME_UP if direction == "up" else _VK_VOLUME_DOWN, presses)
    return f"Volume {direction} by about {percent}%."


@_windows_only
def _volume_set(percent):
    percent = max(0, min(int(percent), 100))
    _tap(_VK_VOLUME_DOWN, 100 // _VOLUME_STEP_PERCENT)   # slam to zero, then climb
    if percent:
        _tap(_VK_VOLUME_UP, round(percent / _VOLUME_STEP_PERCENT))
    return f"Volume set to about {percent}%."


@_windows_only
def _toggle_mute():
    _tap(_VK_VOLUME_MUTE)
    return "Toggled mute. (Windows doesn't tell me whether it's muted now, so say it again to flip it back.)"


@_windows_only
def _media_key(vk, message):
    _tap(vk)
    return message


_KEY_FOR_ACTION = {"play": _VK_MEDIA_PLAY_PAUSE, "pause": _VK_MEDIA_PLAY_PAUSE, "toggle": _VK_MEDIA_PLAY_PAUSE,
                   "next": _VK_MEDIA_NEXT, "prev": _VK_MEDIA_PREV}
_KEY_FALLBACK_TEXT = {"play": "Toggled play/pause.", "pause": "Toggled play/pause.", "toggle": "Toggled play/pause.",
                      "next": "Skipping to the next track.", "prev": "Going back a track."}
_hinted_winsdk = False


@_windows_only
def _media_action(action, app=None):
    """Talks to the player through Windows media sessions (Spotify, Apple Music, browsers...),
    so 'pause' really pauses the thing that is playing. Falls back to the global media key."""
    global _hinted_winsdk
    handled, message = media_control.control(action, app)
    if handled:
        return message
    if app:
        return f"I can't control {app} directly. Try asking without naming the app."
    reply = _media_key(_KEY_FOR_ACTION[action], _KEY_FALLBACK_TEXT[action])
    if not media_control.available() and action in ("play", "pause") and not _hinted_winsdk:
        _hinted_winsdk = True
        reply += " (Run 'pip install winsdk' and I can pause and resume the right player exactly.)"
    return reply


@_windows_only
def _now_playing():
    reply = media_control.now_playing()
    if reply is None:
        return "I can't read what's playing. Run 'pip install winsdk' and restart me."
    return reply


@_windows_only
def _lock_screen():
    ctypes.windll.user32.LockWorkStation()
    return "Locking the screen."


@_windows_only
def _sleep_computer():
    def go():
        # If hibernation is enabled in Windows this will hibernate instead of sleeping.
        subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0", "1", "0"])
    threading.Timer(2.0, go).start()                      # let the reply reach the creature first
    return "Putting the computer to sleep. Sweet dreams!"


@_windows_only
def _show_desktop():
    user32 = ctypes.windll.user32
    user32.keybd_event(_VK_LWIN, 0, 0, 0)
    user32.keybd_event(_VK_D, 0, 0, 0)
    user32.keybd_event(_VK_D, 0, _KEYEVENTF_KEYUP, 0)
    user32.keybd_event(_VK_LWIN, 0, _KEYEVENTF_KEYUP, 0)
    return "Showing the desktop."


# ============================================================
# PATTERNS
# ============================================================

_TARGET = r"(?P<target>(?:[a-z][a-z'-]*\s+){0,2}?(?:list|to-?dos?|tasks?))"
_MY = r"(?:my\s+|the\s+|our\s+|this\s+|that\s+)?"

# ---- reminders / timers / alarms ----
_REMINDER_KIND = r"(?P<kind>reminders?|timers?|alarms?)"
_RX_CANCEL_REMINDER = re.compile(
    r"^(?:please\s+)?(?:cancel|delete|remove|clear|stop|dismiss|kill|end|abort|disable|silence|turn\s+off|switch\s+off|"
    r"shut\s+off|get\s+rid\s+of|forget(?:\s+about)?|never\s*mind)\s+(?:all\s+(?:of\s+)?)?"
    r"(?:(?:my|the|that|this|those|these|our|any|current|running|active|pending|upcoming|last|latest)\s+)*"
    r"(?:(?P<all>all)\s+)?(?:(?:\d+|an?)\s*[a-z]+\s+)?"
    rf"{_REMINDER_KIND}(?:\s+(?:#|number\s+|no\.?\s*)?(?P<num>\d+))?(?:\s+(?:off|please))?$", re.I)
_RX_CANCEL_REMINDER_OFF = re.compile(
    rf"^(?:please\s+)?(?:turn|switch|shut)\s+(?:the\s+|my\s+|that\s+)?{_REMINDER_KIND}\s+off$", re.I)
_RX_LIST_REMINDERS = re.compile(
    r"^(?:please\s+)?(?:(?:show|list|view|check|what|whats|what's|do\s+i\s+have|have\s+i\s+got|any|see|"
    r"display|open|pull\s+up|when|are\s+there|is\s+there|how\s+many|which|did\s+i\s+set)\b.*"
    r"\b(?:reminders?|timers?|alarms?)\b.*|(?:give|get|tell|read)\s+me\s+(?:my|the|all|any)\b.*\b(?:reminders?|timers?|alarms?)\b.*|(?:my\s+)?(?:reminders?|timers?|alarms?)"
    r"|how\s+(?:much\s+time|long)\b.*\b(?:left|remaining)\b.*|(?:time|timer)\s+(?:left|remaining))$", re.I)
_RX_REMIND_ME = re.compile(
    r"^(?:please\s+)?(?:remind\s+(?:me|myself)\b|(?:set|create|make|add|put|schedule|give\s+me|get\s+me|(?:i\s+)?(?:need|want))\s+"
    r"(?:me\s+|us\s+)?(?:up\s+)?(?:an?\s+|another\s+|new\s+|the\s+)*reminder\b|reminder\b|"
    r"don'?t\s+(?:let\s+me\s+forget|forget)\b|(?:tell|ping|notify|alert|nudge)\s+me\s+(?=to\b|in\b|at\b|after\b|by\b|tomorrow\b|tonight\b))", re.I)
_RX_TIMER_START = re.compile(
    r"^(?:please\s+)?(?:(?:i\s+)?(?:need|want)\s+|(?:can|could)\s+i\s+(?:get|have)\s+)?"
    r"(?:(?:set|start|make|create|begin|run|add|put|give|get|launch|schedule|do|new|time)\b|timer\b|"
    r"(?:an?|another|one|the|my)\s|\d|count\s*down|time\s+me\s+for)", re.I)
_RX_COUNTDOWN = re.compile(r"^(?:please\s+)?(?:time\s+me\s+for|count\s*down(?:\s+(?:from|for))?|start\s+counting\s+down(?:\s+from)?)\s+", re.I)
_RX_ALARM_START = re.compile(
    r"^(?:please\s+)?(?:(?:i\s+)?(?:need|want)\s+)?(?:(?:set|make|create|add|put|give|get|schedule|new)\b|alarm\b|"
    r"(?:an?|another|one|the|my)\s)", re.I)

# ---- lists ----
_RX_ADD_ITEM = re.compile(
    rf"^(?:please\s+)?(?:add|put|stick|throw|jot|write|save|append)\s+(?P<item>.+?)\s+(?:to|on|onto|into|in|at)\s+{_MY}{_TARGET}$", re.I)
_RX_TODO_COLON = re.compile(r"^(?:(?:add|create|make)\s+(?:an?\s+)?(?:new\s+)?)?(?:to-?do|task)\s*:\s*(?P<item>.+)$", re.I)
_RX_ADD_TASK = re.compile(
    r"^(?:please\s+)?(?:add|create|make|new)\s+(?:an?\s+)?(?:new\s+)?(?:to-?do|task)\s*(?:called|named|that\s+says|saying|-)?\s*(?P<item>.+)$", re.I)
_RX_SHOW_LIST = re.compile(
    rf"^(?:please\s+)?(?:(?:(?:show|list|read|view|display|check|open|see|get|pull\s+up|bring\s+up|give|tell)\s+(?:me\s+)?(?:out\s+)?"
    rf"(?:what(?:'s|s|\s+is|\s+are)\s+(?:(?:left|remaining|still)\s+)?(?:on|in)\s+)?"
    rf"|what(?:'s|s|\s+is|\s+are)\s+(?:(?:left|remaining|still)\s+)?(?:(?:on|in)\s+)?"
    rf"|what\s+(?:do\s+i\s+have|have\s+i\s+got|is\s+left)\s+(?:on|in)\s+"
    rf"|do\s+i\s+have\s+(?:anything|stuff|something)\s+(?:on|in)\s+){_MY}{_TARGET}(?:\s+(?:today|now|left|so\s+far))?"
    rf"|what\s+(?:tasks|to-?dos|items|things)\s+do\s+i\s+have(?:\s+(?:today|left|to\s+do))?"
    rf"|what\s+do\s+i\s+(?:have|need)\s+to\s+do(?:\s+today)?)$", re.I)
_RX_DONE_ITEM = re.compile(
    rf"^(?:please\s+)?(?:mark|check\s+off|tick\s+off|cross\s+off|cross\s+out|strike\s+off|finish|complete|done\s+with|"
    rf"(?:i(?:'ve|\s+have)?\s+)?(?:finished|completed))\s+(?P<item>.+?)"
    rf"(?:\s+(?:as\s+)?(?:done|complete|completed|finished))?(?:\s+(?:on|from|in|off)\s+{_MY}{_TARGET})?$", re.I)
_RX_DONE_ITEM_OFF = re.compile(
    rf"^(?:please\s+)?(?:check|tick|cross|mark|strike)\s+(?P<item>.+?)\s+off(?:\s+(?:of\s+|from\s+|on\s+|in\s+)?{_MY}{_TARGET})?$", re.I)
_RX_TASK_DONE = re.compile(r"^(?:please\s+)?(?:task|item)\s+#?(?P<item>\d+)\s+(?:is\s+)?(?:done|complete|completed|finished)$", re.I)
_RX_REMOVE_ITEM = re.compile(
    rf"^(?:please\s+)?(?:remove|delete|take|get\s+rid\s+of|erase|scratch|drop)\s+(?P<item>.+?)\s+(?:from|off|off\s+of|on|in|out\s+of)\s+{_MY}{_TARGET}$", re.I)
_RX_DELETE_TASK_NUM = re.compile(
    rf"^(?:please\s+)?(?:delete|remove|erase|cancel)\s+(?:task|item|to-?do)\s+(?:#|number\s+)?(?P<item>\d+)(?:\s+(?:from|on|in)\s+{_MY}{_TARGET})?$", re.I)
_RX_CLEAR_LIST = re.compile(
    rf"^(?:please\s+)?(?:clear|empty|wipe|delete|erase|reset|scrap)\s+(?:out\s+)?(?:all\s+(?:of\s+)?)?{_MY}(?:(?P<done>completed|finished|done)\s+)?{_TARGET}$", re.I)

# ---- notes ----
_NOTE_VERB = r"(?:take|add|write|make|create|save|new|start|leave|type|record|put|jot)"
_RX_NOTE_ADD = re.compile(
    rf"^(?:please\s+)?(?:{_NOTE_VERB}\s+(?:me\s+)?(?:an?\s+|another\s+|new\s+|quick\s+)*note\b(?!\s+that\b(?!\s+says\b))(?:\s+to\s+self)?\s*[:\-]?\s*(?P<a>.+)|"
    r"(?:new\s+)?note\s*:\s*(?P<b>.+)|note\s+to\s+self\s*:?\s*(?P<c>.+)|(?:jot|write|put|note)\s+(?:this\s+|that\s+)?down\s*:?\s*(?!that\b)(?P<d>.+))$", re.I)
_RX_NOTES_SHOW = re.compile(
    r"^(?:please\s+)?(?:(?:show|list|read|view|display|open|see|check|get|pull\s+up|bring\s+up|give)\s+(?:me\s+)?(?:all\s+)?(?:of\s+)?"
    r"(?:my\s+|the\s+)?(?:saved\s+|all\s+)?notes|what\s+notes\s+(?:do\s+i\s+have|have\s+i\s+(?:got|saved|made))|"
    r"what(?:'s|s|\s+is|\s+are)\s+(?:in\s+)?my\s+notes|(?:my\s+)?notes)$", re.I)
_RX_NOTE_DELETE = re.compile(r"^(?:please\s+)?(?:delete|remove|erase|scratch|drop|get\s+rid\s+of)\s+note\s+(?:#\s*|number\s+|no\.?\s*)?(?P<num>\d+)$", re.I)
_RX_NOTES_SEARCH = re.compile(
    r"^(?:please\s+)?(?:(?:search|find|look\s+(?:for|up|through)|check)\s+(?:through\s+)?(?:my\s+)?notes?\s+(?:for|about|on|containing|with|mentioning)|"
    r"do\s+i\s+have\s+(?:an?\s+)?notes?\s+(?:about|on|for)|what\s+did\s+i\s+(?:note|write)\s+(?:down\s+)?(?:about|on))\s+(?P<q>.+)$", re.I)
_RX_NOTES_CLEAR = re.compile(r"^(?:please\s+)?(?:clear|delete|wipe|erase|remove|empty|reset)\s+(?:out\s+)?(?:all\s+)?(?:of\s+)?(?:my\s+|the\s+)?notes$", re.I)

# ---- volume / media / system ----
_DET = r"(?:(?:the|my|our|this|that|current|some|your|any)\s+)?"
_VOLDET = r"(?:(?:the|my|our|this|your)\s+)?(?:(?:system|computer|pc|master|main)\s+)?"
_VOL_SET = rf"{_VOLDET}(?:volume|sound|audio)"
_VOL_STEP = rf"{_VOLDET}(?:volume|sound|audio|music|speakers?)"
_LEVEL = r"(?P<n>\d{1,3}|max(?:imum)?|full|half|zero|min(?:imum)?)\s*(?:%|percent|per\s*cent)?"
_RX_VOLUME_SET = re.compile(
    rf"^(?:please\s+)?(?:(?:set|change|put|make|turn|adjust|bring|take|move|drop|raise|lower|crank|push)\s+)?"
    rf"{_VOL_SET}\s+(?:to|at|=|up\s+to|down\s+to|on|of)?\s*{_LEVEL}$", re.I)
_STEP_VERB = r"(?:turn|bump|crank|pump|put|bring|take|move|push|nudge|adjust)"
_RX_VOLUME_STEP = re.compile(
    rf"^(?:please\s+)?(?:"
    rf"(?:{_STEP_VERB}\s+)?{_VOL_STEP}\s+(?P<dir>up|down)"
    rf"|(?:{_STEP_VERB}\s+)?(?P<dir2>up|down)\s+{_VOL_STEP}"
    rf"|(?P<verb3>raise|increase|boost|lift|lower|decrease|reduce|drop|cut)\s+{_VOL_STEP}"
    rf"|{_STEP_VERB}\s+it\s+(?P<dir4>up|down)"
    rf")(?:\s+(?:by\s+)?(?P<n>\d{{1,3}})\s*(?:%|percent)?)?"
    rf"(?:\s+(?P<soft>a\s+(?:bit|little|touch|tad|notch|smidge)|slightly|some|a\s+lot|a\s+ton|a\s+few\s+notches))?$", re.I)
_RX_LOUDER = re.compile(
    r"^(?:please\s+)?(?:(?:make|get)\s+(?:it|that|this|the\s+(?:music|sound|volume|audio|song)|everything)\s+)?"
    r"(?:(?:a\s+(?:bit|little|touch|tad|lot)|slightly|much|way)\s+)?(?P<dir>louder|quieter|softer)"
    r"(?:\s+(?:a\s+(?:bit|little|touch|tad|lot)|slightly|please|now))?$", re.I)
_RX_TOO_LOUD = re.compile(
    r"^(?:it|that|this)(?:'s|s|\s+is|\s+sounds)\s+(?:a\s+bit\s+|a\s+little\s+|way\s+|much\s+|so\s+|really\s+|kinda\s+|pretty\s+|just\s+)?"
    r"too\s+(?P<what>loud|noisy|quiet|soft|low)$", re.I)
_RX_MUTE = re.compile(
    r"^(?:please\s+)?(?:(?:mute|unmute|silence)(?:\s+(?:the\s+|my\s+|this\s+|our\s+)?(?:sound|volume|audio|computer|pc|laptop|speakers?|music|everything|it|system|all\s+sound))?"
    r"|(?:turn|switch|shut)\s+(?:off|on)\s+(?:the\s+|my\s+)?(?:sound|audio|volume))$", re.I)
_MEDIA_APPS = (r"spotify|apple\s+music|itunes|youtube\s+music|yt\s+music|soundcloud|tidal|deezer|amazon\s+music|"
               r"pandora|vlc|foobar(?:2000)?|musicbee|winamp|plexamp|groove(?:\s+music)?|media\s+player")
_MEDIA_WHAT = r"(?:music|songs?|tracks?|tunes?|videos?|media|playback|audio|podcasts?|it|this|that|everything)"
_MEDIA_TAIL = r"(?:\s+(?:music|playback|songs?|audio))?"
_RX_MEDIA_VERB = re.compile(
    r"^(?:please\s+)?(?P<verb>unpause|resume|continue|pause|halt|play|stop|start|"
    r"(?:keep|start|begin)\s+playing|(?:stop|pause|halt|resume|continue)\s+playing)"
    rf"(?:\s+{_DET}(?P<what>{_MEDIA_WHAT}))?"
    rf"(?:\s+(?:(?:on|in|with|from|using|via|through)\s+)?{_DET}(?P<app>{_MEDIA_APPS})(?:\s+app)?{_MEDIA_TAIL})?$", re.I)
_RX_MEDIA_ONOFF = re.compile(
    rf"^(?:please\s+)?(?:turn|switch|shut|put)\s+(?P<onoff>on|off)\s+{_DET}"
    rf"(?:(?P<what>music|songs?|tracks?|tunes?|videos?|media|playback|podcasts?)|(?P<app>{_MEDIA_APPS}))(?:\s+app)?$", re.I)
_RX_NOW_PLAYING = re.compile(
    r"^(?:please\s+)?(?:"
    r"what(?:'s|s|\s+is)\s+(?:currently\s+|now\s+)?playing(?:\s+(?:right\s+now|at\s+the\s+moment|currently|on\s+(?:spotify|my\s+(?:pc|computer))))?"
    r"|what\s+(?:song|track|music|tune)\s+(?:is\s+(?:this|that|playing|on)|am\s+i\s+(?:listening\s+to|hearing)|is\s+currently\s+playing)(?:\s+right\s+now)?"
    r"|what\s+am\s+i\s+(?:listening\s+to|hearing)(?:\s+(?:to\s+)?right\s+now)?"
    r"|what(?:'s|s|\s+is)\s+(?:this|that|the\s+current|the\s+playing)\s+(?:song|track|tune)(?:\s+(?:that(?:'s|\s+is)\s+)?(?:playing|called))?"
    r"|(?:which|what)\s+(?:song|track)\s+(?:is\s+)?(?:this|playing|that)"
    r"|name\s+(?:this|the\s+current|that)\s+(?:song|track|tune)|now\s+playing|(?:current|playing)\s+(?:song|track))$", re.I)
_TRK = r"(?:songs?|tracks?|tunes?)"
_RX_NEXT = re.compile(
    rf"^(?:please\s+)?(?:skip(?:\s+(?:this|the|that|current|my))?(?:\s+(?:current|playing))?\s+{_TRK}"
    rf"|skip\s+(?:to\s+)?(?:the\s+)?next(?:\s+{_TRK})?"
    rf"|(?:(?:play|go\s+to|switch\s+to|jump\s+to|move\s+(?:on\s+)?to|change\s+to|go\s+on\s+to|put\s+on)\s+)?(?:the\s+)?next\s+{_TRK}"
    rf"|play\s+(?:the\s+)?next|(?:change|switch|swap)\s+(?:the\s+|this\s+|my\s+)?{_TRK})$", re.I)
_RX_PREVIOUS = re.compile(
    rf"^(?:please\s+)?(?:(?:(?:play|go\s+(?:back\s+)?to|switch\s+to|jump\s+back\s+to|put\s+on)\s+)?(?:the\s+)?(?:previous|prev|last|earlier|preceding)\s+{_TRK}"
    rf"|(?:go|jump|skip)\s+back\s+(?:(?:a|one|1)\s+)?{_TRK}|back\s+(?:a|one)\s+{_TRK}|play\s+(?:the\s+)?(?:previous|last)"
    rf"|(?:restart|replay|start\s+over)\s+{_DET}(?:current\s+)?{_TRK})$", re.I)
_RX_LOCK = re.compile(
    r"^(?:please\s+)?lock(?:\s+(?:down\s+)?(?:the\s+|my\s+|this\s+|our\s+)?(?:screen|computer|pc|laptop|workstation|desktop|machine|device|session|it|windows))?$", re.I)
_RX_SLEEP = re.compile(
    r"^(?:please\s+)?(?:(?:put|send|set|make|get)\s+(?:the\s+|my\s+|this\s+)?(?:computer|pc|laptop|machine|system)\s+(?:to\s+|into\s+)?(?:sleep|standby)(?:\s+mode)?"
    r"|(?:make|let)\s+(?:the\s+|my\s+|this\s+)?(?:computer|pc|laptop)\s+(?:go\s+to\s+)?sleep"
    r"|sleep\s+(?:the\s+|my\s+)?(?:computer|pc|laptop)|(?:go\s+to\s+)?sleep\s+mode|go\s+into\s+sleep\s+mode)$", re.I)
_RX_SHOW_DESKTOP = re.compile(
    r"^(?:please\s+)?(?:show|display|take\s+me\s+to|go\s+to|switch\s+to|bring\s+up|get\s+to|jump\s+to)(?:\s+me)?\s+(?:the\s+|my\s+)?desktop$", re.I)

_LEVEL_WORDS = {"max": 100, "maximum": 100, "full": 100, "half": 50, "zero": 0, "min": 0, "minimum": 0}


def _list_name(target):
    name = (target or "").lower()
    name = re.sub(r"\b(?:list|my|the|our)\b", " ", name)
    name = re.sub(r"\s+", " ", name).strip(" '-")
    if name in ("", "to do", "to-do", "todo", "todos", "to-dos", "to dos", "task", "tasks"):
        return "todo"
    return name[:30]


def _list_label(name):
    return "to-do list" if name == "todo" else f"{name} list"


# ============================================================
# MAIN CLASS
# ============================================================

class Productivity:
    def __init__(self, data_dir):
        self.path = Path(data_dir) / "productivity.json"
        self.lock = threading.RLock()
        self._pending = None            # {"action": ..., "name": ..., "expires": ...}
        self.data = {"next_id": 1, "reminders": [], "lists": {}, "notes": [], "pomodoro": None}
        self._load()

    # ---------- persistence ----------

    def _load(self):
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                for key, default in self.data.items():
                    value = loaded.get(key, default)
                    if isinstance(value, type(default)) or value is None:
                        self.data[key] = value
        except (OSError, ValueError):
            pass

    def _save(self):
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as error:
            print("Productivity save error:", error)

    # ---------- public API ----------

    def handle(self, message):
        text = str(message or "").replace("\u2019", "'")
        text = re.sub(r"\s+", " ", text).strip()
        text = re.sub(r"[,\s]*\bplease$", "", text, flags=re.I).rstrip(" .!?")
        if not text or len(text) > 400:
            return None
        text = normalize_command(text)      # "could you unpause my music for me?" -> "unpause my music"
        reply = self._dispatch(text)
        if reply is None:                   # second chance for typos: "set a timre for 5 minutes"
            fixed = fix_command_typos(text)
            if fixed != text:
                reply = self._dispatch(fixed)
        return reply

    def _dispatch(self, text):
        for handler in (self._h_confirm, self._h_pomodoro, self._h_reminders,
                        self._h_lists, self._h_notes, self._h_system):
            reply = handler(text)
            if reply is not None:
                return reply
        return None

    def pop_due(self):
        """Remove and return announcements for every reminder that has come due."""
        now = time.time()
        messages = []
        with self.lock:
            due = sorted((r for r in self.data["reminders"] if r["due"] <= now), key=lambda r: r["due"])
            if not due:
                return []
            for reminder in due:
                self.data["reminders"].remove(reminder)
                messages.append(self._announce(reminder, now))
            self._save()
        return messages

    # ---------- reminders / timers / alarms ----------

    def _new_id(self):
        value = self.data["next_id"]
        self.data["next_id"] = value + 1
        return value

    def _add_reminder(self, kind, text, due, **extra):
        reminder = {"id": self._new_id(), "kind": kind, "text": text, "due": due}
        reminder.update(extra)
        self.data["reminders"].append(reminder)
        return reminder

    def _announce(self, reminder, now):
        kind = reminder["kind"]
        if kind == "pomodoro":
            message = self._advance_pomodoro(reminder)
        elif kind == "reminder":
            message = f"Reminder: {reminder['text']}" if reminder["text"] else "Reminder! Time's up."
        else:
            message = reminder["text"]
        if now - reminder["due"] > MISSED_GRACE_SECONDS:
            message += f" (that was due at {_fmt_clock(datetime.fromtimestamp(reminder['due']))})"
        return message

    def _h_reminders(self, text):
        low = text.lower()

        cancel = _RX_CANCEL_REMINDER.match(text) or _RX_CANCEL_REMINDER_OFF.match(text)
        if cancel:
            return self._cancel_reminders(cancel.group("kind"), cancel.groupdict().get("all"), cancel.groupdict().get("num"))
        if _RX_LIST_REMINDERS.match(text) and not re.match(r"^(?:what(?:'s|s|\s+is)|define)\s+an?\s+(?:timer|alarm|reminder)s?$", low):
            only = None
            if re.search(r"\btimers?\b|how\s+(?:much\s+time|long)", low) and not re.search(r"reminder|alarm", low):
                only = {"timer", "pomodoro"}
            elif re.search(r"\balarms?\b", low) and not re.search(r"reminder|timer", low):
                only = {"alarm"}
            return self._list_reminders(only)

        if _RX_REMIND_ME.match(low):
            return self._create_reminder(_canonical_reminder(text))
        if _RX_COUNTDOWN.match(low) and _RX_ANY_DURATION.search(low):
            return self._create_timer(text)
        if re.search(r"\btimer\b", low) and _RX_TIMER_START.match(low):
            return self._create_timer(text)
        if (re.search(r"\balarm\b", low) and _RX_ALARM_START.match(low)) \
                or re.match(r"^(?:please\s+)?wake\s+me\b", low):
            return self._create_alarm(text)
        return None

    def _too_many(self):
        return len(self.data["reminders"]) >= MAX_ACTIVE_REMINDERS

    @staticmethod
    def _ampm_hint(text, relative):
        """If the user said 'at 6' with no am/pm, say which one I picked so they can correct me."""
        if relative or _RX_NOON.search(text) or _RX_CLOCK_AMPM.search(text):
            return ""
        match = _RX_CLOCK_AT.search(text)
        if match and 1 <= int(match.group("h")) <= 12:
            return " (Say am or pm if I guessed wrong.)"
        return ""

    def _create_reminder(self, text):
        if re.search(r"\bevery\b", text, re.I):
            return "I can't do repeating reminders yet. Try a one-off like 'remind me to stretch in 1 hour'."
        now = datetime.now()
        found = _find_when(text, now)
        if not found:
            return ("When should I remind you? Try 'remind me to stretch in 30 minutes', "
                    "'remind me at 5pm to call Sam' or 'remind me tomorrow to pay rent'.")
        due_dt, spans, relative = found
        if relative and relative > MAX_DURATION_SECONDS:
            return "I can only set reminders up to a week ahead for now."
        body = _clean_reminder_body(_strip_spans(text, spans))
        with self.lock:
            if self._too_many():
                return "I'm already tracking too many reminders. Cancel a few first."
            self._add_reminder("reminder", body, due_dt.timestamp())
            self._save()
        when = f"in {_fmt_seconds(relative)}" if relative else _describe_due(due_dt, now)
        hint = self._ampm_hint(text, relative)
        if body:
            return f"Okay, I'll remind you to {body} {when}.{hint}"
        return f"Okay, I'll remind you {when}.{hint}"

    def _create_timer(self, text):
        match = _RX_ANY_DURATION.search(text)
        seconds = _parse_duration(match.group("dur")) if match else None
        if not seconds:
            return "How long should the timer run? Try 'set a timer for 10 minutes'."
        if seconds > MAX_DURATION_SECONDS:
            return "I can only run timers up to a week long."
        with self.lock:
            if self._too_many():
                return "I'm already tracking too many reminders. Cancel a few first."
            self._add_reminder("timer", f"Your {_fmt_seconds(seconds)} timer is up!", time.time() + seconds)
            self._save()
        return f"Timer set for {_fmt_seconds(seconds)}."

    def _create_alarm(self, text):
        now = datetime.now()
        found = _find_when(text, now)
        if not found:
            return "What time should the alarm go off? Try 'set an alarm for 7am'."
        due_dt, _spans, relative = found
        with self.lock:
            if self._too_many():
                return "I'm already tracking too many reminders. Cancel a few first."
            self._add_reminder("alarm", f"Alarm! It's {_fmt_clock(due_dt)}.", due_dt.timestamp())
            self._save()
        when = f"in {_fmt_seconds(relative)}" if relative else _describe_due(due_dt, now)
        return f"Alarm set {when}.{self._ampm_hint(text, relative)}"

    def _list_reminders(self, only=None):
        now = time.time()
        with self.lock:
            active = sorted((r for r in self.data["reminders"] if only is None or r["kind"] in only),
                            key=lambda r: r["due"])
        if not active:
            return "You have no active reminders, timers or alarms." if only is None else "Nothing running right now."
        lines = ["Here's what I'm tracking:"]
        for r in active:
            kind = r["kind"]
            label = {"reminder": r["text"] or "Reminder", "timer": "Timer", "alarm": "Alarm",
                     "pomodoro": f"Pomodoro {r.get('phase', 'work')} session ends"}[kind]
            left = r["due"] - now
            moment = _fmt_clock(datetime.fromtimestamp(r["due"]))
            timing = "due now" if left <= 0 else f"in {_fmt_seconds(left)} (at {moment})"
            lines.append(f"#{r['id']} {label} - {timing}")
        return "\n".join(lines)

    def _cancel_reminders(self, kind_word, all_word, number):
        kind = kind_word.lower().rstrip("s")
        with self.lock:
            matching = [r for r in self.data["reminders"] if r["kind"] == kind]
            if number:
                target = next((r for r in matching if r["id"] == int(number)), None)
                if not target:
                    return f"I don't have a {kind} numbered {number}."
                self.data["reminders"].remove(target)
                self._save()
                return f"Cancelled {kind} #{number}."
            if not matching:
                return f"You don't have any active {kind}s."
            if all_word or len(matching) == 1 or kind_word.lower().endswith("s"):
                for r in matching:
                    self.data["reminders"].remove(r)
                self._save()
                return f"Cancelled {len(matching)} {kind}{'s' if len(matching) != 1 else ''}."
            ids = ", ".join(f"#{r['id']}" for r in matching)
            return f"You have several {kind}s ({ids}). Say 'cancel {kind} 3' or 'cancel all {kind}s'."

    # ---------- pomodoro ----------

    def _h_pomodoro(self, text):
        low = text.lower()
        if re.match(r"^(?:please\s+)?(?:stop|cancel|end|quit|abort|finish|turn\s+off|kill|exit)\s+(?:the\s+|my\s+|this\s+|current\s+)?"
                    r"(?:pomodoro|focus)(?:\s+(?:session|timer|mode|cycle|sprint))?$", low):
            return self._stop_pomodoro()
        if re.search(r"\bpomodoro\s+(?:status|progress|left|remaining)\b|\bhow\s+many\s+pomodoros?\b"
                     r"|\bhow(?:'s|\s+is)\s+(?:my|the)\s+(?:pomodoro|focus)\b|\b(?:status|progress)\s+of\s+(?:my|the)\s+pomodoro\b"
                     r"|\b(?:time|how\s+long)\s+(?:is\s+)?(?:left|remaining)\s+(?:on|in)\s+(?:my|the)\s+(?:pomodoro|focus)", low):
            return self._pomodoro_status()

        focus = re.match(r"^(?:please\s+)?(?:(?:start|begin|do|run|set\s+up)\s+)?(?:an?\s+|my\s+|the\s+)?focus(?:ed)?\s+(?:session\s+|timer\s+|mode\s+)?for\s+(?P<dur>.+)$", low)
        if focus:
            seconds = _parse_duration(focus.group("dur"))
            if seconds:
                return self._start_pomodoro(max(1, round(seconds / 60)), 5)
            return None

        start = re.match(
            r"^(?:please\s+)?(?:start|begin|set\s+up|run|do|go\s+for|try|kick\s+off|fire\s+up|launch|get\s+going\s+on|let'?s\s+do)?\s*"
            r"(?:an?\s+|my\s+|the\s+|another\s+)?(?P<pre>\d+)?\s*(?:-?\s*min(?:ute)?s?\s+)?"
            r"(?:pomodoro|focus\s+(?:session|timer|mode|sprint))\b(?P<tail>.*)$", low)
        if start:
            tail = (start.group("pre") + " " if start.group("pre") else "") + start.group("tail")
            pair = re.search(r"(\d+)\s*(?:/|-|and|,)\s*(\d+)", tail)
            single = re.search(r"(\d+)", tail)
            if pair:
                return self._start_pomodoro(int(pair.group(1)), int(pair.group(2)))
            if single:
                return self._start_pomodoro(int(single.group(1)), 5)
            return self._start_pomodoro(25, 5)
        return None

    def _start_pomodoro(self, work, short_break):
        if not 1 <= work <= 180 or not 1 <= short_break <= 60:
            return "Focus sessions can be 1 to 180 minutes, with breaks of 1 to 60 minutes."
        with self.lock:
            self.data["reminders"] = [r for r in self.data["reminders"] if r["kind"] != "pomodoro"]
            self.data["pomodoro"] = {"work": work, "short": short_break, "long": max(15, short_break * 3), "done": 0}
            self._add_reminder("pomodoro", "", time.time() + work * 60, phase="work")
            self._save()
        return (f"Pomodoro started: {work} minutes of focus, then a {short_break}-minute break. "
                "I'll tell you when to switch. Say 'stop pomodoro' to end it.")

    def _advance_pomodoro(self, reminder):
        """Called (under self.lock) when a pomodoro phase ends. Schedules the next one."""
        state = self.data.get("pomodoro")
        if not state:
            return "Pomodoro finished."
        now = time.time()
        if reminder.get("phase") == "work":
            state["done"] += 1
            long_break = state["done"] % 4 == 0
            length = state["long"] if long_break else state["short"]
            self._add_reminder("pomodoro", "", now + length * 60, phase="break")
            return (f"Focus session {state['done']} complete! Take a {length}-minute "
                    f"{'long ' if long_break else ''}break.")
        self._add_reminder("pomodoro", "", now + state["work"] * 60, phase="work")
        return f"Break's over! Starting focus session {state['done'] + 1} ({state['work']} minutes)."

    def _stop_pomodoro(self):
        with self.lock:
            active = self.data.get("pomodoro")
            self.data["reminders"] = [r for r in self.data["reminders"] if r["kind"] != "pomodoro"]
            self.data["pomodoro"] = None
            self._save()
        if not active:
            return "There's no pomodoro running."
        done = active["done"]
        return f"Pomodoro stopped. You finished {done} focus session{'s' if done != 1 else ''}."

    def _pomodoro_status(self):
        with self.lock:
            state = self.data.get("pomodoro")
            current = next((r for r in self.data["reminders"] if r["kind"] == "pomodoro"), None)
        if not state or not current:
            return "There's no pomodoro running. Say 'start a pomodoro' to begin."
        left = _fmt_seconds(current["due"] - time.time())
        phase = "focus session" if current.get("phase") == "work" else "break"
        return f"{state['done']} focus session(s) done. Current {phase} ends in {left}."

    # ---------- to-do and other lists ----------

    def _h_confirm(self, text):
        match = re.fullmatch(r"confirm\s+clear\s+(list|notes)", text, re.I)
        if not match:
            return None
        pending = self._pending
        if not pending or time.time() > pending["expires"] or pending["action"] != match.group(1).lower():
            return "There's nothing waiting for confirmation."
        self._pending = None
        with self.lock:
            if pending["action"] == "notes":
                count = len(self.data["notes"])
                self.data["notes"] = []
                self._save()
                return f"Cleared {count} note{'s' if count != 1 else ''}."
            removed = self.data["lists"].pop(pending["name"], [])
            self._save()
        return f"Cleared your {_list_label(pending['name'])} ({len(removed)} item{'s' if len(removed) != 1 else ''})."

    def _confirm_prompt(self, action, name, count, label):
        self._pending = {"action": action, "name": name, "expires": time.time() + 120}
        return (f"That will delete {count} item{'s' if count != 1 else ''} from your {label}. "
                f"Say 'confirm clear {action}' within 2 minutes to go ahead.")

    def _resolve_index(self, items, query):
        query = query.strip().strip("\"'")
        number = re.fullmatch(r"(?:#|number\s+|no\.?\s*|item\s+|task\s+)?(\d+)", query, re.I)
        if number:
            index = int(number.group(1)) - 1
            return index if 0 <= index < len(items) else None
        lowered = query.casefold()
        for index, item in enumerate(items):
            if lowered == item["text"].casefold():
                return index
        for index, item in enumerate(items):
            if lowered in item["text"].casefold():
                return index
        if process and items:
            match = process.extractOne(lowered, [i["text"].casefold() for i in items],
                                       scorer=fuzz.partial_ratio, score_cutoff=80)
            if match:
                return match[2]
        return None

    def _show_list(self, name):
        with self.lock:
            items = list(self.data["lists"].get(name, []))
        label = _list_label(name)
        if not items:
            return f"Your {label} is empty. Try 'add milk to my {label}'."
        lines = [f"Your {label}:"]
        for number, item in enumerate(items, 1):
            lines.append(f"{number}. {'[x] ' if item['done'] else ''}{item['text']}")
        return "\n".join(lines)

    def _h_lists(self, text):
        match = _RX_ADD_ITEM.match(text)
        colon = None if match else (_RX_TODO_COLON.match(text) or _RX_ADD_TASK.match(text))
        if match or colon:
            name = _list_name(match.group("target")) if match else "todo"
            raw = (match or colon).group("item").strip(" ,.;")
            parts = re.split(r"\s*,\s*" if name == "todo" else r"\s*,\s*|\s+and\s+", raw)
            items = [clean.strip(" ,.;") for clean in parts if clean.strip(" ,.;")]
            if not items:
                return "What would you like me to add?"
            with self.lock:
                target = self.data["lists"].setdefault(name, [])
                added = []
                for item in items[:20]:
                    if item.casefold() not in (existing["text"].casefold() for existing in target):
                        target.append({"text": item, "done": False})
                        added.append(item)
                self._save()
            label = _list_label(name)
            if not added:
                return f"That's already on your {label}."
            return f"Added {', '.join(added)} to your {label}."

        match = _RX_SHOW_LIST.match(text)
        if match:
            return self._show_list(_list_name(match.group("target")))

        match = _RX_TASK_DONE.match(text) or _RX_DONE_ITEM.match(text) or _RX_DONE_ITEM_OFF.match(text)
        if match:
            explicit = "target" in match.groupdict() and match.group("target")
            name = _list_name(match.group("target")) if explicit else "todo"
            with self.lock:
                items = self.data["lists"].get(name, [])
                index = self._resolve_index(items, match.group("item"))
                if index is None:
                    # "mark my words" and friends: only complain if they named a list
                    return f"I couldn't find that on your {_list_label(name)}." if explicit else None
                items[index]["done"] = True
                self._save()
                return f"Checked off: {items[index]['text']}."

        match = _RX_DELETE_TASK_NUM.match(text) or _RX_REMOVE_ITEM.match(text)
        if match:
            name = _list_name(match.group("target")) if match.group("target") else "todo"
            with self.lock:
                items = self.data["lists"].get(name, [])
                index = self._resolve_index(items, match.group("item"))
                if index is None:
                    return f"I couldn't find that on your {_list_label(name)}."
                removed = items.pop(index)
                self._save()
                return f"Removed {removed['text']} from your {_list_label(name)}."

        match = _RX_CLEAR_LIST.match(text)
        if match:
            name = _list_name(match.group("target"))
            with self.lock:
                items = self.data["lists"].get(name, [])
                if match.group("done"):
                    before = len(items)
                    items[:] = [i for i in items if not i["done"]]
                    self._save()
                    removed = before - len(items)
                    return f"Cleared {removed} completed item{'s' if removed != 1 else ''}."
                if not items:
                    return f"Your {_list_label(name)} is already empty."
                return self._confirm_prompt("list", name, len(items), _list_label(name))
        return None

    # ---------- notes ----------

    def _h_notes(self, text):
        match = _RX_NOTE_ADD.match(text)
        if match:
            body = next((g for g in match.groups() if g), "").strip(" ,.;")
            body = re.sub(r"^(?:saying|that\s+says|which\s+says|reading|to\s+self|about|to)\s*[:,-]?\s+", "", body, flags=re.I).strip(" ,.;")
            if not body:
                return "What should the note say?"
            with self.lock:
                self.data["notes"].append({"text": body, "created": datetime.now().isoformat(timespec="minutes")})
                self._save()
                return f"Noted. (That's note {len(self.data['notes'])}.)"

        if _RX_NOTES_SHOW.match(text):
            with self.lock:
                notes = list(self.data["notes"])
            if not notes:
                return "You don't have any notes yet. Say 'note: ...' to save one."
            start = max(0, len(notes) - 20)
            lines = [f"Your notes{' (latest 20)' if start else ''}:"]
            for number, note in enumerate(notes[start:], start + 1):
                stamp = datetime.fromisoformat(note["created"]).strftime("%b %d, %H:%M")
                lines.append(f"{number}. [{stamp}] {note['text']}")
            return "\n".join(lines)

        match = _RX_NOTE_DELETE.match(text)
        if match:
            index = int(match.group("num")) - 1
            with self.lock:
                if not 0 <= index < len(self.data["notes"]):
                    return f"I don't have a note {match.group('num')}."
                removed = self.data["notes"].pop(index)
                self._save()
                return f"Deleted note: {removed['text']}"

        match = _RX_NOTES_SEARCH.match(text)
        if match:
            query = match.group("q").strip().casefold()
            with self.lock:
                hits = [(n, note) for n, note in enumerate(self.data["notes"], 1) if query in note["text"].casefold()]
            if not hits:
                return f"No notes mention '{match.group('q').strip()}'."
            return "Matching notes:\n" + "\n".join(f"{n}. {note['text']}" for n, note in hits[:15])

        if _RX_NOTES_CLEAR.match(text):
            with self.lock:
                count = len(self.data["notes"])
            if not count:
                return "You don't have any notes to clear."
            return self._confirm_prompt("notes", None, count, "notes")
        return None

    # ---------- media and system ----------

    def _h_system(self, text):
        # "turn the music off" -> "turn off the music"
        text = re.sub(r"^((?:please\s+)?(?:turn|switch|shut))\s+(?!on\b|off\b|up\b|down\b)(.+?)\s+(on|off)$", r"\1 \3 \2", text, flags=re.I)

        match = _RX_VOLUME_SET.match(text)
        if match:
            token = match.group("n").lower()
            level = _LEVEL_WORDS.get(token) if not token.isdigit() else int(token)
            return _volume_set(level)
        match = _RX_VOLUME_STEP.match(text)
        if match:
            direction = match.group("dir") or match.group("dir2") or match.group("dir4")
            if not direction:
                direction = "up" if match.group("verb3").lower() in ("raise", "increase", "boost", "lift") else "down"
            soft = (match.group("soft") or "").lower()
            if match.group("n"):
                amount = int(match.group("n"))
            elif soft in ("a lot", "a ton", "a few notches"):
                amount = 25
            elif soft:
                amount = 5
            else:
                amount = 10
            return _volume_change(direction.lower(), amount)
        match = _RX_LOUDER.match(text)
        if match:
            return _volume_change("up" if match.group("dir").lower() == "louder" else "down", 10)
        match = _RX_TOO_LOUD.match(text)
        if match:
            return _volume_change("down" if match.group("what").lower() in ("loud", "noisy") else "up", 10)
        if _RX_MUTE.match(text):
            return _toggle_mute()
        match = _RX_MEDIA_ONOFF.match(text)
        if match:
            return _media_action("play" if match.group("onoff").lower() == "on" else "pause", match.group("app"))
        match = _RX_MEDIA_VERB.match(text)
        if match:
            verb = re.sub(r"\s+", " ", match.group("verb").lower())
            what, app = match.group("what"), match.group("app")
            ambiguous = (verb in ("play", "stop") and not (what or app)) \
                or (verb == "stop" and (what or "").lower() in ("it", "this", "that")) \
                or (verb == "start" and (not what or what.lower() in ("it", "this", "that") or app))
            if not ambiguous:        # bare "play"/"stop"/"start" could mean anything; "start spotify" launches it
                pausing = verb.split()[0] in ("pause", "stop", "halt")
                return _media_action("pause" if pausing else "play", app)
        if _RX_NOW_PLAYING.match(text):
            return _now_playing()
        if _RX_NEXT.match(text):
            return _media_action("next")
        if _RX_PREVIOUS.match(text):
            return _media_action("prev")
        if _RX_LOCK.match(text):
            return _lock_screen()
        if _RX_SLEEP.match(text):
            return _sleep_computer()
        if _RX_SHOW_DESKTOP.match(text):
            return _show_desktop()
        return None