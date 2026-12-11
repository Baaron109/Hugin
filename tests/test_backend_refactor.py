"""Regression tests for the backend's extracted routing and parsing helpers."""
import os
import importlib
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


# RiveScript is an optional runtime dependency and is not installed in the
# lightweight test environment. The backend only needs its interface here.
rivescript = types.ModuleType("rivescript")


class _RiveScriptStub:
    def __init__(self, *args, **kwargs):
        pass

    def load_directory(self, *args):
        pass

    def sort_replies(self):
        pass

    def set_uservar(self, *args):
        pass

    def reply(self, *args):
        return "Hello."


rivescript.RiveScript = _RiveScriptStub
sys.modules.setdefault("rivescript", rivescript)

# Avoid creating or rewriting runtime state files when importing the backend.
import memory_manager
import dialogue_engine
import productivity
import lookups
with patch.object(memory_manager, "MemoryManager", return_value=Mock(memory={"user_profile": {}, "preferences": {}})), \
     patch.object(dialogue_engine, "DialogueEngine", return_value=Mock(current_mood="calm")), \
     patch.object(productivity, "Productivity", return_value=Mock(handle=Mock(return_value=None))), \
     patch.object(lookups, "Lookups", return_value=Mock(handle=Mock(return_value=None))):
    backend = importlib.import_module("backend")


class BackendRefactorTests(unittest.TestCase):
    def test_weather_target_priority_and_offsets(self):
        self.assertEqual(backend._parse_weather_target(""), ("current", None))
        self.assertEqual(backend._parse_weather_target("tomorrow"), ("day", 1))
        self.assertEqual(backend._parse_weather_target("in 8 days"), ("out_of_range", None))
        self.assertEqual(backend._parse_weather_target("next week"), ("week", None))
        with patch.object(backend, "datetime") as clock:
            clock.now.return_value.weekday.return_value = 0
            self.assertEqual(backend._parse_weather_target("next monday"), ("day", 7))
            self.assertEqual(backend._parse_weather_target("this monday"), ("current", None))

    def test_preference_request_and_genre_classification(self):
        self.assertEqual(backend._extract_preference_request("I love astronomy"), (False, "astronomy"))
        self.assertEqual(backend._extract_preference_request("I hate horror books"), (True, "horror books"))
        self.assertEqual(backend._extract_preference_request("hello"), (None, None))
        with patch.object(backend, "find_known_genre", return_value=("Jazz", "music_genres")):
            self.assertEqual(backend._preference_genre("Jazz music"), ("Jazz", "music_genres"))

    def test_preference_update_persists_interest(self):
        memory = Mock()
        memory.memory = {"preferences": {
            "book_genres": [], "music_genres": [], "disliked_genres": [], "interests": []
        }}
        with patch.object(backend, "memory_mgr", memory):
            response = backend.update_preferences_from_message("I enjoy astronomy")
        self.assertEqual(response, "I'll remember that you enjoy astronomy book.")
        self.assertEqual(memory.memory["preferences"]["book_genres"], ["astronomy"])
        memory.save_memory.assert_called_once_with()

    def test_preference_negative_genre_removes_saved_genre(self):
        memory = Mock()
        memory.memory = {"preferences": {
            "book_genres": ["Horror"], "music_genres": [],
            "disliked_genres": [], "interests": []
        }}
        with patch.object(backend, "memory_mgr", memory), \
             patch.object(backend, "find_known_genre", return_value=("Horror", "book_genres")):
            response = backend.update_preferences_from_message("I hate horror books")
        self.assertEqual(response, "I'll remember that you dislike Horror.")
        self.assertEqual(memory.memory["preferences"]["book_genres"], [])
        self.assertEqual(memory.memory["preferences"]["disliked_genres"], ["Horror"])

    def test_location_request_validation(self):
        self.assertEqual(backend._extract_location_place("I live in London, England"), "London, England")
        self.assertIsNone(backend._extract_location_place("hello"))
        self.assertEqual(
            backend.update_location_from_message("hello"),
            "Tell me the city you'd like me to save, for example, 'Save my location as London' or 'I live in London, England'."
        )
        self.assertEqual(
            backend.update_location_from_message("Save my location as London, England, UK"),
            "Please use the format 'City, Country' or just provide the city name."
        )

    def test_location_lookup_selection_and_persistence(self):
        results = [
            {"name": "Paris", "country": "France", "country_code": "FR", "admin1": "Ile-de-France", "latitude": 48.8, "longitude": 2.3},
            {"name": "Paris", "country": "United States", "country_code": "US", "admin1": "Texas", "latitude": 33.6, "longitude": -95.5},
        ]
        self.assertIs(backend._select_location_result(results, "US"), results[1])
        memory = Mock()
        memory.memory = {"user_profile": {}}
        with patch.object(backend, "memory_mgr", memory):
            location = backend._save_location_result(results[1], "Paris", "US")
        self.assertEqual(location["country"], "United States")
        self.assertEqual(memory.memory["user_profile"]["location"], location)
        memory.save_memory.assert_called_once_with()

    def test_location_update_uses_selected_geocoding_result(self):
        result = {"name": "London", "country": "United Kingdom", "latitude": 51.5, "longitude": -0.1}
        memory = Mock()
        memory.memory = {"user_profile": {}}
        with patch.object(backend, "_lookup_location", return_value=[result]), \
             patch.object(backend, "memory_mgr", memory):
            response = backend.update_location_from_message("Save my location as London, UK")
        self.assertIn("London, United Kingdom", response)
        self.assertEqual(memory.memory["user_profile"]["location"]["latitude"], 51.5)
        memory.save_memory.assert_called_once_with()

    def test_fast_find_target_exact_and_partial_matches(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "Documents"
            folder.mkdir()
            (folder / "report.txt").write_text("ok", encoding="utf-8")
            self.assertEqual(backend._fast_find_target([root], "Documents"), (str(folder), "folder"))
            self.assertEqual(backend._fast_find_target([root], "report"), (str(folder / "report.txt"), "file"))
            self.assertEqual(backend._fast_find_target([root], "missing"), (None, None))

    def test_start_menu_shortcuts_skips_unsupported_files(self):
        walk = [("root", [], ["App.lnk", "readme.txt", "Site.url"])]
        with patch.object(backend.os.path, "expandvars", side_effect=lambda value: value), \
             patch.object(backend.os.path, "isdir", return_value=True), \
             patch.object(backend.os, "walk", side_effect=[iter(walk), iter(walk)]):
            shortcuts = list(backend._start_menu_shortcuts())
        self.assertEqual(shortcuts,[("App", os.path.join("root", "App.lnk")),("Site", os.path.join("root", "Site.url")),] * 2)

    def test_semantic_fallback_recovers_indirect_app_launch_request(self):
        with patch.object(backend.router, "classify", return_value=(None, False, None)):
            result = backend._classify_message(
                "Could you get Chrome up?", "Could you get Chrome up?", {}
            )
        self.assertEqual(result[:3], ("app_launch", True, "apps"))

    def test_semantic_fallback_does_not_override_negated_or_advisory_language(self):
        with patch.object(backend.router, "classify", return_value=(None, False, None)):
            negated = backend._classify_message("Don't open Chrome", "Don't open Chrome", {})
            advisory = backend._classify_message("Should I open Chrome?", "Should I open Chrome?", {})
        self.assertIsNone(negated[0])
        self.assertIsNone(advisory[0])

    def test_process_message_special_messages_keep_early_return(self):
        with patch.object(backend, "get_weather", return_value="weather") as weather:
            self.assertEqual(backend.process_message("__WEATHER__"), "weather")
            weather.assert_called_once_with(force_today=True)
        self.assertEqual(backend.process_message("   "), "I didn't catch that.")

    def test_process_message_routes_and_records_command(self):
        memory = Mock()
        memory.get_recent_context_summary.return_value = "context"
        dialogue = Mock()
        dialogue.current_mood = "calm"
        dialogue.wrap_command_response.return_value = "wrapped"
        with patch.object(backend, "_prepare_message", return_value=("tell me a fact", "tell me a fact", None, None)), \
             patch.object(backend, "memory_mgr", memory), \
             patch.object(backend, "dialogue", dialogue), \
             patch.object(backend, "router") as router, \
             patch.object(backend, "dispatch_intent", return_value="fact result"):
            router.classify.return_value = ("fact", True, "fact")
            self.assertEqual(backend.process_message("tell me a fact"), "wrapped")
        self.assertEqual(memory.last_command_executed, "fact")
        memory.record_turn.assert_called_once_with("tell me a fact", "wrapped", "fact", "fact")
        memory.touch_interaction.assert_called_once_with()
        memory.record_topic_mention.assert_called_once_with("fact", snippet=None)
        dialogue.update_mood_after_turn.assert_called_once_with("fact", "tell me a fact")

    def test_window_classifier_preserves_math_and_question_guards(self):
        with patch.object(backend, "custom_minimize_window") as minimize, \
             patch.object(backend, "custom_minimize_all", return_value="minimized"):
            self.assertIsNone(backend._classify_window_command("how do i minimize chrome"))
            self.assertIsNone(backend._classify_window_command("min(3, 4)"))
            self.assertEqual(
                backend._classify_window_command("minimize all windows"),
                ("window_minimize_all", "minimized", "windows")
            )
            minimize.assert_not_called()



    def test_post_body_reader_preserves_validation_statuses_and_messages(self):
        cases = [
            (None, b"", 411, "Content-Length is required."),
            ("bad", b"", 400, "Invalid Content-Length."),
            ("-1", b"", 400, "Invalid Content-Length."),
            (str(backend.MAX_REQUEST_BYTES + 1), b"", 413, "Request is too large."),
            ("3", b"ab", 400, "Incomplete request body."),
            ("1", b"\xff", 400, "Request body must be valid UTF-8."),
        ]
        for content_length, body, status, message in cases:
            with self.subTest(content_length=content_length, status=status):
                handler = Mock()
                handler.headers.get.return_value = content_length
                handler.rfile.read.return_value = body
                result = backend.CreatureHandler._read_post_message(handler)
                self.assertIsNone(result)
                handler._send_text.assert_called_once_with(status, message)

    def test_post_body_reader_accepts_empty_and_strips_utf8_messages(self):
        for content_length, body, expected in (("0", b"", ""), ("7", " hello ".encode(), "hello")):
            with self.subTest(expected=expected):
                handler = Mock()
                handler.headers.get.return_value = content_length
                handler.rfile.read.return_value = body
                self.assertEqual(backend.CreatureHandler._read_post_message(handler), expected)
                handler._send_text.assert_not_called()

    def test_joke_provider_helpers_preserve_single_and_two_part_formatting(self):
        with patch.object(backend.requests, "get") as request:
            request.return_value.raise_for_status.return_value = None
            request.return_value.json.return_value = {"type": "single", "joke": "  A joke.  "}
            self.assertEqual(backend._fetch_joke_api(), "A joke.")
            request.return_value.json.return_value = {
                "type": "twopart", "setup": "  Setup?  ", "delivery": "  Punchline.  "
            }
            self.assertEqual(backend._fetch_joke_api(), "Setup?\nPunchline.")

    def test_get_joke_keeps_provider_fallback_and_final_message(self):
        with patch.object(backend, "_fetch_joke_api", return_value=None), \
             patch.object(backend, "_fetch_dad_joke", return_value="Dad joke.") as fallback:
            self.assertEqual(backend.get_joke(), "Dad joke.")
            fallback.assert_called_once_with()
        with patch.object(backend, "_fetch_joke_api", side_effect=RuntimeError("offline")), \
             patch.object(backend, "_fetch_dad_joke", return_value=None):
            self.assertEqual(
                backend.get_joke(),
                "I couldn't fetch a joke right now. Please check your connection and try again."
            )

    def test_weather_format_helpers_keep_current_day_and_week_response_shapes(self):
        current = {
            "temperature_2m": 20, "apparent_temperature": 19,
            "relative_humidity_2m": 55, "wind_speed_10m": 12, "weather_code": 0,
        }
        self.assertEqual(
            backend._format_current_weather(current, "Nicosia"),
            "It's currently 20 degrees Celsius with clear skies in Nicosia. It feels like 19 degrees, "
            "with 55% humidity and wind speeds of 12 kilometres per hour."
        )
        daily = {
            "time": ["2026-12-11", "2026-12-12", "2026-12-13"],
            "weather_code": [0, 1, 2],
            "temperature_2m_max": [20, 21, 22],
            "temperature_2m_min": [10, 11, 12],
            "precipitation_probability_max": [0, 10, 20],
        }
        self.assertEqual(
            backend._format_daily_weather(daily, 1, "Nicosia"),
            "Tomorrow in Nicosia, expect mainly clear skies with a high of 21°C, a low of 11°C, "
            "and a 10% chance of precipitation."
        )
        week = backend._format_week_weather(daily, "Nicosia")
        self.assertTrue(week.startswith("Here is the 7-day forecast for Nicosia:\n- Tomorrow:"))
        self.assertIn("- Sunday:", week)

    def test_youtube_exact_title_helper_preserves_first_match_and_unknown(self):
        items = [
            {"snippet": {"title": "Different song"}, "id": {"videoId": "first"}},
            {"snippet": {"title": "Song & Artist"}, "id": {"videoId": "match-1"}},
            {"snippet": {"title": "song artist"}, "id": {"videoId": "match-2"}},
        ]
        self.assertEqual(backend._yt_find_exact_video_id(items, "Song & Artist"), "match-1")
        self.assertIsNone(backend._yt_find_exact_video_id(items, "No match"))

    def test_launcher_uses_extracted_builtin_strategy(self):
        with patch.object(backend, "_open_known_folder", return_value=(None, "calculator")), \
             patch.object(backend, "_open_existing_path", return_value=None), \
             patch.object(backend, "_launch_builtin_app", return_value="Opening calculator!"), \
             patch.object(backend, "_launch_matching_shortcut") as shortcut, \
             patch.object(backend, "_launch_filesystem_target") as filesystem:
            self.assertEqual(backend.find_and_launch_app("calculator"), "Opening calculator!")
        shortcut.assert_not_called()
        filesystem.assert_not_called()


if __name__ == "__main__":
    unittest.main()
