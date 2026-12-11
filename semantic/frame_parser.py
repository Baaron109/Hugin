"""Deterministic linguistic frame extraction for Hugin.

This is deliberately a compact, explainable parser rather than a full NLP stack.
It extracts speech acts, action clauses, negation, tense, entities and references.
"""

from __future__ import annotations

import re

NEGATION_RE = re.compile(
    r"\b(?:not|never|no|don't|do not|doesn't|does not|didn't|did not|cannot|can't|won't|will not|shouldn't|should not|without)\b",
    re.I,
)
QUESTION_RE = re.compile(r"^\s*(?:what|when|where|why|who|which|how|is|are|am|do|does|did|should|would|will|can|could|may)\b", re.I)
PAST_RE = re.compile(r"\b(?:opened|launched|started|played|paused|closed|minimized|searched|found|was|were)\b", re.I)
FUTURE_RE = re.compile(r"\b(?:will|going to|tomorrow|later)\b", re.I)

ACTION_PATTERNS = [
    ("launch", re.compile(r"\b(?:open|launch|start|run|fire\s+up|boot\s+up|bring\s+up|pull\s+up|get)\b", re.I)),
    ("play", re.compile(r"\b(?:play|put\s+on|turn\s+on)\b", re.I)),
    ("pause", re.compile(r"\b(?:pause|hold)\b", re.I)),
    ("stop", re.compile(r"\b(?:stop|end|turn\s+off)\b", re.I)),
    ("close", re.compile(r"\b(?:close|shut)\b", re.I)),
    ("find", re.compile(r"\b(?:find|search\s+for|locate|look\s+for)\b", re.I)),
    ("minimize", re.compile(r"\bminimi[sz]e\b", re.I)),
    ("maximize", re.compile(r"\bmaximi[sz]e\b", re.I)),
]

ACTION_START_RE = re.compile(
    r"\b(?:and\s+then|then|and)\s+(?=(?:please\s+)?(?:open|launch|start|run|play|pause|stop|close|find|search|minimi[sz]e|maximi[sz]e)\b)",
    re.I,
)
PRONOUN_RE = re.compile(r"\b(it|that|them|those|this|the other one|the other)\b", re.I)
CORRECTION_RE = re.compile(
    r"^\s*(?:no[, ]+)?(?:actually[, ]+)?(?:i\s+meant|i\s+mean|meant|rather|instead)\s+(.+?)\s*[.!?]*$",
    re.I,
)


class FrameParser:
    def parse(self, text: str, mentions: list[dict] | None = None) -> dict:
        raw = str(text or "").strip()
        lowered = raw.casefold().replace("’", "'")
        mentions = mentions or []

        negated = bool(NEGATION_RE.search(lowered))
        action, action_match = self._find_action(lowered)
        starts_as_question = bool(QUESTION_RE.match(lowered))
        should_question = bool(re.match(r"^\s*should\s+(?:i|we)\b", lowered))
        correction = bool(CORRECTION_RE.match(lowered))

        if should_question or (starts_as_question and not re.match(r"^\s*(?:can|could|would|will)\s+you\b", lowered)):
            speech_act = "question"
        elif starts_as_question or (action and re.match(r"^\s*(?:please|kindly)\b", lowered)):
            speech_act = "request"
        elif correction:
            speech_act = "correction"
        elif action and re.match(r"^\s*(?:i want|i would like|i'd like|let's|we should|i need)\b", lowered):
            speech_act = "intention"
        elif action:
            speech_act = "command"
        else:
            speech_act = "statement"

        if PAST_RE.search(lowered):
            tense = "past"
        elif FUTURE_RE.search(lowered):
            tense = "future"
        else:
            tense = "present"

        target = self._target_for_action(action_match, mentions) if action_match else None
        actions = self._extract_actions(lowered, mentions)
        has_reference = bool(PRONOUN_RE.search(lowered))

        return {
            "text": raw,
            "speech_act": speech_act,
            "action": action,
            "target": target,
            "entities": [
                {"id": item["id"], "label": item["label"], "type": item["type"]}
                for item in mentions
            ],
            "negated": negated,
            "tense": tense,
            "is_question": speech_act == "question",
            "is_actionable": bool(action and not negated and tense != "past" and speech_act in {"command", "request"}),
            "has_reference": has_reference,
            "actions": actions,
            "is_multi_action": len(actions) > 1,
            "correction_text": (CORRECTION_RE.match(lowered).group(1) if correction else None),
        }

    @staticmethod
    def _find_action(text: str):
        for candidate, pattern in ACTION_PATTERNS:
            match = pattern.search(text)
            if match:
                return candidate, match
        return None, None

    @staticmethod
    def _target_for_action(action_match, mentions):
        if not action_match:
            return None
        later_mentions = [m for m in mentions if m["span"][0] >= action_match.end()]
        if later_mentions:
            return later_mentions[0]["id"]
        tail = action_match.string[action_match.end():].strip(" .,!?:;")
        tail = re.sub(r"^(?:up\s+)?(?:the|my|our|a|an|some|any)\s+", "", tail)
        tail = re.sub(r"\s+up$", "", tail)
        return tail[:80] or None

    def _extract_actions(self, text: str, mentions: list[dict]) -> list[dict]:
        """Split only clear verb-led conjunctions; don't split ordinary noun lists."""
        chunks = ACTION_START_RE.split(text)
        results = []
        for chunk in chunks:
            action, match = self._find_action(chunk)
            if not action or not match:
                continue
            chunk_mentions = []
            for mention in mentions:
                position = chunk.find(mention["matched_text"])
                if position >= 0:
                    local = dict(mention)
                    local["span"] = (position, position + len(mention["matched_text"]))
                    chunk_mentions.append(local)
            target = self._target_for_action(match, chunk_mentions)
            results.append({"action": action, "target": target, "text": chunk.strip()})
        return results
