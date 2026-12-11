"""Small, privacy-conscious adaptive learner for Hugin's semantic layer.

Learns repeated successful intent patterns and command transitions. It never
executes commands: learned information is exposed only as ranked hints.
Raw utterances are not persisted; phrase fingerprints are stored instead.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "semantic_learning.json"


def normalize_phrase(text: str) -> str:
    text = str(text or "").casefold().replace("’", "'")
    text = re.sub(r"[^\w\s']", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


class AdaptiveLearner:
    """Learns conservative statistical hints from repeated successful turns."""

    VERSION = 1
    MAX_PHRASES = 500
    MAX_TRANSITIONS = 250
    MIN_PHRASE_OBSERVATIONS = 3
    MIN_TRANSITION_OBSERVATIONS = 3
    MIN_CONFIDENCE = 0.80

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else DEFAULT_PATH
        self._lock = threading.RLock()
        self._phrases: dict[str, dict[str, int]] = {}
        self._transitions: dict[str, dict[str, int]] = {}
        self._last_successful_intent: str | None = None
        self.load()

    @staticmethod
    def _fingerprint(text: str) -> str:
        normalized = normalize_phrase(text)
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest() if normalized else ""

    def load(self) -> None:
        with self._lock:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                self._phrases, self._transitions = {}, {}
                return

            # A syntactically valid JSON file can still contain an invalid schema.
            if not isinstance(data, dict) or data.get("version") != self.VERSION:
                self._phrases, self._transitions = {}, {}
                return

            self._phrases = self._clean_counts(
                data.get("phrases"), self.MAX_PHRASES
            )
            self._transitions = self._clean_counts(
                data.get("transitions"), self.MAX_TRANSITIONS
            )

    @staticmethod
    def _clean_counts(value: object, limit: int) -> dict[str, dict[str, int]]:
        if not isinstance(value, dict):
            return {}
        result: dict[str, dict[str, int]] = {}
        for fingerprint, counts in list(value.items())[-limit:]:
            if (
                not isinstance(fingerprint, str)
                or not re.fullmatch(r"[0-9a-f]{64}", fingerprint)
                or not isinstance(counts, dict)
            ):
                continue

            clean_counts = {
                intent: min(10_000, count)
                for intent, count in counts.items()
                if isinstance(intent, str)
                and intent.strip()
                and isinstance(count, int)
                and not isinstance(count, bool)
                and count > 0
            }
            if clean_counts:
                result[fingerprint] = clean_counts
        return result

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": self.VERSION, "phrases": self._phrases, "transitions": self._transitions}
        temporary_name = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.path.parent,
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                delete=False,
            ) as stream:
                temporary_name = stream.name
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_name, self.path)
        finally:
            if temporary_name and os.path.exists(temporary_name):
                try:
                    os.unlink(temporary_name)
                except OSError:
                    pass

    def observe(self, text: str, intent: str | None, successful: bool) -> None:
        """Record only successful, named command outcomes."""
        if not successful or not isinstance(intent, str) or not intent.strip() or not normalize_phrase(text):
            return
        fingerprint = self._fingerprint(text)
        with self._lock:
            counts = self._phrases.setdefault(fingerprint, {})
            counts[intent] = min(10000, counts.get(intent, 0) + 1)
            if self._last_successful_intent and self._last_successful_intent != intent:
                key = self._last_successful_intent
                transitions = self._transitions.setdefault(key, {})
                transitions[intent] = min(10000, transitions.get(intent, 0) + 1)
            self._last_successful_intent = intent
            self._trim(self._phrases, self.MAX_PHRASES)
            self._trim(self._transitions, self.MAX_TRANSITIONS)
            try:
                self._save()
            except OSError:
                # Learning must never break ordinary command handling.
                pass

    @staticmethod
    def _trim(mapping: dict, limit: int) -> None:
        while len(mapping) > limit:
            mapping.pop(next(iter(mapping)))

    def phrase_hint(self, text: str) -> dict | None:
        fingerprint = self._fingerprint(text)
        if not fingerprint:
            return None
        with self._lock:
            counts = dict(self._phrases.get(fingerprint, {}))
        total = sum(counts.values())
        if total < self.MIN_PHRASE_OBSERVATIONS:
            return None
        intent, count = max(counts.items(), key=lambda item: item[1])
        confidence = count / total
        if confidence < self.MIN_CONFIDENCE:
            return None
        return {"intent": intent, "observations": total, "confidence": round(confidence, 3)}

    def next_action_hint(self, current_intent: str | None) -> dict | None:
        if not current_intent:
            return None
        with self._lock:
            counts = dict(self._transitions.get(current_intent, {}))
        total = sum(counts.values())
        if total < self.MIN_TRANSITION_OBSERVATIONS:
            return None
        intent, count = max(counts.items(), key=lambda item: item[1])
        confidence = count / total
        if confidence < self.MIN_CONFIDENCE:
            return None
        return {"intent": intent, "observations": total, "confidence": round(confidence, 3), "requires_confirmation": True}

    def reset(self) -> None:
        """Erase learned patterns and session transition state."""
        with self._lock:
            self._phrases.clear()
            self._transitions.clear()
            self._last_successful_intent = None
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass

    def stats(self) -> dict:
        with self._lock:
            return {"phrase_patterns": len(self._phrases), "intent_transitions": len(self._transitions)}
