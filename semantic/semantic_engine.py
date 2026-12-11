"""Offline semantic interpretation plus lightweight conversational state."""

from __future__ import annotations

import re
from collections import deque

from .adaptive_learner import AdaptiveLearner
from .concept_graph import ConceptGraph
from .frame_parser import CORRECTION_RE, FrameParser, PRONOUN_RE


class SemanticEngine:
    """Combines linguistic frames, concept relationships and recent context.

    State is session-local and intentionally small. It stores only recent semantic
    entities/actions, not full desktop telemetry or long-term personal data.
    """

    def __init__(self, graph: ConceptGraph | None = None, parser: FrameParser | None = None, learner: AdaptiveLearner | None = None):
        self.graph = graph or ConceptGraph()
        self.parser = parser or FrameParser()
        self.learner = learner or AdaptiveLearner()
        self._recent_entities: deque[dict] = deque(maxlen=12)
        self._last_action: dict | None = None
        self._last_topic: str | None = None

    def interpret(self, text: str, context: dict | None = None) -> dict:
        context = context if isinstance(context, dict) else {}
        mentions = self.graph.find_mentions(text)
        frame = self.parser.parse(text, mentions)
        frame["related_concepts"] = self._related_concepts(mentions)
        frame["context"] = self._context_hint(text, context)
        frame["resolved_reference"] = None
        frame["normalized_text"] = text
        frame["correction"] = self._resolve_correction(text)

        if frame["correction"]:
            previous = self._last_action or {}
            if previous.get("action") == "launch":
                frame["normalized_text"] = f"open {frame['correction']['replacement_label']}"
                corrected_mentions = self.graph.find_mentions(frame["normalized_text"])
                corrected = self.parser.parse(frame["normalized_text"], corrected_mentions)
                for key in ("action", "target", "speech_act", "negated", "tense", "is_question", "is_actionable", "actions", "is_multi_action"):
                    frame[key] = corrected[key]
                frame["entities"] = corrected["entities"]

        if frame["has_reference"]:
            resolved = self._resolve_reference(text, mentions)
            if resolved:
                frame["resolved_reference"] = resolved
                frame["target"] = resolved["id"]
                frame["normalized_text"] = self._substitute_reference(text, resolved["label"])
                # If the user says only "the other one" / "that one", carry
                # forward the last explicit action but never invent a new one.
                if not frame["action"] and self._last_action and self._last_action.get("action"):
                    verb = self._last_action["action"]
                    verb_text = {"launch": "open", "play": "play", "pause": "pause", "stop": "stop", "close": "close", "find": "find"}.get(verb)
                    if verb_text:
                        frame["normalized_text"] = f"{verb_text} {resolved['label']}"
                # Re-parse after substituting the referent so downstream routing
                # sees an ordinary explicit command rather than a pronoun.
                normalized_mentions = self.graph.find_mentions(frame["normalized_text"])
                reparsed = self.parser.parse(frame["normalized_text"], normalized_mentions)
                for key in ("action", "target", "speech_act", "negated", "tense", "is_question", "is_actionable", "actions", "is_multi_action", "entities"):
                    frame[key] = reparsed[key]

        frame["suggested_intent"] = self._suggest_intent(frame)
        frame["inferred_goals"] = self._infer_goals(frame)
        frame["learned_phrase_hint"] = self.learner.phrase_hint(text)
        frame["next_action_hint"] = self.learner.next_action_hint(context.get("last_command_executed"))
        return frame

    def observe_turn(self, text: str, intent: str | None = None, executed: bool = False) -> None:
        """Update short-lived semantic context after a completed conversation turn."""
        mentions = self.graph.find_mentions(text)
        for mention in mentions:
            self._recent_entities.append({
                "id": mention["id"],
                "label": mention["label"],
                "type": mention.get("type", "concept"),
            })
        action, _ = self.parser._find_action(text.casefold())
        if action and executed:
            previous_target = self._last_action.get("target") if self._last_action else None
            self._last_action = {
                "action": action,
                "target": mentions[-1]["id"] if mentions else previous_target,
                "intent": intent,
                "executed": bool(executed),
            }
        if mentions:
            self._last_topic = mentions[-1]["id"]
        self.learner.observe(text, intent, successful=executed)

    def reset_context(self) -> None:
        self._recent_entities.clear()
        self._last_action = None
        self._last_topic = None

    def _resolve_reference(self, text: str, current_mentions: list[dict]) -> dict | None:
        lowered = text.casefold()
        if not PRONOUN_RE.search(lowered):
            return None
        current_ids = {item["id"] for item in current_mentions}
        candidates = [item for item in reversed(self._recent_entities) if item["id"] not in current_ids]
        if not candidates:
            candidates = list(reversed(self._recent_entities))
        if not candidates:
            return None

        # "the other one" selects a distinct previously mentioned entity when possible.
        if re.search(r"\b(?:the other one|the other)\b", lowered):
            unique = []
            seen = set()
            for item in reversed(self._recent_entities):
                if item["id"] not in seen:
                    seen.add(item["id"])
                    unique.append(item)
            if len(unique) >= 2:
                return unique[1]
            return None
        return candidates[0]

    @staticmethod
    def _substitute_reference(text: str, label: str) -> str:
        return re.sub(r"\b(?:the other one|the other|it|that|them|those|this)\b", label, text, count=1, flags=re.I)

    def _resolve_correction(self, text: str) -> dict | None:
        match = CORRECTION_RE.match(text)
        if not match or not self._recent_entities:
            return None
        replacement_mentions = self.graph.find_mentions(match.group(1))
        if not replacement_mentions:
            return None
        previous = self._last_action or {}
        return {
            "previous_target": previous.get("target"),
            "replacement_target": replacement_mentions[-1]["id"],
            "replacement_label": replacement_mentions[-1]["label"],
            "previous_intent": previous.get("intent"),
        }

    def _related_concepts(self, mentions: list[dict]) -> list[dict]:
        seen = set()
        related = []
        for mention in mentions:
            for edge in self.graph.related(mention["id"]):
                key = (edge["source"], edge["relation"], edge["target"])
                if key not in seen:
                    seen.add(key)
                    related.append(edge)
        return related

    def _context_hint(self, text: str, context: dict) -> dict:
        if not isinstance(context, dict):
            context = {}
        has_reference = bool(PRONOUN_RE.search(text))
        return {
            "possible_reference": has_reference,
            "current_topic": context.get("current_topic") or self._last_topic,
            "last_command_executed": context.get("last_command_executed"),
            "last_semantic_action": dict(self._last_action) if self._last_action else None,
        }

    @staticmethod
    def _suggest_intent(frame: dict) -> str | None:
        if not frame["is_actionable"]:
            return None
        if frame["action"] == "launch" and any(
            entity["type"] in {"application", "browser"} for entity in frame["entities"]
        ):
            return "app_launch"
        return None

    def _infer_goals(self, frame: dict) -> list[dict]:
        """Return suggestions, never execute an inferred goal automatically."""
        ids = {entity["id"] for entity in frame["entities"]}
        goals = []
        for concept_id in ids:
            for edge in self.graph.related(concept_id):
                # Goal inference follows the authored direction only. An edge
                # such as relaxation -> music must not imply that every mention
                # of music means the user wants relaxation.
                if edge["source"] == concept_id and edge["relation"] in {"may_be_supported_by", "may_use", "supports"}:
                    goals.append({
                        "concept": edge["target"],
                        "reason": edge["relation"],
                        "source_concept": concept_id,
                    })
        # Deduplicate while preserving graph order.
        unique = []
        seen = set()
        for goal in goals:
            key = (goal["concept"], goal["source_concept"])
            if key not in seen:
                seen.add(key)
                unique.append(goal)
        return unique
