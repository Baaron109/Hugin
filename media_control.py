"""
Media detection and control through the Windows media session API (SMTC).

This is the same system that powers the media tile in the Windows volume flyout
and the media keys on laptops. Spotify, Apple Music, YouTube Music (browser or
desktop), Tidal, Deezer, Amazon Music, VLC, foobar2000, Chrome/Edge/Firefox tabs
and most other players register a "session" with it, so one API covers all of them
and tells us which one is actually playing.

Needs ONE optional package (Windows only):

    pip install winsdk          (or:  pip install winrt-Windows.Media.Control winrt-Windows.Foundation winrt-runtime)

Without it everything still works the old way: control() reports "not handled" and
the caller falls back to the global media keys, and detection falls back to the
audio-meter + known-app-list logic in Observer.ahk.
"""

import asyncio
import re
import threading
import time

try:  # preferred package
    from winsdk.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as _Manager
except Exception:
    try:  # alternative projection
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as _Manager
    except Exception:
        _Manager = None

_PLAYING = 4          # GlobalSystemMediaTransportControlsSessionPlaybackStatus.Playing
_PAUSED = 5
_TYPE_MUSIC = 1       # MediaPlaybackType.Music
_TYPE_VIDEO = 2       # MediaPlaybackType.Video

# substring of the app id (lowercase) -> name shown to the user
_FRIENDLY = (
    ("spotify", "Spotify"),
    ("applemusic", "Apple Music"),
    ("apple music", "Apple Music"),
    ("itunes", "iTunes"),
    ("tidal", "Tidal"),
    ("deezer", "Deezer"),
    ("amazonmusic", "Amazon Music"),
    ("amazon music", "Amazon Music"),
    ("youtubemusic", "YouTube Music"),
    ("youtube music", "YouTube Music"),
    ("ytmdesktop", "YouTube Music"),
    ("plexamp", "Plexamp"),
    ("foobar", "foobar2000"),
    ("musicbee", "MusicBee"),
    ("winamp", "Winamp"),
    ("vlc", "VLC"),
    ("zunemusic", "Groove Music"),
    ("zunevideo", "Media Player"),
    ("mediaplayer", "Media Player"),
    ("msedge", "Edge"),
    ("chrome", "Chrome"),
    ("brave", "Brave"),
    ("opera", "Opera"),
    ("vivaldi", "Vivaldi"),
    ("firefox", "Firefox"),
)
_MUSIC_APPS = {"Spotify", "Apple Music", "iTunes", "Tidal", "Deezer", "Amazon Music", "YouTube Music",
               "Plexamp", "foobar2000", "MusicBee", "Winamp", "Groove Music"}
_BROWSERS = {"Edge", "Chrome", "Brave", "Opera", "Vivaldi", "Firefox"}
# things people say that really live inside a browser tab
_WEB_SERVICES = {"youtube", "youtube music", "yt music", "soundcloud", "pandora"}
_ALIASES = {"yt music": "youtube music", "itunes": "apple music", "groove": "groove music",
            "foobar": "foobar2000", "media player": "media player"}


def available():
    return _Manager is not None


# ---------------------------------------------------------------- async plumbing

_loop = None
_loop_lock = threading.Lock()
_manager = None                 # touched only from the loop thread
_cache = {"time": 0.0, "sessions": []}
_last_query = 0.0
_last_paused = set()            # app ids we paused, so "resume" goes back to the same one


def _ensure_loop():
    global _loop
    with _loop_lock:
        if _loop is None:
            loop = asyncio.new_event_loop()
            threading.Thread(target=loop.run_forever, daemon=True, name="media-sessions").start()
            loop.call_soon_threadsafe(lambda: loop.create_task(_poll()))
            _loop = loop
    return _loop


def _run(coro, timeout=2.5):
    future = asyncio.run_coroutine_threadsafe(coro, _ensure_loop())
    try:
        return future.result(timeout)
    except Exception:
        future.cancel()
        raise


async def _get_manager():
    global _manager
    if _manager is None:
        _manager = await _Manager.request_async()
    return _manager


def _friendly(app_id):
    raw = str(app_id or "")
    low = raw.lower()
    for key, name in _FRIENDLY:
        if key in low:
            return name
    if re.fullmatch(r"[0-9a-f]{16}", low):          # Firefox reports a bare hex id
        return "Firefox"
    cleaned = re.sub(r"\.exe$", "", raw.split("!")[-1].split("_")[0], flags=re.I)
    return cleaned or "a media player"


async def _describe(session):
    info = session.get_playback_info()
    try:
        status = int(info.playback_status)
    except Exception:
        status = 0
    try:
        ptype = int(info.playback_type) if info.playback_type is not None else 0
    except Exception:
        ptype = 0
    title = artist = ""
    try:
        props = await session.try_get_media_properties_async()
        title, artist = props.title or "", props.artist or ""
    except Exception:
        pass
    app_id = str(session.source_app_user_model_id or "")
    app = _friendly(app_id)
    if ptype == _TYPE_MUSIC or app in _MUSIC_APPS:
        kind = "music"
    elif ptype == _TYPE_VIDEO:
        kind = "video"
    else:
        kind = "unknown"
    return {"id": app_id, "app": app, "status": status, "kind": kind, "title": title, "artist": artist,
            "browser": app in _BROWSERS}


async def _snapshot():
    mgr = await _get_manager()
    return [await _describe(s) for s in mgr.get_sessions()]


async def _poll():
    """Keeps a fresh snapshot while somebody is asking for it, and idles otherwise."""
    global _cache, _manager
    while True:
        if time.time() - _last_query < 60:
            try:
                _cache = {"time": time.time(), "sessions": await _snapshot()}
            except Exception:
                _manager = None            # reconnect next time
                _cache = {"time": time.time(), "sessions": []}
            await asyncio.sleep(1.0)
        else:
            await asyncio.sleep(2.0)


# ---------------------------------------------------------------- detection

def status_line():
    """One line for Observer.ahk:  'playing<TAB>kind<TAB>app<TAB>title<TAB>artist' | 'idle' | 'unavailable'.
    Answers from the cache, so it returns immediately."""
    global _last_query
    if not available():
        return "unavailable"
    _last_query = time.time()
    try:
        _ensure_loop()
    except Exception:
        return "unavailable"
    playing = [s for s in _cache["sessions"] if s["status"] == _PLAYING]
    if not playing:
        return "idle"
    best = next((s for s in playing if s["kind"] == "music"), playing[0])
    clean = lambda text: str(text).replace("\t", " ").replace("\n", " ")
    return "\t".join(["playing", best["kind"], clean(best["app"]), clean(best["title"]), clean(best["artist"])])


def now_playing():
    """Human sentence for 'what's playing', or None when it can't be worked out."""
    if not available():
        return None
    try:
        sessions = _run(_snapshot())
    except Exception:
        return None
    playing = [s for s in sessions if s["status"] == _PLAYING]
    pool = playing or [s for s in sessions if s["status"] == _PAUSED]
    if not pool:
        return "Nothing is playing right now."
    best = next((s for s in pool if s["kind"] == "music"), pool[0])
    what = best["title"] or "something"
    if best["artist"]:
        what += f" by {best['artist']}"
    verb = "playing" if best in playing else "paused"
    return f"{what} is {verb} on {best['app']}."


# ---------------------------------------------------------------- control

def _wanted_app(app):
    key = re.sub(r"\s+", " ", (app or "").lower()).strip()
    return _ALIASES.get(key, key)


def _matches(desc, wanted):
    if not wanted:
        return True
    if wanted in _WEB_SERVICES:
        return desc["browser"]
    return wanted in desc["app"].lower() or wanted in desc["id"].lower()


async def _act(action, app):
    mgr = await _get_manager()
    pairs = [(s, await _describe(s)) for s in mgr.get_sessions()]
    if not pairs:
        return ("none", "")
    wanted = _wanted_app(app)
    if wanted:
        pairs = [p for p in pairs if _matches(p[1], wanted)]
        if not pairs:
            return ("noapp", app)
    playing = [p for p in pairs if p[1]["status"] == _PLAYING]

    if action == "toggle":
        action = "pause" if playing else "play"

    if action == "pause":
        if not playing:
            return ("already_paused", "")
        done = []
        for session, desc in playing:
            if await session.try_pause_async():
                done.append(desc["app"])
                _last_paused.add(desc["id"])
        return ("ok", ", ".join(done)) if done else ("failed", "")

    if action == "play":
        if playing:
            return ("already_playing", playing[0][1]["app"])
        target = next((p for p in pairs if p[1]["id"] in _last_paused), None)
        if target is None:
            current = mgr.get_current_session()
            cur_id = current.source_app_user_model_id if current else None
            target = next((p for p in pairs if p[1]["id"] == cur_id), pairs[0])
        if await target[0].try_play_async():
            _last_paused.discard(target[1]["id"])
            return ("ok", target[1]["app"])
        return ("failed", "")

    if action in ("next", "prev"):
        target = playing[0] if playing else None
        if target is None:
            current = mgr.get_current_session()
            cur_id = current.source_app_user_model_id if current else None
            target = next((p for p in pairs if p[1]["id"] == cur_id), pairs[0])
        call = target[0].try_skip_next_async if action == "next" else target[0].try_skip_previous_async
        if await call():
            return ("ok", target[1]["app"])
        return ("failed", "")

    return ("failed", "")


def control(action, app=None):
    """action: play | pause | toggle | next | prev.  Returns (handled, message).
    handled=False means the caller should fall back to the global media keys."""
    if not available():
        return (False, "")
    try:
        outcome, detail = _run(_act(action, app))
    except Exception:
        return (False, "")

    if outcome == "ok":
        messages = {
            "play": f"Resumed {detail}.",
            "pause": f"Paused {detail}.",
            "next": f"Skipped to the next track on {detail}.",
            "prev": f"Went back a track on {detail}.",
        }
        return (True, messages.get(action, "Done."))
    if outcome == "already_paused":
        return (True, "Nothing is playing right now, so there's nothing to pause.")
    if outcome == "already_playing":
        return (True, f"{detail} is already playing.")
    if outcome == "noapp":
        return (True, f"I can't find {detail} with media controls open. Is it running?")
    return (False, "")      # "none" or "failed": let the media key have a go
