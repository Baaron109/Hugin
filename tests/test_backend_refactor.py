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


def _profile_memory(**profile):
    memory = Mock()
    memory.memory = {"user_profile": dict(profile)}
    return memory


class NameHandlingTests(unittest.TestCase):
    def test_extract_name_request_names_and_honorifics(self):
        cases = {
            "My name is alex": ("Alex", ""),
            "My name is McDonald": ("McDonald", ""),
            "my name is JOHN from now on": ("John", ""),
            "my name is alex because i said so": ("Alex", ""),
            "call me sir": ("", "sir"),
            "call me ma'am": ("", "madam"),
            "Call me Alex, sir": ("Alex", "sir"),
            "I go by Sam but sir is fine": ("Sam", "sir"),
            "hey, please call me Dr Who and madam": ("Dr Who", "madam"),
        }
        for message, expected in cases.items():
            with self.subTest(message=message):
                self.assertEqual(backend.extract_name_request(message), expected)

    def test_extract_name_request_rejects_invalid_requests(self):
        for message in ("hello", "call me the boss", "my name is 42",
                        "my name is nothing", "my name is Alex or Bob"):
            with self.subTest(message=message):
                self.assertEqual(backend.extract_name_request(message), ("", ""))

    def test_update_name_replies_and_persistence(self):
        self.assertEqual(
            backend.update_name_from_message("hello"),
            "I didn't catch that. Try 'My name is Alex' or 'Call me sir'."
        )
        memory = _profile_memory()
        with patch.object(backend, "memory_mgr", memory):
            self.assertEqual(
                backend.update_name_from_message("Call me Alex, sir"),
                "Pleasure to meet you, Alex. I'll call you Alex, and sir when the occasion calls for it."
            )
            self.assertEqual(memory.memory["user_profile"],
                             {"preferred_name": "Alex", "honorific": "sir"})
            self.assertEqual(backend.update_name_from_message("my name is alex"),
                             "Nice to meet you, Alex! I'll remember that.")
            self.assertEqual(backend.update_name_from_message("my name is Sam"),
                             "Understood, I'll call you Sam from now on.")
            self.assertEqual(backend.update_name_from_message("call me ma'am"),
                             "Of course. I'll address you as madam.")
        self.assertEqual(memory.memory["user_profile"],
                         {"preferred_name": "Sam", "honorific": "madam"})
        self.assertEqual(memory.save_memory.call_count, 4)

    def test_update_name_first_save_is_not_a_rename(self):
        memory = _profile_memory()
        with patch.object(backend, "memory_mgr", memory):
            self.assertEqual(backend.update_name_from_message("my name is Sam"),
                             "Nice to meet you, Sam! I'll remember that.")

    def test_clear_saved_name_targets_and_replies(self):
        cases = [
            ("", {"preferred_name": "", "honorific": ""},
             "I've forgotten your name and your form of address."),
            ("forget my name", {"preferred_name": "", "honorific": "sir"},
             "I've forgotten your name."),
            ("stop calling me sir", {"preferred_name": "Alex", "honorific": ""},
             "I've forgotten your form of address."),
            ("forget my name sir", {"preferred_name": "", "honorific": ""},
             "I've forgotten your name and your form of address."),
        ]
        for message, expected_profile, expected_reply in cases:
            with self.subTest(message=message):
                memory = _profile_memory(preferred_name="Alex", honorific="sir")
                with patch.object(backend, "memory_mgr", memory):
                    self.assertEqual(backend.clear_saved_name(message), expected_reply)
                self.assertEqual(memory.memory["user_profile"], expected_profile)
                memory.save_memory.assert_called_once_with()

    def test_clear_saved_name_with_nothing_saved(self):
        memory = _profile_memory()
        with patch.object(backend, "memory_mgr", memory):
            self.assertEqual(backend.clear_saved_name("forget my name"),
                             "I didn't have that saved, so there's nothing to clear.")
        memory.save_memory.assert_called_once_with()

    def test_personalize_reply_guards_return_reply_unchanged(self):
        with patch.object(backend.random, "random", return_value=0.0), \
             patch.object(backend, "address_user", return_value="Alex") as address:
            for reply in (None, 42, "Line one.\nLine two.", "x" * 81 + ".",
                          "No punctuation", "Two. Sentences.", ""):
                with self.subTest(reply=reply):
                    self.assertEqual(backend.personalize_reply(reply), reply)
            address.assert_not_called()

    def test_personalize_reply_chance_and_address_rules(self):
        with patch.object(backend.random, "random", return_value=backend.ADDRESS_CHANCE), \
             patch.object(backend, "address_user", return_value="Alex") as address:
            self.assertEqual(backend.personalize_reply("Done."), "Done.")
            address.assert_not_called()
        with patch.object(backend.random, "random", return_value=0.0):
            with patch.object(backend, "address_user", return_value="Alex"):
                self.assertEqual(backend.personalize_reply("Done."), "Done, Alex.")
                self.assertEqual(backend.personalize_reply("Is it done?"), "Is it done, Alex?")
                self.assertEqual(backend.personalize_reply("Thanks, alex."), "Thanks, alex.")
            with patch.object(backend, "address_user", return_value=""):
                self.assertEqual(backend.personalize_reply("Done."), "Done.")


class CalculatorFormattingTests(unittest.TestCase):
    def test_format_integers_and_scientific_threshold(self):
        self.assertEqual(backend._calc_format(2 ** 99), "633825300114114700748351602688")
        self.assertEqual(backend._calc_format(2 ** 100), "1.2676506002e+30")
        self.assertEqual(backend._calc_format(-2 ** 100), "-1.2676506002e+30")

    def test_format_floats_trim_noise_and_whole_numbers(self):
        self.assertEqual(backend._calc_format(0.1 + 0.2), "0.3")
        self.assertEqual(backend._calc_format(1e14), "100000000000000")
        self.assertEqual(backend._calc_format(1e15), "1000000000000000.0")
        self.assertEqual(backend._calc_format(-0.0), "0")
        self.assertEqual(backend._calc_format(123456789.123456789), "123456789.123")

    def test_format_rejects_unsupported_values(self):
        for value, message in ((True, "Unsupported expression"),
                               (1j, "That doesn't have a real-number answer."),
                               (float("nan"), "That doesn't have a usable answer."),
                               (float("inf"), "That doesn't have a usable answer.")):
            with self.subTest(value=value):
                with self.assertRaises(backend.CalcError) as caught:
                    backend._calc_format(value)
                self.assertEqual(str(caught.exception), message)

    def test_calculate_results_and_inverse_trig_units(self):
        cases = {
            "2 ^ 8": "256",
            "10/4": "2.5",
            "10/2": "5",
            "round 2.5": "3",
            "sin 30 degrees": "0.5",
            "asin(1)": "90 degrees",
            "asin 1 radians": "1.57079632679 radians",
            "10**400": "1.0000000000e+400",
        }
        for expression, expected in cases.items():
            with self.subTest(expression=expression):
                self.assertEqual(backend.calculate(expression), expected)

    def test_calculate_maps_each_failure_to_its_message(self):
        fallback = ("I couldn't calculate that. Try something like '2 ^ 8', 'sin 30 degrees', "
                    "'sqrt 144' or 'round 3.14159 to 2 decimals'.")
        cases = {
            "1/0": "I can't divide by zero.",
            "9**9**9": "That number would be too big for me to work out.",
            "factorial(2000)": "I only do factorials up to 1000.",
            "()": "Unsupported expression",
            "hello": "I don't know what 'hello' means in a calculation.",
            "1.5e300*1e300": "That doesn't have a usable answer.",
            "sqrt(-1)": "That's outside what that function can handle "
                        "(for example, the square root of a negative number).",
            "(1": fallback,
            "1+": fallback,
        }
        for expression, expected in cases.items():
            with self.subTest(expression=expression):
                self.assertEqual(backend.calculate(expression), expected)

    def test_calculate_overflow_message(self):
        with patch.object(backend, "_calc_evaluate", side_effect=OverflowError):
            self.assertEqual(backend.calculate("1+1"),
                             "That number is too big for me to work with.")


class SearchEntryMatchingTests(unittest.TestCase):
    def test_exact_folder_wins_before_files_are_scanned(self):
        result = backend._match_search_entries("/r", ["Docs archive", "Docs"], ["docs.txt"], "docs")
        self.assertEqual(result, ((os.path.join("/r", "Docs"), "folder"),
                                  os.path.join("/r", "Docs archive"), None))

    def test_exact_file_matches_full_name_or_stem(self):
        by_stem = backend._match_search_entries("/r", [], ["x.md", "Notes.md"], "notes")
        self.assertEqual(by_stem[0], (os.path.join("/r", "Notes.md"), "file"))
        by_name = backend._match_search_entries("/r", [], ["a.txt", "A.TXT"], "a.txt")
        self.assertEqual(by_name[0], (os.path.join("/r", "a.txt"), "file"))

    def test_exact_file_reports_partial_seen_before_it(self):
        result = backend._match_search_entries(
            "/r", ["my notes folder"], ["my notes.txt", "notes.txt"], "notes")
        self.assertEqual(result, ((os.path.join("/r", "notes.txt"), "file"),
                                  os.path.join("/r", "my notes folder"),
                                  os.path.join("/r", "my notes.txt")))

    def test_partial_matches_keep_first_folder_and_first_file(self):
        result = backend._match_search_entries(
            "/r", ["old reports", "reports 2"], ["a report.txt", "b report.txt"], "report")
        self.assertEqual(result, (None,
                                  os.path.join("/r", "old reports"),
                                  os.path.join("/r", "a report.txt")))

    def test_no_match_returns_empty_triple(self):
        self.assertEqual(backend._match_search_entries("/r", ["a"], ["b.txt"], "zzz"),
                         (None, None, None))
        self.assertEqual(backend._match_search_entries("/r", [], [], "zzz"), (None, None, None))


class YoutubeLookupTests(unittest.TestCase):
    TITLE = "Song - Artist"

    def _items(self, title="Song - Artist", video_id="vid1"):
        return {"items": [{"snippet": {"title": title}, "id": {"videoId": video_id}}]}

    def _lookup(self, responses, key="k"):
        with patch.object(backend, "_yt_api_key", return_value=key), \
             patch.object(backend, "_yt_get", side_effect=responses) as get, \
             patch("builtins.print"):
            return backend._yt_lookup(self.TITLE), get

    def test_lookup_classifies_music_and_other(self):
        music = {"items": [{"snippet": {"categoryId": backend.YT_MUSIC_CATEGORY_ID}}]}
        other = {"items": [{"snippet": {"categoryId": "24"}}]}
        result, get = self._lookup([self._items(), music])
        self.assertEqual(result, "music")
        self.assertEqual(get.call_args_list[1].args,
                         ("videos", {"part": "snippet", "id": "vid1", "key": "k"}))
        self.assertEqual(self._lookup([self._items(), other])[0], "other")

    def test_lookup_returns_none_without_exact_match_or_video(self):
        self.assertIsNone(self._lookup([self._items(title="Different")])[0])
        self.assertIsNone(self._lookup([self._items(), {"items": []}])[0])

    def test_lookup_without_key_warns_only_once(self):
        with patch.object(backend, "_yt_api_key", return_value=""), \
             patch.object(backend, "_yt_get") as get, \
             patch.object(backend, "_yt_warned_no_key", False), \
             patch("builtins.print") as printed:
            self.assertIsNone(backend._yt_lookup(self.TITLE))
            self.assertIsNone(backend._yt_lookup(self.TITLE))
        self.assertEqual(printed.call_count, 1)
        get.assert_not_called()

    def test_lookup_http_errors_set_quota_backoff_only_for_quota_statuses(self):
        for status, expect_backoff in ((403, True), (429, True), (500, False)):
            with self.subTest(status=status):
                error = backend.requests.HTTPError(response=Mock(status_code=status))
                with patch.object(backend, "_yt_quota_until", 0.0), \
                     patch.object(backend.time, "time", return_value=1000.0):
                    result, _ = self._lookup(error)
                    self.assertIsNone(result)
                    self.assertEqual(backend._yt_quota_until, 4600.0 if expect_backoff else 0.0)

    def test_lookup_http_error_without_response_and_other_failures_return_none(self):
        with patch.object(backend, "_yt_quota_until", 0.0):
            self.assertIsNone(self._lookup(backend.requests.HTTPError())[0])
            self.assertEqual(backend._yt_quota_until, 0.0)
        for failure in (backend.requests.ConnectionError("down"), ValueError("bad json"), KeyError("x")):
            with self.subTest(failure=type(failure).__name__):
                self.assertIsNone(self._lookup(failure)[0])


if __name__ == "__main__":
    unittest.main()
