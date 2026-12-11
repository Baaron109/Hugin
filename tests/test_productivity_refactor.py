"""Regression tests for the productivity command refactor."""

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import productivity
from productivity import Productivity, _find_when, _resolve_clock


class ProductivityRefactorTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = Productivity(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_public_api_signatures_remain_stable(self):
        self.assertEqual(list(__import__("inspect").signature(Productivity).parameters), ["data_dir"])
        self.assertEqual(list(__import__("inspect").signature(Productivity.handle).parameters), ["self", "message"])
        self.assertEqual(list(__import__("inspect").signature(Productivity.pop_due).parameters), ["self"])

    # Time parsing
    def test_find_when_parses_relative_duration(self):
        now = datetime(2026, 1, 5, 10, 0)
        when, spans, relative = _find_when("remind me in 1 hour 30 minutes", now)
        self.assertEqual(relative, 5400)
        self.assertEqual(when, datetime(2026, 1, 5, 11, 30))
        self.assertEqual(len(spans), 1)

    def test_find_when_defaults_tomorrow_to_nine(self):
        now = datetime(2026, 1, 5, 10, 0)
        when, spans, relative = _find_when("remind me tomorrow to call Sam", now)
        self.assertEqual(when, datetime(2026, 1, 6, 9, 0))
        self.assertIsNone(relative)
        self.assertEqual(len(spans), 1)

    def test_find_when_resolves_weekday_and_clock(self):
        now = datetime(2026, 1, 5, 10, 0)  # Monday
        when, _, _ = _find_when("remind me on Tuesday at 5pm", now)
        self.assertEqual(when, datetime(2026, 1, 6, 17, 0))

    def test_find_when_keeps_tonight_in_evening(self):
        now = datetime(2026, 1, 5, 10, 0)
        when, _, _ = _find_when("remind me tonight at 7", now)
        self.assertEqual(when, datetime(2026, 1, 5, 19, 0))

    def test_find_when_rejects_invalid_clock_and_missing_time(self):
        now = datetime(2026, 1, 5, 10, 0)
        self.assertIsNone(_find_when("remind me at 25:00", now))
        self.assertIsNone(_find_when("remind me to call Sam", now))

    def test_resolve_clock_rejects_invalid_minute(self):
        self.assertIsNone(_resolve_clock([10], 60, datetime(2026, 1, 5, 9), None))

    # Reminder routing, creation, listing and cancellation
    def test_reminder_creation_preserves_body_and_due_time(self):
        reply = self.app.handle("remind me to call Sam in 5 minutes")
        self.assertIn("remind you to call Sam", reply)
        self.assertEqual(len(self.app.data["reminders"]), 1)
        reminder = self.app.data["reminders"][0]
        self.assertEqual(reminder["kind"], "reminder")
        self.assertEqual(reminder["text"], "call Sam")

    def test_repeating_reminders_keep_existing_rejection(self):
        reply = self.app.handle("remind me to stretch every hour")
        self.assertIn("can't do repeating reminders", reply)
        self.assertEqual(self.app.data["reminders"], [])

    def test_timer_creation_listing_and_cancellation(self):
        self.assertEqual(self.app.handle("set a timer for 5 minutes"), "Timer set for 5 minutes.")
        self.assertIn("Timer", self.app.handle("show timers"))
        self.assertEqual(self.app.handle("cancel all timers"), "Cancelled 1 timer.")
        self.assertEqual(self.app.data["reminders"], [])

    def test_alarm_creation_routes_to_alarm_kind(self):
        reply = self.app.handle("set an alarm for 7am")
        self.assertIn("Alarm set", reply)
        self.assertEqual(self.app.data["reminders"][0]["kind"], "alarm")

    def test_cancel_one_of_several_reminders_preserves_ambiguity_prompt(self):
        self.app._add_reminder("reminder", "first", 9999999999)
        self.app._add_reminder("reminder", "second", 9999999999)
        reply = self.app.handle("cancel reminder")
        self.assertIn("You have several reminders", reply)
        self.assertEqual(len(self.app.data["reminders"]), 2)
        self.assertEqual(self.app.handle("cancel reminder 1"), "Cancelled reminder #1.")

    def test_pop_due_removes_and_announces_due_reminders(self):
        self.app._add_reminder("reminder", "take a break", 1)
        with patch("productivity.time.time", return_value=1000):
            messages = self.app.pop_due()
        expected_clock = productivity._fmt_clock(datetime.fromtimestamp(1))
        self.assertEqual(messages, [f"Reminder: take a break (that was due at {expected_clock})"])
        self.assertEqual(self.app.data["reminders"], [])

    # Lists
    def test_list_add_deduplicates_and_show_formats(self):
        self.assertEqual(self.app.handle("add milk, bread to my shopping list"),
                         "Added milk, bread to your shopping list.")
        self.assertEqual(self.app.handle("add milk to my shopping list"),
                         "That's already on your shopping list.")
        self.assertEqual(self.app.handle("show my shopping list"),
                         "Your shopping list:\n1. milk\n2. bread")

    def test_list_completion_and_deletion(self):
        self.app.handle("add milk to my shopping list")
        self.assertEqual(self.app.handle("mark milk done on my shopping list"), "Checked off: milk.")
        self.assertTrue(self.app.data["lists"]["shopping"][0]["done"])
        self.assertEqual(self.app.handle("remove milk from my shopping list"),
                         "Removed milk from your shopping list.")

    def test_clear_completed_list_items(self):
        self.app.handle("add milk to my shopping list")
        self.app.handle("mark milk done on my shopping list")
        self.assertEqual(self.app.handle("clear completed shopping list"), "Cleared 1 completed item.")
        self.assertEqual(self.app.data["lists"]["shopping"], [])

    def test_clear_nonempty_list_requires_confirmation(self):
        self.app.handle("add milk to my shopping list")
        prompt = self.app.handle("clear my shopping list")
        self.assertIn("Say 'confirm clear list'", prompt)
        self.assertIn("Cleared your shopping list", self.app.handle("confirm clear list"))
        self.assertNotIn("shopping", self.app.data["lists"])

    # Notes
    def test_note_add_show_search_and_delete(self):
        self.assertIn("note 1", self.app.handle("note: call Sam"))
        self.assertIn("call Sam", self.app.handle("show my notes"))
        self.assertIn("call Sam", self.app.handle("find notes about Sam"))
        self.assertEqual(self.app.handle("delete note 1"), "Deleted note: call Sam")

    def test_clear_notes_requires_confirmation(self):
        self.app.handle("note: remember the parcel")
        self.assertIn("confirm clear notes", self.app.handle("clear my notes"))
        self.assertEqual(self.app.handle("confirm clear notes"), "Cleared 1 note.")
        self.assertEqual(self.app.data["notes"], [])

    # Pomodoro and system command routing
    def test_pomodoro_start_status_and_stop(self):
        self.assertIn("Pomodoro started", self.app.handle("start a 25 minute pomodoro"))
        self.assertIn("Current focus session ends", self.app.handle("pomodoro status"))
        self.assertEqual(self.app.handle("stop pomodoro"), "Pomodoro stopped. You finished 0 focus sessions.")

    def test_volume_commands_keep_action_mapping(self):
        with patch("productivity._volume_set", return_value="set") as volume_set:
            self.assertEqual(self.app.handle("set volume to 50%"), "set")
            volume_set.assert_called_once_with(50)
        with patch("productivity._volume_change", return_value="changed") as volume_change:
            self.assertEqual(self.app.handle("turn volume up a little"), "changed")
            volume_change.assert_called_once_with("up", 5)

    def test_media_commands_preserve_ambiguous_bare_play(self):
        with patch("productivity._media_action", return_value="media") as media_action:
            self.assertIsNone(self.app.handle("play"))
            self.assertEqual(self.app.handle("pause my music"), "media")
            media_action.assert_called_once_with("pause", None)

    def test_desktop_commands_route_without_platform_calls(self):
        with patch("productivity._lock_screen", return_value="locked") as lock_screen:
            self.assertEqual(self.app.handle("lock my computer"), "locked")
            lock_screen.assert_called_once_with()

    def test_state_persists_and_reloads(self):
        self.app.handle("add milk to my shopping list")
        self.app.handle("note: call Sam")
        reloaded = Productivity(self.temp_dir.name)
        self.assertEqual(reloaded.data["lists"]["shopping"][0]["text"], "milk")
        self.assertEqual(reloaded.data["notes"][0]["text"], "call Sam")
        stored = json.loads((Path(self.temp_dir.name) / "productivity.json").read_text(encoding="utf-8"))
        self.assertIn("reminders", stored)


if __name__ == "__main__":
    unittest.main()
