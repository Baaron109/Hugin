import json
import tempfile
import threading
import unittest
from pathlib import Path

from memory_manager import MemoryManager


class MemoryManagerValidationTests(unittest.TestCase):
    def test_invalid_numeric_state_is_recovered(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory)
            (data_dir / "creature_state.json").write_text(
                json.dumps(
                    {
                        "mood": "Curious",
                        "mood_intensity": "not-a-number",
                        "turns_since_mood_shift": None,
                    }
                ),
                encoding="utf-8",
            )

            manager = MemoryManager(data_dir, threading.RLock())

            self.assertEqual(manager.state["mood"], "Curious")
            self.assertEqual(manager.state["mood_intensity"], 0)
            self.assertEqual(manager.state["turns_since_mood_shift"], 0)
            self.assertIsInstance(json.loads((data_dir / "creature_state.json").read_text()), dict)


if __name__ == "__main__":
    unittest.main()
