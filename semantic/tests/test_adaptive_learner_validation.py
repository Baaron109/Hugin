import json
import tempfile
import unittest
from pathlib import Path

from semantic.adaptive_learner import AdaptiveLearner


class AdaptiveLearnerValidationTests(unittest.TestCase):
    def test_non_object_json_is_treated_as_empty_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "learning.json"
            path.write_text(json.dumps(["not", "an", "object"]), encoding="utf-8")

            learner = AdaptiveLearner(path)

            self.assertEqual(learner.stats(), {"phrase_patterns": 0, "intent_transitions": 0})

    def test_invalid_entries_are_ignored_and_counts_are_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "learning.json"
            fingerprint = "a" * 64
            path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "phrases": {
                            fingerprint: {"launch": 20_000, "invalid": -1, "bool": True},
                            "not-a-fingerprint": {"launch": 3},
                        },
                        "transitions": {},
                    }
                ),
                encoding="utf-8",
            )

            learner = AdaptiveLearner(path)

            self.assertEqual(learner._phrases, {fingerprint: {"launch": 10_000}})


if __name__ == "__main__":
    unittest.main()
