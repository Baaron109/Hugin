import json
import re
import os
import tempfile
import threading
from datetime import datetime
from pathlib import Path


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat()


def _parse_iso(ts: str) -> datetime | None:
    if not isinstance(ts, str) or not ts:
        return None
    try:
        return datetime.fromisoformat(ts)
    except ValueError:
        return None


def _safe_int(value: object, default: int = 0) -> int:
    """Read an integer from persisted state without trusting its contents."""
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


class MemoryManager:
    """
    Manages short-term conversational context and persistent JSON storage
    for long-term memories (creature_memory.json) and mood/state (creature_state.json).
    """

    MAX_SHORT_TERM = 12
    MAX_FACTS = 50
    MAX_TOPIC_ENTRIES = 30
    MAX_CALLBACKS = 20

    def __init__(self, data_dir: Path, lock: threading.RLock):
        self.data_dir = Path(data_dir).expanduser()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.lock = lock

        self.memory_file = self.data_dir / "creature_memory.json"
        self.state_file = self.data_dir / "creature_state.json"

        # Short-term memory (in-memory session buffer)
        self.recent_messages: list[dict] = []
        self.current_topic: str | None = None
        self.last_bot_question: str | None = None
        self.last_command_executed: str | None = None
        self.pending_clarification: str | None = None

        # Persistent stores
        self.memory = self._load_memory()
        self.state = self._load_state()

    # ------------------------------------------------------------
    # JSON PERSISTENCE WITH CORRUPTION RECOVERY
    # ------------------------------------------------------------

    def _safe_load_json(self, path: Path, default: dict) -> dict:
        if not path.exists():
            return dict(default)
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("Root JSON element is not an object")
            return data
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            print(f"[MEMORY] Recovering corrupted/unreadable file {path.name}: {exc}")
            backup = path.with_suffix(f".corrupt.{int(datetime.now().timestamp())}.bak")
            try:
                path.replace(backup)
            except OSError:
                pass
            return dict(default)

    def _atomic_save_json(self, path: Path, payload: dict) -> None:
        """Write JSON through a same-directory temporary file and atomic replace."""
        with self.lock:
            temporary_name = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    dir=path.parent,
                    prefix=f".{path.name}.",
                    suffix=".tmp",
                    delete=False,
                ) as stream:
                    temporary_name = stream.name
                    json.dump(payload, stream, indent=4, ensure_ascii=False)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary_name, path)
            finally:
                if temporary_name and os.path.exists(temporary_name):
                    try:
                        os.unlink(temporary_name)
                    except OSError:
                        pass

    def _default_memory(self) -> dict:
        return {
            "user_profile": {
                "preferred_name": "",
                "honorific": "",
                "observer_name": "",
                "location": {}
            },
            "preferences": {
                "interests": [],
                "book_genres": [],
                "music_genres": [],
                "disliked_genres": [],
                "general": []
            },
            "explicit_facts": [],
            "recurring_topics": {},
            "notable_callbacks": []
        }

    def _default_state(self) -> dict:
        return {
            "mood": "Calm",
            "mood_intensity": 0,
            "turns_since_mood_shift": 0,
            "personality": {
                "baseline_mood": "Calm",
                "curiosity": 0.7,
                "warmth": 0.75,
                "favourite_subjects": ["astronomy", "music", "curious trivia", "rainy afternoons"],
                "disliked_things": ["messy folders", "unanswered riddles"],
                "quirks": [
                    "taps an imaginary paw while thinking",
                    "perks up at interesting questions",
                    "quietly hums when things are running smoothly"
                ]
            },
            "idle_config": {
                "enabled": True,
                "idle_after_seconds": 300,
                "min_interval_seconds": 600
            },
            "interaction_stats": {
                "total_turns": 0,
                "last_interaction_at": "",
                "last_idle_at": ""
            }
        }

    def _load_memory(self) -> dict:
        default = self._default_memory()
        loaded = self._safe_load_json(self.memory_file, default)

        # Merge schema safely
        profile = loaded.get("user_profile") if isinstance(loaded.get("user_profile"), dict) else {}
        for k, v in default["user_profile"].items():
            profile.setdefault(k, v)
        if not isinstance(profile.get("location"), dict):
            profile["location"] = {}

        prefs = loaded.get("preferences") if isinstance(loaded.get("preferences"), dict) else {}
        for k, v in default["preferences"].items():
            if not isinstance(prefs.get(k), list):
                prefs[k] = list(v)

        facts = loaded.get("explicit_facts") if isinstance(loaded.get("explicit_facts"), list) else []
        topics = loaded.get("recurring_topics") if isinstance(loaded.get("recurring_topics"), dict) else {}
        callbacks = loaded.get("notable_callbacks") if isinstance(loaded.get("notable_callbacks"), list) else []

        migrated = {
            "user_profile": profile,
            "preferences": prefs,
            "explicit_facts": facts[-self.MAX_FACTS:],
            "recurring_topics": topics,
            "notable_callbacks": callbacks[-self.MAX_CALLBACKS:]
        }

        # Migrate legacy preferences.json once if creature_memory.json did not exist
        legacy_file = self.data_dir / "preferences.json"
        if not self.memory_file.exists() and legacy_file.exists():
            legacy = self._safe_load_json(legacy_file, {})
            if isinstance(legacy, dict):
                if isinstance(legacy.get("name"), str):
                    migrated["user_profile"]["preferred_name"] = legacy["name"]
                if isinstance(legacy.get("honorific"), str):
                    migrated["user_profile"]["honorific"] = legacy["honorific"]
                if isinstance(legacy.get("observer_name"), str):
                    migrated["user_profile"]["observer_name"] = legacy["observer_name"]
                if isinstance(legacy.get("location"), dict):
                    migrated["user_profile"]["location"] = legacy["location"]
                for k in ("interests", "book_genres", "music_genres", "disliked_genres"):
                    if isinstance(legacy.get(k), list):
                        migrated["preferences"][k] = legacy[k]

        self.memory = migrated
        self.save_memory()
        return migrated

    def _load_state(self) -> dict:
        default = self._default_state()
        loaded = self._safe_load_json(self.state_file, default)

        valid_moods = {"Curious", "Pleased", "Focused", "Quiet", "Calm"}
        mood = loaded.get("mood") if loaded.get("mood") in valid_moods else "Calm"

        personality = loaded.get("personality") if isinstance(loaded.get("personality"), dict) else {}
        for k, v in default["personality"].items():
            personality.setdefault(k, v)

        idle_cfg = loaded.get("idle_config") if isinstance(loaded.get("idle_config"), dict) else {}
        for k, v in default["idle_config"].items():
            idle_cfg.setdefault(k, v)

        stats = loaded.get("interaction_stats") if isinstance(loaded.get("interaction_stats"), dict) else {}
        for k, v in default["interaction_stats"].items():
            stats.setdefault(k, v)

        state = {
            "mood": mood,
            "mood_intensity": _safe_int(loaded.get("mood_intensity")),
            "turns_since_mood_shift": _safe_int(loaded.get("turns_since_mood_shift")),
            "personality": personality,
            "idle_config": idle_cfg,
            "interaction_stats": stats
        }
        self.state = state
        self.save_state()
        return state

    def save_memory(self) -> None:
        self._atomic_save_json(self.memory_file, self.memory)

    def save_state(self) -> None:
        self._atomic_save_json(self.state_file, self.state)

    # ------------------------------------------------------------
    # SHORT-TERM MEMORY
    # ------------------------------------------------------------

    def record_turn(self, user_msg: str, bot_reply: str, intent: str | None, topic: str | None) -> None:
        with self.lock:
            self.recent_messages.append({
                "user": user_msg,
                "assistant": bot_reply,
                "intent": intent,
                "topic": topic,
                "timestamp": _now_iso()
            })
            if len(self.recent_messages) > self.MAX_SHORT_TERM:
                self.recent_messages = self.recent_messages[-self.MAX_SHORT_TERM:]

            if topic:
                self.current_topic = topic

            # Track if the assistant ended with a question
            sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", bot_reply.strip()) if s.strip()]
            if sentences and sentences[-1].endswith("?"):
                self.last_bot_question = sentences[-1]
            else:
                self.last_bot_question = None

    def get_recent_context_summary(self) -> dict:
        with self.lock:
            last_turn = self.recent_messages[-1] if self.recent_messages else None
            return {
                "current_topic": self.current_topic,
                "last_bot_question": self.last_bot_question,
                "last_command_executed": self.last_command_executed,
                "last_user_message": last_turn["user"] if last_turn else None,
                "last_assistant_reply": last_turn["assistant"] if last_turn else None,
                "turn_count": len(self.recent_messages)
            }

    def find_recent_mention(self, keyword: str) -> str | None:
        kw = keyword.casefold()
        with self.lock:
            for turn in reversed(self.recent_messages):
                if kw in turn["user"].casefold():
                    return turn["user"]
        return None

    # ------------------------------------------------------------
    # LONG-TERM MEMORY OPERATIONS
    # ------------------------------------------------------------

    def get_seconds_since_last_interaction(self) -> float | None:
        last_ts = _parse_iso(self.state["interaction_stats"].get("last_interaction_at", ""))
        if not last_ts:
            return None
        return (datetime.now().astimezone() - last_ts).total_seconds()

    def touch_interaction(self) -> None:
        with self.lock:
            stats = self.state["interaction_stats"]
            stats["total_turns"] = int(stats.get("total_turns", 0)) + 1
            stats["last_interaction_at"] = _now_iso()
            self.save_state()

    def record_topic_mention(self, topic: str, snippet: str | None = None) -> None:
        if not topic or len(topic) < 2:
            return
        norm = topic.strip().casefold()
        with self.lock:
            topics = self.memory["recurring_topics"]
            entry = topics.get(norm, {"label": topic.strip(), "count": 0, "last_seen": ""})
            entry["count"] = int(entry.get("count", 0)) + 1
            entry["last_seen"] = _now_iso()
            topics[norm] = entry

            # Prune least frequent / oldest topics if above bound
            if len(topics) > self.MAX_TOPIC_ENTRIES:
                sorted_keys = sorted(
                    topics.keys(),
                    key=lambda k: (topics[k].get("count", 0), topics[k].get("last_seen", ""))
                )
                for old_k in sorted_keys[: len(topics) - self.MAX_TOPIC_ENTRIES]:
                    del topics[old_k]

            # Store meaningful snippets for future conversation callbacks (avoid noise)
            if snippet and 15 <= len(snippet) <= 140 and not snippet.endswith("?"):
                callbacks = self.memory["notable_callbacks"]
                if not any(c.get("topic") == norm for c in callbacks[-3:]):
                    callbacks.append({
                        "topic": norm,
                        "label": topic.strip(),
                        "snippet": snippet.strip(),
                        "saved_at": _now_iso()
                    })
                    self.memory["notable_callbacks"] = callbacks[-self.MAX_CALLBACKS:]

            self.save_memory()

    def get_callback_candidate(self) -> dict | None:
        with self.lock:
            callbacks = self.memory.get("notable_callbacks", [])
            if not callbacks:
                return None
            # Prefer a callback not from the current topic
            for item in reversed(callbacks):
                if item.get("topic") != (self.current_topic or "").casefold():
                    return item
            return callbacks[-1]

    def remember_fact(self, fact_text: str) -> str:
        cleaned = re.sub(r"\s+", " ", fact_text).strip(" .!?")
        if len(cleaned) < 3:
            return "Tell me a bit more specifically what you'd like me to remember."

        with self.lock:
            facts = self.memory["explicit_facts"]
            # Avoid exact duplicates
            for existing in facts:
                if existing["text"].casefold() == cleaned.casefold():
                    return f"I already have that noted down: \"{existing['text']}\"."

            facts.append({
                "text": cleaned,
                "saved_at": _now_iso()
            })
            self.memory["explicit_facts"] = facts[-self.MAX_FACTS:]
            self.save_memory()
        return f"Got it — I'll remember that {cleaned}."

    def correct_memory(self, old_part: str, new_part: str) -> str:
        old_clean = old_part.strip().casefold()
        new_clean = new_part.strip(" .!?")
        if not old_clean or not new_clean:
            return "Tell me what to update, for example: 'Actually, my name is Sam' or 'Correct fact: X to Y'."

        with self.lock:
            # 1. Check explicit facts
            for item in reversed(self.memory["explicit_facts"]):
                if old_clean in item["text"].casefold():
                    item["text"] = new_clean
                    item["saved_at"] = _now_iso()
                    self.save_memory()
                    return f"Updated! I've replaced that note with: \"{new_clean}\"."

            # 2. Check preferences/interests
            prefs = self.memory["preferences"]
            for key in ("interests", "book_genres", "music_genres", "disliked_genres", "general"):
                for idx, val in enumerate(prefs[key]):
                    if old_clean in str(val).casefold():
                        prefs[key][idx] = new_clean
                        self.save_memory()
                        return f"Updated your saved preference from '{val}' to '{new_clean}'."

        return f"I couldn't find anything matching '{old_part}' in my memory to update."

    def forget_memory_item(self, query: str) -> str:
        q = query.strip().casefold()
        if not q:
            return "What would you like me to forget?"

        with self.lock:
            if q in ("everything", "all memories", "all facts", "your memory"):
                self.memory["explicit_facts"] = []
                self.memory["recurring_topics"] = {}
                self.memory["notable_callbacks"] = []
                self.save_memory()
                return "I've cleared all stored facts and topic history from my memory."

            removed = []
            # Remove matching explicit facts
            before_facts = len(self.memory["explicit_facts"])
            self.memory["explicit_facts"] = [
                f for f in self.memory["explicit_facts"]
                if q not in f["text"].casefold()
            ]
            if len(self.memory["explicit_facts"]) < before_facts:
                removed.append("matching saved note(s)")

            # Remove matching preferences
            prefs = self.memory["preferences"]
            for key in ("interests", "book_genres", "music_genres", "disliked_genres", "general"):
                before = len(prefs[key])
                prefs[key] = [v for v in prefs[key] if q not in str(v).casefold()]
                if len(prefs[key]) < before:
                    removed.append(f"matching {key.replace('_', ' ')}")

            # Remove matching recurring topics
            topics_to_del = [k for k in self.memory["recurring_topics"] if q in k]
            for k in topics_to_del:
                del self.memory["recurring_topics"][k]
            if topics_to_del:
                removed.append("topic history")

            if removed:
                self.save_memory()
                return f"Done. I've forgotten {', '.join(removed)} related to '{query.strip()}'."

        return f"I didn't find anything about '{query.strip()}' in my memory."

    def get_full_memory_summary(self) -> str:
        with self.lock:
            prof = self.memory["user_profile"]
            prefs = self.memory["preferences"]
            facts = self.memory["explicit_facts"]
            topics = self.memory["recurring_topics"]

            loc = prof.get("location", {})
            loc_str = f"{loc.get('city')}, {loc.get('country')}" if loc.get("city") else "None saved"

            def fmt_list(items):
                return ", ".join(str(x) for x in items) if items else "None"

            top_topics = sorted(
                topics.values(), key=lambda t: t.get("count", 0), reverse=True
            )[:5]
            topics_str = ", ".join(f"{t['label']} ({t['count']}x)" for t in top_topics) if top_topics else "None yet"

            lines = [
                "Here is what I currently remember:",
                f"- Name: {prof.get('preferred_name') or 'Not set'}",
                f"- Form of address: {prof.get('honorific') or 'Not set'}",
                f"- My name: {prof.get('observer_name') or 'Not set'}",
                f"- Location: {loc_str}",
                f"- Interests: {fmt_list(prefs.get('interests'))}",
                f"- Book genres: {fmt_list(prefs.get('book_genres'))}",
                f"- Music genres: {fmt_list(prefs.get('music_genres'))}",
                f"- Disliked genres: {fmt_list(prefs.get('disliked_genres'))}",
                f"- Recurring topics: {topics_str}"
            ]
            if facts:
                lines.append("- Specific facts you asked me to remember:")
                for item in facts[-8:]:
                    lines.append(f"  • {item['text']}")
            else:
                lines.append("- Specific facts: None saved yet")

            return "\n".join(lines)