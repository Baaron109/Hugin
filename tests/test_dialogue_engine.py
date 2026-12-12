import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import dialogue_engine
from dialogue_engine import DialogueEngine
from memory_manager import MemoryManager


class DialogueEngineTestCase(unittest.TestCase):
    """Shared fixture: a real MemoryManager in a temp dir and deterministic randomness."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.mem = MemoryManager(Path(directory.name), threading.RLock())
        self.engine = DialogueEngine(self.mem)

        # random.choice -> first option; random.random -> 0.5 (no quirk, no honorific swap)
        choice_patch = patch.object(dialogue_engine.random, "choice", side_effect=lambda seq: seq[0])
        random_patch = patch.object(dialogue_engine.random, "random", return_value=0.5)
        self.choice = choice_patch.start()
        self.random = random_patch.start()
        self.addCleanup(choice_patch.stop)
        self.addCleanup(random_patch.stop)

    def set_mood(self, mood: str) -> None:
        self.mem.state["mood"] = mood

    def offered(self) -> list:
        """Options handed to the most recent random.choice call."""
        return list(self.choice.call_args.args[0])


class UpdateMoodAfterTurnTests(DialogueEngineTestCase):
    LONG_MSG = "please go ahead and do that for me"

    def snapshot(self):
        state = self.mem.state
        return state["mood"], state["mood_intensity"], state["turns_since_mood_shift"]

    def test_event_intents_shift_to_their_mood(self):
        cases = {
            "Curious": ("wikipedia", "fact", "riddle", "chat_smalltalk", "dictionary", "translation"),
            "Pleased": ("chat_ack", "joke", "name_update", "preferences_update", "memory_remember_fact"),
            "Focused": (
                "calculator", "file_search", "folder_search", "folder_organize", "app_launch",
                "file_summary", "duplicate_search", "productivity", "conversion",
            ),
        }
        for mood, intents in cases.items():
            for intent in intents:
                with self.subTest(intent=intent):
                    self.set_mood("Calm")
                    self.mem.state["mood_intensity"] = 0
                    self.engine.update_mood_after_turn(intent, self.LONG_MSG)
                    self.assertEqual(self.snapshot(), (mood, 1, 0))

    def test_pleased_intents_need_a_successful_command(self):
        for intent in ("chat_ack", "joke", "name_update", "preferences_update", "memory_remember_fact"):
            with self.subTest(intent=intent):
                self.set_mood("Calm")
                self.mem.state["turns_since_mood_shift"] = 0
                self.engine.update_mood_after_turn(intent, self.LONG_MSG, command_succeeded=False)
                self.assertEqual(self.snapshot(), ("Calm", 0, 1))

    def test_curious_and_focused_do_not_depend_on_success(self):
        self.engine.update_mood_after_turn("wikipedia", self.LONG_MSG, command_succeeded=False)
        self.assertEqual(self.mem.state["mood"], "Curious")
        self.engine.update_mood_after_turn("calculator", self.LONG_MSG, command_succeeded=False)
        self.assertEqual(self.mem.state["mood"], "Focused")

    def test_repeating_the_same_mood_raises_intensity_up_to_three(self):
        for _ in range(5):
            self.engine.update_mood_after_turn("wikipedia", self.LONG_MSG)
        self.assertEqual(self.snapshot(), ("Curious", 3, 0))

    def test_short_message_without_intent_goes_quiet(self):
        self.engine.update_mood_after_turn(None, "ok")
        self.assertEqual(self.snapshot(), ("Quiet", 1, 0))

    def test_short_failed_chat_ack_goes_quiet_but_successful_one_is_pleased(self):
        self.engine.update_mood_after_turn("chat_ack", "ok", command_succeeded=False)
        self.assertEqual(self.mem.state["mood"], "Quiet")
        self.set_mood("Calm")
        self.engine.update_mood_after_turn("chat_ack", "ok", command_succeeded=True)
        self.assertEqual(self.mem.state["mood"], "Pleased")

    def test_quiet_needs_two_words_or_fewer_and_a_quiet_intent(self):
        self.engine.update_mood_after_turn(None, "one two three")
        self.assertEqual(self.mem.state["mood"], "Calm")
        self.engine.update_mood_after_turn("weather", "hi there")
        self.assertEqual(self.mem.state["mood"], "Calm")
        self.engine.update_mood_after_turn(None, "hi there")
        self.assertEqual(self.mem.state["mood"], "Quiet")

    def test_neutral_turns_decay_toward_baseline_after_three_turns(self):
        self.set_mood("Curious")
        self.mem.state["mood_intensity"] = 2
        expected = [
            ("Curious", 2, 1),
            ("Curious", 2, 2),
            ("Curious", 1, 3),
            ("Calm", 0, 0),
        ]
        for step in expected:
            self.engine.update_mood_after_turn("weather", self.LONG_MSG)
            self.assertEqual(self.snapshot(), step)

    def test_no_decay_when_already_at_baseline(self):
        self.mem.state["mood_intensity"] = 2
        for turn in (1, 2, 3, 4):
            self.engine.update_mood_after_turn("weather", self.LONG_MSG)
            self.assertEqual(self.snapshot(), ("Calm", 2, turn))

    def test_custom_baseline_is_respected(self):
        self.mem.state["personality"]["baseline_mood"] = "Quiet"
        self.set_mood("Quiet")
        self.mem.state["mood_intensity"] = 1
        for _ in range(4):
            self.engine.update_mood_after_turn("weather", self.LONG_MSG)
        self.assertEqual(self.snapshot(), ("Quiet", 1, 4))

    def test_state_is_saved_exactly_once_per_turn(self):
        with patch.object(self.mem, "save_state") as save_state:
            self.engine.update_mood_after_turn("wikipedia", self.LONG_MSG)  # event path
            self.assertEqual(save_state.call_count, 1)
            save_state.reset_mock()
            self.engine.update_mood_after_turn("weather", self.LONG_MSG)  # decay path
            self.assertEqual(save_state.call_count, 1)


class HandleGreetingTests(DialogueEngineTestCase):
    def set_name(self, name: str) -> None:
        self.mem.memory["user_profile"]["preferred_name"] = name

    def at_hour(self, hour: int):
        patcher = patch.object(dialogue_engine, "datetime")
        mocked = patcher.start()
        mocked.now.return_value.hour = hour
        self.addCleanup(patcher.stop)

    def test_returning_after_long_absence(self):
        self.set_name("Sam")
        with patch.object(self.mem, "get_seconds_since_last_interaction", return_value=14401), \
             patch.object(self.mem, "get_callback_candidate", return_value=None):
            reply = self.engine.handle_greeting("hello")
        self.assertEqual(reply, "Welcome back, Sam! It's been a little while.")
        self.assertEqual(self.offered(), [
            "Welcome back, Sam! It's been a little while.",
            "Good to see you again, Sam! I was just resting quietly.",
            "Hey there, Sam — nice to have you back.",
        ])

    def test_returning_greeting_mentions_callback_unless_quiet(self):
        callback = {"label": "astronomy"}
        with patch.object(self.mem, "get_seconds_since_last_interaction", return_value=20000), \
             patch.object(self.mem, "get_callback_candidate", return_value=callback):
            reply = self.engine.handle_greeting("hello")
            self.set_mood("Quiet")
            quiet_reply = self.engine.handle_greeting("hello")
        self.assertEqual(
            reply,
            "Welcome back! It's been a little while."
            " Earlier we touched on astronomy — how have things been since?",
        )
        self.assertEqual(quiet_reply, "Welcome back! It's been a little while.")

    def test_returning_greeting_never_gets_a_quirk(self):
        self.random.return_value = 0.0
        with patch.object(self.mem, "get_seconds_since_last_interaction", return_value=20000), \
             patch.object(self.mem, "get_callback_candidate", return_value=None):
            reply = self.engine.handle_greeting("hello")
        self.assertNotIn("*", reply)

    def test_gap_boundary_and_unknown_gap_are_not_returning(self):
        self.at_hour(9)
        for gap in (14400, 10, None):
            with self.subTest(gap=gap), \
                 patch.object(self.mem, "get_seconds_since_last_interaction", return_value=gap):
                self.assertEqual(self.engine.handle_greeting("hello"), "Hello! Good morning.")

    def test_time_specific_greetings_override_mood(self):
        cases = (
            ("good morning", [
                "Good morning! Ready for the day?",
                "Morning! Hope you slept well.",
                "Good morning. Would you like your daily briefing or just a quiet chat?",
            ]),
            ("GOOD AFTERNOON", [
                "Good afternoon! How is your day treating you?",
                "Afternoon! What's on your mind?",
            ]),
            ("good evening", [
                "Good evening! Winding down for the day?",
                "Evening! How did today go?",
            ]),
        )
        self.set_mood("Quiet")
        for message, options in cases:
            with self.subTest(message=message):
                reply = self.engine.handle_greeting(message)
                self.assertEqual(self.offered(), options)
                self.assertEqual(reply, options[0])

    def test_time_specific_greeting_uses_address(self):
        self.set_name("Sam")
        self.assertEqual(self.engine.handle_greeting("good evening"), "Good evening, Sam! Winding down for the day?")

    def test_earlier_time_keyword_wins(self):
        reply = self.engine.handle_greeting("good evening or morning")
        self.assertEqual(reply, "Good morning! Ready for the day?")

    def test_mood_specific_default_greetings(self):
        self.at_hour(9)
        cases = {
            "Quiet": ["Hey.", "Hi."],
            "Focused": ["Hello. What can I help you with?", "Hey — ready when you are."],
            "Curious": ["Hey! What are we exploring today?", "Hello! Have you come across anything interesting today?"],
            "Pleased": ["Hey! Great to hear from you.", "Hello! Always happy to chat."],
            "Calm": ["Hello! Good morning.", "Hey there! How's it going?", "Hi! What's on your mind?"],
        }
        for mood, options in cases.items():
            with self.subTest(mood=mood):
                self.set_mood(mood)
                reply = self.engine.handle_greeting("hello")
                self.assertEqual(self.offered(), options)
                self.assertEqual(reply, options[0])

    def test_unknown_mood_falls_back_to_calm_greetings(self):
        self.at_hour(9)
        self.set_mood("Mysterious")
        self.assertEqual(self.engine.handle_greeting("hello"), "Hello! Good morning.")

    def test_calm_time_hint_follows_the_hour(self):
        for hour, hint in ((0, "morning"), (11, "morning"), (12, "afternoon"), (17, "afternoon"), (18, "evening"), (23, "evening")):
            with self.subTest(hour=hour):
                patcher = patch.object(dialogue_engine, "datetime")
                mocked = patcher.start()
                mocked.now.return_value.hour = hour
                try:
                    self.assertEqual(self.engine.handle_greeting("hello"), f"Hello! Good {hint}.")
                finally:
                    patcher.stop()

    def test_quirk_is_appended_unless_quiet_or_focused(self):
        self.at_hour(9)
        self.random.return_value = 0.0
        quirk = self.mem.state["personality"]["quirks"][0]
        for mood in ("Calm", "Curious", "Pleased"):
            with self.subTest(mood=mood):
                self.set_mood(mood)
                self.assertTrue(self.engine.handle_greeting("hello").endswith(f" *{quirk}*"))
        for mood in ("Quiet", "Focused"):
            with self.subTest(mood=mood):
                self.set_mood(mood)
                self.assertNotIn("*", self.engine.handle_greeting("hello"))

    def test_quirk_is_appended_to_time_specific_greetings_too(self):
        self.random.return_value = 0.0
        quirk = self.mem.state["personality"]["quirks"][0]
        self.assertEqual(
            self.engine.handle_greeting("good morning"),
            f"Good morning! Ready for the day? *{quirk}*",
        )


class WrapCommandResponseTests(DialogueEngineTestCase):
    def wrap(self, intent, raw, message="msg", mood="Calm"):
        self.set_mood(mood)
        return self.engine.wrap_command_response(intent, raw, message)

    def test_empty_result_is_returned_untouched(self):
        self.assertEqual(self.wrap("app_launch", ""), "")
        self.assertIsNone(self.wrap("app_launch", None))

    def test_unknown_or_missing_intent_is_returned_untouched(self):
        self.assertEqual(self.wrap("window_list", "some result"), "some result")
        self.assertEqual(self.wrap(None, "some result"), "some result")
        self.choice.assert_not_called()

    def test_app_launch_phrasing_by_mood(self):
        self.assertEqual(self.wrap("app_launch", "Opening Notepad!", mood="Quiet"), "Opening Notepad.")
        self.assertEqual(self.wrap("app_launch", "Opening Notepad!", mood="Focused"), "Launching Notepad now.")
        for mood in ("Calm", "Curious", "Pleased"):
            with self.subTest(mood=mood):
                self.assertEqual(self.wrap("app_launch", "Opening Notepad!", mood=mood), "Alright, I'll open Notepad for you.")
                self.assertEqual(self.offered(), [
                    "Alright, I'll open Notepad for you.",
                    "Sure thing — launching Notepad now.",
                    "On it! Opening Notepad for you.",
                ])

    def test_app_launch_strips_only_trailing_exclamations(self):
        self.assertEqual(self.wrap("app_launch", "Opening My App!!", mood="Quiet"), "Opening My App.")
        self.assertEqual(self.wrap("app_launch", "Opening a!b", mood="Quiet"), "Opening a!b.")

    def test_app_launch_not_found_adds_hint_in_every_mood(self):
        for mood in ("Quiet", "Focused", "Calm"):
            with self.subTest(mood=mood):
                self.assertEqual(
                    self.wrap("app_launch", "I couldn't find Foo.", mood=mood),
                    "I couldn't find Foo. Make sure the app is installed or try giving me the exact folder or file path.",
                )

    def test_app_launch_other_results_pass_through(self):
        self.assertEqual(self.wrap("app_launch", "Launch failed."), "Launch failed.")

    def test_productivity_confirmations_get_a_light_prefix(self):
        for raw in ("Okay, noted.", "Timer set for 5 minutes.", "Alarm set", "Added milk", "Noted.", "Checked off milk", "Pomodoro started"):
            with self.subTest(raw=raw):
                self.assertEqual(self.wrap("productivity", raw), raw)
                self.assertEqual(self.offered(), ["", "", "Got it! ", "Done! ", "Sure thing. "])
        self.choice.side_effect = lambda seq: seq[-1]
        self.assertEqual(self.wrap("productivity", "Timer set"), "Sure thing. Timer set")

    def test_productivity_passthrough_cases(self):
        self.choice.side_effect = lambda seq: seq[-1]
        self.assertEqual(self.wrap("productivity", "Timer set", mood="Quiet"), "Timer set")
        self.assertEqual(self.wrap("productivity", "Timer set", mood="Focused"), "Timer set")
        self.assertEqual(self.wrap("productivity", "Added milk\nand eggs"), "Added milk\nand eggs")
        self.assertEqual(self.wrap("productivity", "Your reminders: none"), "Your reminders: none")
        self.choice.assert_not_called()

    def test_calculator_phrasing(self):
        self.assertEqual(self.wrap("calculator", "42", mood="Quiet"), "It's 42.")
        self.assertEqual(self.wrap("calculator", "42", mood="Focused"), "Result: 42.")
        self.assertEqual(self.wrap("calculator", "42"), "That works out to 42.")
        self.assertEqual(self.offered(), [
            "That works out to 42.",
            "The answer is 42.",
            "Let's see — that equals 42.",
        ])

    def test_calculator_parse_failure_message_ignores_mood(self):
        expected = "I couldn't quite parse that math expression. Try something like 'calculate 24 * 7' or '120 divided by 4'."
        for mood in ("Quiet", "Focused", "Calm"):
            with self.subTest(mood=mood):
                self.assertEqual(self.wrap("calculator", "I couldn't calculate that.", mood=mood), expected)

    def test_weather_followup_for_chatty_moods(self):
        for mood in ("Curious", "Calm", "Pleased"):
            with self.subTest(mood=mood):
                self.assertEqual(
                    self.wrap("weather", "Sunny, 24C.", mood=mood),
                    "Sunny, 24C. Would you like to see the forecast for the rest of the week?",
                )
                self.assertEqual(self.offered(), [
                    " Would you like to see the forecast for the rest of the week?",
                    " Planning to head outside today?",
                    "",
                ])

    def test_weather_passthrough_cases(self):
        self.assertEqual(self.wrap("weather", "Sunny, 24C.", mood="Quiet"), "Sunny, 24C.")
        self.assertEqual(self.wrap("weather", "Sunny, 24C.", mood="Focused"), "Sunny, 24C.")
        self.assertEqual(self.wrap("weather", "7-day forecast: sunny"), "7-day forecast: sunny")
        for raw in ("Please tell me a city.", "I couldn't fetch the weather.", "I can only check today."):
            with self.subTest(raw=raw):
                self.assertEqual(self.wrap("weather", raw), raw)
        self.choice.assert_not_called()

    def test_wikipedia_records_topic_and_adds_enthusiasm_for_favourites(self):
        with patch.object(self.mem, "record_topic_mention") as record:
            reply = self.wrap("wikipedia", "Mars is a planet.", message="tell me about astronomy")
        record.assert_called_once_with("tell me about astronomy", snippet="tell me about astronomy")
        self.assertEqual(reply, "Oh, I actually love this topic! Mars is a planet.")

    def test_wikipedia_without_favourite_topic_has_no_enthusiasm(self):
        with patch.object(self.mem, "record_topic_mention"):
            self.assertEqual(self.wrap("wikipedia", "Rome is a city.", message="tell me about rome"), "Rome is a city.")

    def test_wikipedia_enthusiasm_is_suppressed_when_quiet(self):
        with patch.object(self.mem, "record_topic_mention"):
            reply = self.wrap("wikipedia", "Mars is a planet.", message="tell me about astronomy", mood="Quiet")
        self.assertEqual(reply, "Mars is a planet.")

    def test_wikipedia_curious_mood_adds_followup(self):
        with patch.object(self.mem, "record_topic_mention"):
            reply = self.wrap("wikipedia", "Rome is a city.", message="tell me about rome", mood="Curious")
            fav_reply = self.wrap("wikipedia", "Mars.", message="tell me about astronomy", mood="Curious")
        self.assertEqual(reply, "Rome is a city.\n\nWould you like to explore a related concept next?")
        self.assertEqual(
            fav_reply,
            "Oh, I actually love this topic! Mars.\n\nWould you like to explore a related concept next?",
        )

    def test_wikipedia_error_results_are_untouched_and_not_recorded(self):
        for raw in ("What topic should I look up?", "I couldn't find that article."):
            with self.subTest(raw=raw), patch.object(self.mem, "record_topic_mention") as record:
                self.assertEqual(self.wrap("wikipedia", raw, message="astronomy", mood="Curious"), raw)
                record.assert_not_called()

    def test_books_and_music_enthusiasm_and_followup(self):
        followup = " Let me know if you want another suggestion or a different genre."
        self.assertEqual(self.wrap("music", "Try Bach."), "Music is one of my favourite topics! Try Bach." + followup)
        self.assertEqual(self.wrap("books", "Try Dune."), "Try Dune." + followup)

    def test_books_and_music_are_bare_when_quiet(self):
        self.assertEqual(self.wrap("music", "Try Bach.", mood="Quiet"), "Try Bach.")
        self.assertEqual(self.wrap("books", "Try Dune.", mood="Quiet"), "Try Dune.")

    def test_books_and_music_errors_are_untouched(self):
        self.assertEqual(self.wrap("music", "I couldn't find any."), "I couldn't find any.")
        self.assertEqual(self.wrap("books", "I couldn't find any."), "I couldn't find any.")

    def test_joke_and_fact_followups_only_for_matching_mood(self):
        self.assertEqual(self.wrap("fact", "Honey keeps.", mood="Curious"), "Honey keeps. Want another one?")
        self.assertEqual(self.wrap("joke", "Knock knock.", mood="Pleased"), "Knock knock. Have another one in mind if you want!")

    def test_joke_and_fact_passthrough_for_other_combinations(self):
        for intent, mood in (("fact", "Pleased"), ("joke", "Curious"), ("fact", "Calm"), ("joke", "Quiet"), ("fact", "Focused")):
            with self.subTest(intent=intent, mood=mood):
                self.assertEqual(self.wrap(intent, "Raw text.", mood=mood), "Raw text.")

    def test_joke_and_fact_errors_are_untouched(self):
        self.assertEqual(self.wrap("fact", "I couldn't find one.", mood="Curious"), "I couldn't find one.")
        self.assertEqual(self.wrap("joke", "I couldn't find one.", mood="Pleased"), "I couldn't find one.")

    def test_unwrapped_intents_are_untouched_in_every_mood(self):
        for mood in DialogueEngine.MOODS:
            for intent in ("riddle", "translation", "chat_ack", "file_search", "morning"):
                with self.subTest(mood=mood, intent=intent):
                    self.assertEqual(self.wrap(intent, "raw", mood=mood), "raw")


if __name__ == "__main__":
    unittest.main()
