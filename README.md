# Desktop-Observer (Alpha)

![Status](https://img.shields.io/badge/Status-Alpha-orange)
![Platform](https://img.shields.io/badge/Platform-Windows-blue)
![Python](https://img.shields.io/badge/Python-3.x-blue)
![AutoHotkey](https://img.shields.io/badge/AutoHotkey-v2-green)

Hugin is a personal Windows desktop assistant featuring an interactive GDI+ AutoHotkey creature overlay and a local Python HTTP backend.

Hugin combines desktop automation, productivity tools, quick lookups, conversational dialogue, persistent local memory, and a reactive desktop companion.

> **Development Status: Alpha** — This project is actively being developed. Features may be incomplete, bugs are expected, and compatibility has not been fully tested.

---

## Features

### Interactive Creature & Visuals (`Observer.ahk`)
- **Expressive GDI+ Companion:** Cursor-tracking lighting, blinking, yawning, hopping, sleep states, and hide-and-seek idle behaviors.
- **Tactile Interactions:** Responds to dragging/grabbing, slow cursor petting, and rapid jabs.
- **Ambient Reactions:** Syncs with local weather (including storm/lightning effects) and detects music from Spotify, Apple Music, Tidal, YouTube Music and other players (via Windows media sessions plus the audio meter) to listen alongside you.
- **Chat Overlay Panel:** Built-in dialogue panel (`Enter` to send, `Esc` to close, mouse-wheel scrolling, and copy/paste support).

### Productivity & System Controls (`productivity.py`)
- **Reminders, Timers & Alarms:** Natural-language scheduling (e.g., relative durations, clock times, weekdays) persisted across restarts in `data/productivity.json`.
- **Pomodoro Cycle:** Built-in focus/break timer management.
- **Lists & Quick Notes:** Create and manage to-do lists, shopping lists, and notes.
- **Media & Power Controls:** Adjust or mute system volume, play/pause/skip the player that is playing (e.g. "pause spotify", "resume", "next song", "what's playing"), lock the screen, put the PC to sleep, or show the desktop.

### Quick Lookups & Information (`lookups.py`, `backend.py`)
- **Unit & Currency Conversion:** Offline unit conversions (length, mass, temperature, etc.) and live currency exchange rates via Frankfurter / ECB.
- **Dictionary & Language Tools:** Definitions (`dictionaryapi.dev`), synonyms/antonyms (Datamuse), and text translation (MyMemory).
- **Web & Entertainment:** Weather forecasts, news headlines, Wikipedia summaries, facts, jokes, and interactive riddles.

### Desktop Automation (`desktop_actions/`, `backend.py`)
- **Window Management:** List open windows and minimize or maximize individual windows or all windows at once.
- **App & File Launcher:** Open installed applications, files, and folders.
- **Filesystem Tools:** Search for files and folders and generate directory summaries.
- **Math Evaluator:** Safe AST-based mathematical expression calculator.

### Conversation, Memory & Semantic Understanding (`dialogue_engine.py`, `memory_manager.py`, `intent_router.py`, `semantic/`)
- **Intent & Typo Handling:** Fuzzy matching, contraction expansion, and typo correction paired with RiveScript (`brain/*.rive`) rules.
- **Offline Semantic Brain (`semantic/`):** A data-driven concept graph and deterministic semantic-frame parser identify known entities, actions, speech acts, negation, tense, and clear verb-led multi-action clauses. The semantic engine maintains a small session-local entity/action context to resolve simple follow-ups ("open it") and corrections ("no, I meant Chrome"). It can infer possible goals from explicitly directed graph relationships, but never executes inferred goals. The backend still uses the existing router for ordinary commands; multi-action requests are recognised and described but are not executed until a separately validated sequence executor exists. No LLM, model download, or network request is required. It also includes an **adaptive learner** (`semantic/adaptive_learner.py`) that counts repeated successful phrase-to-intent patterns and within-session intent transitions. It stores only SHA-256 phrase fingerprints and intent counts in `data/semantic_learning.json`, not raw utterances. Hints require at least three observations and 80% agreement; transition hints explicitly require confirmation and never trigger actions. Failed/unconfirmed turns are not learned. Learning is bounded, local, resettable through `AdaptiveLearner.reset()`, and failures to save cannot interrupt command handling.
- **Flexible Phrasing:** Commands work however you word them (`phrasing.py`): polite wrappers ("could you please...", "I want you to...", "...for me"), filler words ("my", "the", "some"), and common command typos ("set a timre", "pasue music") all work. It is not full proof since it does not rely on an LLM so it cannot answer any type of question or action yet.
- **Dynamic Moods & Quirk Engine:** Time-of-day moods (morning, lunch, night), conversational mood shifts, and topic callbacks.
- **Persistent Memory:** Remembers the user's name, custom creature wake names, locations, preferences, and recent conversations in local JSON files.

---

## Project Structure

```text
Desktop-Observer/
├── Observer.ahk          # AutoHotkey v2 GDI+ creature overlay, UI panel, and backend launcher
├── backend.py            # Local Python HTTP server (127.0.0.1:8765) and core command router
├── intent_router.py      # Contraction expansion, typo correction, and fuzzy intent classification
├── semantic/             # Offline concept graph, frame parser, and semantic interpretation
│   ├── semantic_engine.py
│   ├── adaptive_learner.py
│   ├── frame_parser.py
│   ├── concept_graph.py
│   └── knowledge/         # Editable concepts and relationships (JSON)
├── phrasing.py           # Strips polite/filler wording and fixes command typos before commands are matched
├── dialogue_engine.py    # Mood tracking, idle chatter, callbacks, and response tone styling
├── memory_manager.py     # Persistent JSON storage for user facts, preferences, and chat history
├── media_control.py      # Windows media sessions (SMTC): detect and control Spotify, Apple Music, browsers...
├── productivity.py       # Reminders, timers, alarms, Pomodoro, lists/notes, and media/system keys
├── lookups.py            # Offline unit converter, currency rates, dictionary, and translation
├── desktop_actions/
│   ├── filesystem.py     # Safe file/folder search and directory summarization
│   └── windows.py        # Win32 window enumeration and minimization
├── brain/                # RiveScript dialogue, command, and math pattern files
├── data/                 # Local runtime JSON storage (memory, state, reminders)
├── tests/                # Backend, intent-routing, productivity, and filesystem tests
└── semantic/tests/       # Semantic engine and persisted-data validation tests
```

---

## Requirements

- **OS:** Windows 10 or Windows 11
- **Python:** Python 3.10 or newer (supports an optional local `venv\` in the project root)
- **AutoHotkey:** AutoHotkey v2.0
- **Network:** Internet connection for weather, news, Wikipedia, currency rates, dictionary, and translation features (core desktop actions, reminders, and unit conversions work offline)

---

## Installation & Usage

**1. Clone the repository and install Python dependencies:**

From the `Desktop-Observer` project folder, run:
```bash
python -m pip install -r requirements.txt
```

The Python backend checks its required third-party packages before startup. If any are missing, Hugin displays a clear error listing the packages and the installation command, then exits without attempting to run with an incomplete environment. The check does not install packages or change your Python environment automatically.

*(`winsdk` is optional: install it with `pip install winsdk` to enable exact play/pause/skip and "what's playing" for Spotify and other players. Without it the assistant falls back to the global play/pause media key.)*

**Developer tests:** Install the test runner with `pip install pytest`, then run `python -m pytest` from the project directory. The test suite does not require the optional Windows media-session package.

**2. Optional environment configuration:**
- `CREATURE_TRANSLATE_EMAIL`: Set to a valid email address to increase the free MyMemory daily translation quota from 5,000 to 50,000 characters/day.

**3. Launch the application:**
Run `Observer.ahk` using AutoHotkey v2. It automatically starts `backend.py` in the background on `http://127.0.0.1:8765` and connects the creature overlay to it.

---

## Planned Improvements
- Resolution-independent interface positioning and DPI scaling refinements.
- Improved multi-monitor support.
- Expanded personality, idle behaviors, and conversational interactions.
- Expand semantic coverage and reference resolution; add a per-step validated multi-command executor before enabling compound-action execution.
- Additional desktop automation capabilities.
- Performance optimization and stability improvements.

*Planned features are subject to change.*

---

## Known Limitations
- Compatibility across different screen resolutions and multi-monitor setups requires further testing.
- Windows display scaling may affect overlay and chat panel positioning.
- Some features may behave unexpectedly during Alpha development.

## Safety & Privacy
- Memory, preferences, and reminders are stored locally as unencrypted JSON files inside `data/`.
- The local HTTP server binds strictly to `127.0.0.1:8765`.
- Filesystem, window, and power automation commands should be used carefully.
- Avoid storing sensitive personal information in the application if any other person has the ability to access it.

## AI Development Acknowledgement
AI tools were used as development aids for code generation, debugging, problem-solving, and implementation. I manage in its entirety project direction, feature planning, integration, and development decisions.

## Feedback & Bug Reports
Feedback, suggestions, and bug reports are welcome through GitHub Issues.
When reporting bugs, include your Windows version, screen resolution, display scaling, and relevant error messages where possible.

## License
See the repository's `LICENSE` file for usage, modification, and distribution terms.