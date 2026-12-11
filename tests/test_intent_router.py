"""Regression tests for the rule-based intent router."""

import inspect
import re
import unittest

from intent_router import (
    IntentRouter,
    _correct_segment,
    _looks_like_calculation,
    correct_typos,
)


class IntentRouterTests(unittest.TestCase):
    def setUp(self):
        self.router = IntentRouter({
            "is_observer_update_request": lambda message: False,
            "observer_reference_re": re.compile(r"\bobserver\b", re.I),
            "is_name_update_request": lambda message: False,
            "name_reference_re": re.compile(r"\b(?:my name|your name)\b", re.I),
        })

    def classify(self, message, context=None, has_active_riddle=False):
        return self.router.classify(message, context or {}, has_active_riddle)

    def test_public_classification_signature_is_unchanged(self):
        self.assertEqual(
            list(inspect.signature(IntentRouter.classify).parameters),
            ["self", "message", "context", "has_active_riddle"],
        )

    def test_priority_routes(self):
        cases = {
            "minimize all windows": ("window_minimize_all", True, "windows"),
            "show open windows": ("window_list", True, "windows"),
            "find my documents folder": ("folder_search", True, "files"),
            "2 + 2": ("calculator", True, "math"),
            "min(3, 4)": ("calculator", True, "math"),
            "correct memory that I like tea": ("memory_correct", True, "memory"),
            "remember that the sky is blue": ("memory_remember_fact", True, "memory"),
            "what do you remember about me": ("memory_query", True, "memory"),
            "forget about the old address": ("memory_forget", True, "memory"),
            "what is my location": ("location_query", True, "location"),
            "remember my location is Limassol": ("location_update", True, "location"),
            "I love jazz": ("preferences_update", True, "preferences"),
            "open calculator": ("app_launch", True, "apps"),
        }
        for message, expected in cases.items():
            with self.subTest(message=message):
                self.assertEqual(self.classify(message), expected)


    def test_identity_helper_routes_and_precedence(self):
        router = IntentRouter({
            "is_observer_update_request": lambda message: "update observer" in message.casefold(),
            "observer_reference_re": re.compile(r"\bobserver\b", re.I),
            "is_name_update_request": lambda message: "call me" in message.casefold(),
            "name_reference_re": re.compile(r"\b(?:my name|your name)\b", re.I),
        })
        self.assertEqual(router.classify("update observer", {}), ("observer_update", True, "identity"))
        self.assertEqual(router.classify("clear observer", {}), ("observer_clear", True, "identity"))
        self.assertEqual(router.classify("call me Sam", {}), ("name_update", True, "identity"))
        self.assertEqual(router.classify("what is my name", {}), ("name_query", True, "identity"))
        self.assertEqual(router.classify("forget my name", {}), ("name_clear", True, "identity"))

    def test_file_and_app_guards_remain_intact(self):
        self.assertEqual(self.classify('summarize "report.pdf"'), ("file_summary", True, "files"))
        self.assertEqual(self.classify("find report.pdf"), ("file_search", True, "files"))
        self.assertNotEqual(self.classify("start talking")[0], "app_launch")
        self.assertNotEqual(self.classify("open up")[0], "app_launch")

    def test_preference_guard_does_not_capture_conversation(self):
        self.assertEqual(self.classify("I love jazz"), ("preferences_update", True, "preferences"))
        self.assertNotEqual(self.classify("I am talking to you")[0], "preferences_update")

    def test_active_riddle_routes(self):
        cases = {
            "hint please": ("riddle_hint", True, "riddle"),
            "I give up": ("riddle_reveal", True, "riddle"),
            "the answer is 42": ("riddle_answer", True, "riddle"),
        }
        for message, expected in cases.items():
            with self.subTest(message=message):
                self.assertEqual(self.classify(message, has_active_riddle=True), expected)

    def test_active_riddle_does_not_capture_greetings_or_goodbyes(self):
        self.assertEqual(self.classify("hello", has_active_riddle=True), ("chat_greeting", False, None))
        self.assertEqual(self.classify("bye", has_active_riddle=True), ("chat_goodbye", False, None))

    def test_contextual_followups_preserve_current_topic(self):
        self.assertEqual(
            self.classify("tomorrow", {"current_topic": "weather"}),
            ("weather", True, "weather"),
        )
        self.assertEqual(
            self.classify("another one", {"current_topic": "joke"}),
            ("joke", True, "joke"),
        )
        self.assertEqual(
            self.classify("something else", {"current_topic": "music"}),
            ("music", True, "music"),
        )

    def test_conversational_routes_precede_broad_intents(self):
        cases = {
            "hello": ("chat_greeting", False, None),
            "bye": ("chat_goodbye", False, None),
            "thanks": ("chat_ack", False, None),
            "I'm bored": ("chat_smalltalk", False, "smalltalk"),
        }
        for message, expected in cases.items():
            with self.subTest(message=message):
                self.assertEqual(self.classify(message), expected)

    def test_functional_keyword_routes(self):
        cases = {
            "morning briefing": ("morning", True, "briefing"),
            "weather": ("weather", True, "weather"),
            "latest headlines": ("news", True, "news"),
            "tell me a joke": ("joke", True, "joke"),
            "give me a riddle": ("riddle", True, "riddle"),
            "tell me an interesting fact": ("fact", True, "fact"),
            "recommend a book": ("books", True, "books"),
            "recommend music": ("music", True, "music"),
        }
        for message, expected in cases.items():
            with self.subTest(message=message):
                self.assertEqual(self.classify(message), expected)

    def test_encyclopedic_and_followup_fallbacks(self):
        self.assertEqual(
            self.classify("what is photosynthesis"),
            ("wikipedia", True, "is photosynthesis"),
        )
        self.assertEqual(
            self.classify("I think so", {"last_bot_question": "What do you think?", "current_topic": "fact"}),
            ("chat_followup_reply", False, "fact"),
        )
        self.assertEqual(self.classify("gibberish xyz"), (None, False, None))

    def test_calculation_recognition_cases(self):
        for expression in ("2 + 2", "min(3, 4)", "sqrt(16)", "square root of 9", "sin of 30", "calculate nonsense"):
            with self.subTest(expression=expression):
                self.assertTrue(_looks_like_calculation(expression))
        for expression in ("", "hello there", "the weather is sunny", "minimize all windows"):
            with self.subTest(expression=expression):
                self.assertFalse(_looks_like_calculation(expression))

    def test_calculation_priority_beats_other_matching_rules(self):
        self.assertEqual(self.classify("max(3, 4)"), ("calculator", True, "math"))

    def test_typo_correction_preserves_vocabulary_and_existing_exclusions(self):
        self.assertEqual(_correct_segment("weather"), "weather")
        self.assertEqual(correct_typos("open calculatr"), "open calculator")
        self.assertEqual(correct_typos(r"C:\Users\Sam\Documents\weathr.txt"), r"C:\Users\Sam\Documents\weathr.txt")
        self.assertEqual(correct_typos("2 + 2"), "2 + 2")


if __name__ == "__main__":
    unittest.main()
