import json
import tempfile
import unittest
from pathlib import Path

from semantic.concept_graph import ConceptGraph


class ConceptGraphValidationTests(unittest.TestCase):
    def test_invalid_json_produces_an_empty_graph(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "concepts.json"
            path.write_text("{broken", encoding="utf-8")

            graph = ConceptGraph(path)

            self.assertEqual(graph.concepts, {})
            self.assertEqual(graph.find_mentions("open Chrome"), [])

    def test_invalid_entries_are_ignored_and_relationships_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "concepts.json"
            path.write_text(
                json.dumps(
                    {
                        "concepts": [
                            {"id": "browser", "label": "Browser", "aliases": ["web browser", 4]},
                            {"id": "invalid", "label": 7},
                            None,
                        ],
                        "relationships": [
                            {"source": "browser", "target": "missing", "relation": "related"},
                            {"source": "browser", "target": "browser", "relation": "related"},
                        ],
                    }
                ),
                encoding="utf-8",
            )

            graph = ConceptGraph(path)

            self.assertEqual(len(graph.concepts), 1)
            self.assertEqual(len(graph.relationships), 2)
            self.assertEqual(graph.find_mentions("open the web browser")[0]["id"], "browser")


if __name__ == "__main__":
    unittest.main()
