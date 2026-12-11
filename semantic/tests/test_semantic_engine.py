import unittest

from semantic import SemanticEngine
from semantic.concept_graph import ConceptGraph
from semantic.frame_parser import FrameParser


class ConceptGraphTests(unittest.TestCase):
    def setUp(self):
        self.graph = ConceptGraph()

    def test_recognizes_aliases_as_same_concept(self):
        self.assertEqual(self.graph.find_mentions("Put some tunes on")[0]["id"], "music")
        self.assertEqual(self.graph.find_mentions("I want a song")[0]["id"], "music")

    def test_returns_relationships(self):
        edges = self.graph.related("relaxation")
        self.assertTrue(any(edge["target"] == "music" for edge in edges))


class FrameParserTests(unittest.TestCase):
    def setUp(self):
        self.parser = FrameParser()

    def test_distinguishes_request_from_question(self):
        self.assertEqual(self.parser.parse("Could you open Chrome?")["speech_act"], "request")
        self.assertEqual(self.parser.parse("Should I open Chrome?")["speech_act"], "question")

    def test_negation_prevents_actionability(self):
        frame = self.parser.parse("Don't open Spotify")
        self.assertTrue(frame["negated"])
        self.assertFalse(frame["is_actionable"])

    def test_past_tense_is_not_actionable(self):
        frame = self.parser.parse("I opened Spotify")
        self.assertEqual(frame["tense"], "past")
        self.assertFalse(frame["is_actionable"])

    def test_extracts_action_and_entity(self):
        graph = ConceptGraph()
        mentions = graph.find_mentions("Could you bring up Visual Studio Code?")
        frame = self.parser.parse("Could you bring up Visual Studio Code?", mentions)
        self.assertEqual(frame["action"], "launch")
        self.assertEqual(frame["target"], "vscode")
        self.assertTrue(frame["is_actionable"])


class SemanticEngineTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from semantic.adaptive_learner import AdaptiveLearner
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.engine = SemanticEngine(learner=AdaptiveLearner(Path(self.temp_dir.name) / "learning.json"))

    def test_suggests_only_clear_known_application_launches(self):
        self.assertEqual(self.engine.interpret("Could you get Chrome up?")["suggested_intent"], "app_launch")
        self.assertIsNone(self.engine.interpret("Should I open Chrome?")["suggested_intent"])
        self.assertIsNone(self.engine.interpret("Don't open Chrome")["suggested_intent"])
        self.assertIsNone(self.engine.interpret("I opened Chrome")["suggested_intent"])

    def test_exposes_concepts_and_relationships(self):
        result = self.engine.interpret("Play something relaxing")
        ids = {entity["id"] for entity in result["entities"]}
        self.assertIn("relaxation", ids)
        # The graph exposes an association, but does not silently assume that
        # every request for something relaxing must mean music.
        self.assertTrue(any(edge["target"] == "music" for edge in result["related_concepts"]))


if __name__ == "__main__":
    unittest.main()

class ConversationalSemanticTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from semantic.adaptive_learner import AdaptiveLearner
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.engine = SemanticEngine(learner=AdaptiveLearner(Path(self.temp_dir.name) / "learning.json"))

    def test_resolves_pronoun_to_recent_application(self):
        self.engine.observe_turn("Open Spotify", intent="app_launch", executed=True)
        result = self.engine.interpret("Open it")
        self.assertEqual(result["resolved_reference"]["id"], "spotify")
        self.assertEqual(result["normalized_text"], "Open Spotify")
        self.assertEqual(result["suggested_intent"], "app_launch")

    def test_understands_correction_to_previous_launch(self):
        self.engine.observe_turn("Open Spotify", intent="app_launch", executed=True)
        result = self.engine.interpret("No, I meant Chrome")
        self.assertEqual(result["correction"]["replacement_target"], "chrome")
        self.assertEqual(result["normalized_text"], "open Google Chrome")
        self.assertEqual(result["suggested_intent"], "app_launch")

    def test_splits_clear_multi_action_requests(self):
        result = self.engine.interpret("Open Spotify and then launch Chrome")
        self.assertTrue(result["is_multi_action"])
        self.assertEqual([item["action"] for item in result["actions"]], ["launch", "launch"])
        self.assertEqual([item["target"] for item in result["actions"]], ["spotify", "chrome"])

    def test_does_not_infer_execution_for_question_or_negation(self):
        self.engine.observe_turn("Open Spotify", intent="app_launch", executed=True)
        question = self.engine.interpret("Should I open it?")
        self.assertEqual(question["speech_act"], "question")
        self.assertFalse(question["is_actionable"])
        negated = self.engine.interpret("Don't open it")
        self.assertTrue(negated["negated"])
        self.assertFalse(negated["is_actionable"])

    def test_reference_without_history_stays_unresolved(self):
        result = self.engine.interpret("Open it")
        self.assertIsNone(result["resolved_reference"])
        self.assertIsNone(result["suggested_intent"])

    def test_goal_inference_respects_relationship_direction(self):
        music = self.engine.interpret("Play music")
        self.assertEqual(music["inferred_goals"], [])
        vscode = self.engine.interpret("Visual Studio Code")
        self.assertTrue(any(goal["concept"] == "focus" for goal in vscode["inferred_goals"]))

    def test_other_one_requires_two_distinct_recent_entities(self):
        self.engine.observe_turn("Open Spotify", intent="app_launch", executed=True)
        result = self.engine.interpret("Open the other one")
        self.assertIsNone(result["resolved_reference"])

class AdaptiveLearnerTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from semantic.adaptive_learner import AdaptiveLearner
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.learner = AdaptiveLearner(Path(self.temp_dir.name) / "learning.json")

    def test_learns_repeated_successful_phrase_without_storing_raw_text(self):
        for _ in range(3):
            self.learner.observe("Open my browser", "app_launch", successful=True)
        hint = self.learner.phrase_hint("Open my browser")
        self.assertEqual(hint["intent"], "app_launch")
        self.assertEqual(hint["observations"], 3)
        stored = self.learner.path.read_text(encoding="utf-8")
        self.assertNotIn("Open my browser", stored)

    def test_does_not_learn_failed_or_unconfirmed_turns(self):
        self.learner.observe("Open my browser", "app_launch", successful=False)
        self.assertIsNone(self.learner.phrase_hint("Open my browser"))

    def test_transition_hint_requires_repetition_and_confirmation(self):
        for _ in range(3):
            self.learner.observe("Open editor", "app_launch", successful=True)
            self.learner.observe("Start focus timer", "timer_start", successful=True)
        hint = self.learner.next_action_hint("app_launch")
        self.assertEqual(hint["intent"], "timer_start")
        self.assertTrue(hint["requires_confirmation"])

    def test_reset_erases_learned_patterns(self):
        for _ in range(3):
            self.learner.observe("Open editor", "app_launch", successful=True)
        self.learner.reset()
        self.assertIsNone(self.learner.phrase_hint("Open editor"))
