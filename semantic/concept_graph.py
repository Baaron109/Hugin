"""Small, data-driven concept graph for Hugin's offline semantic layer."""

from __future__ import annotations

import json
import re
from pathlib import Path

DEFAULT_KNOWLEDGE = Path(__file__).parent / "knowledge" / "concepts.json"


class ConceptGraph:
    """Load concepts once and provide efficient, longest-match-first lookup."""

    def __init__(self, knowledge_path: str | Path | None = None):
        self.path = Path(knowledge_path) if knowledge_path else DEFAULT_KNOWLEDGE
        self.concepts: dict[str, dict] = {}
        self.relationships: list[dict] = []
        self._aliases: list[tuple[str, str]] = []
        self._patterns: list[tuple[re.Pattern[str], str]] = []
        self.load()

    def load(self) -> None:
        """Load a valid knowledge document; malformed files yield an empty graph."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            data = {}

        if not isinstance(data, dict):
            data = {}

        raw_concepts = data.get("concepts", [])
        raw_relationships = data.get("relationships", [])
        if not isinstance(raw_concepts, list):
            raw_concepts = []
        if not isinstance(raw_relationships, list):
            raw_relationships = []

        concepts: dict[str, dict] = {}
        for item in raw_concepts:
            if not isinstance(item, dict):
                continue
            concept_id = item.get("id")
            label = item.get("label")
            if isinstance(concept_id, str) and concept_id.strip() and isinstance(label, str) and label.strip():
                concepts[concept_id] = item

        self.concepts = concepts
        self.relationships = [
            item
            for item in raw_relationships
            if isinstance(item, dict)
            and isinstance(item.get("source"), str)
            and item["source"].strip()
            and isinstance(item.get("target"), str)
            and item["target"].strip()
            and isinstance(item.get("relation"), str)
            and item["relation"].strip()
        ]

        aliases: set[tuple[str, str]] = set()
        for concept_id, item in self.concepts.items():
            raw_aliases = item.get("aliases", [])
            if not isinstance(raw_aliases, list):
                raw_aliases = []
            for alias in (item["label"], *raw_aliases):
                if isinstance(alias, str):
                    normalized = self.normalize(alias)
                    if normalized:
                        aliases.add((normalized, concept_id))

        self._aliases = sorted(aliases, key=lambda pair: len(pair[0]), reverse=True)
        self._patterns = [
            (re.compile(rf"(?<!\w){re.escape(alias)}(?!\w)"), concept_id)
            for alias, concept_id in self._aliases
        ]

    @staticmethod
    def normalize(text: str) -> str:
        return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", str(text).casefold())).strip()

    def find_mentions(self, text: str) -> list[dict]:
        """Return longest non-overlapping known concept mentions in source order."""
        normalized = self.normalize(text)
        found = []
        occupied: list[tuple[int, int]] = []

        for pattern, concept_id in self._patterns:
            for match in pattern.finditer(normalized):
                start, end = match.span()
                if any(start < occupied_end and end > occupied_start for occupied_start, occupied_end in occupied):
                    continue
                occupied.append((start, end))
                concept = self.concepts[concept_id]
                found.append(
                    {
                        "id": concept_id,
                        "label": concept["label"],
                        "type": concept.get("type", "concept"),
                        "matched_text": match.group(0),
                        "span": (start, end),
                    }
                )

        return sorted(found, key=lambda item: item["span"][0])

    def related(self, concept_id: str, relation: str | None = None) -> list[dict]:
        """Return a copy of relationships connected to a concept."""
        return [
            dict(edge)
            for edge in self.relationships
            if (edge["source"] == concept_id or edge["target"] == concept_id)
            and (relation is None or edge["relation"] == relation)
        ]
