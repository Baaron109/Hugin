import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from desktop_actions.filesystem import (
    TEXT_PREVIEW_LENGTH,
    _walk,
    search_files,
    search_folders,
    summarize_path,
)


class FilesystemInspectionTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        (self.root / "docs").mkdir()
        (self.root / "docs" / "notes.txt").write_text("hello world", encoding="utf-8")
        (self.root / "image.png").write_bytes(b"png")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_search_files_filters_and_sorts(self):
        results = search_files(self.root, extension="txt", sort_by="name")
        self.assertEqual([item["name"] for item in results], ["notes.txt"])
        self.assertEqual(results[0]["size"], len("hello world"))

    def test_non_recursive_search_does_not_descend(self):
        results = search_files(self.root, recursive=False)
        self.assertEqual([item["name"] for item in results], ["image.png"])

    def test_search_folders_applies_result_limit(self):
        (self.root / "docs" / "nested").mkdir()
        results = search_folders(self.root, limit=1)
        self.assertEqual(len(results), 1)

    def test_summarize_file_includes_safe_text_preview(self):
        summary = summarize_path(self.root / "docs" / "notes.txt")
        self.assertIn("Text preview: hello world", summary)

    def test_summarize_folder_reports_file_count(self):
        summary = summarize_path(self.root)
        self.assertIn("Files: 2", summary)

    def test_symlink_root_is_rejected_or_reported_without_following(self):
        link = self.root / "linked-docs"
        try:
            link.symlink_to(self.root / "docs", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("Symbolic links are unavailable in this environment")

        with self.assertRaises(ValueError):
            search_files(link)
        self.assertEqual(summarize_path(link), "I won't inspect a symbolic link.")
        self.assertEqual(
            summarize_path(link / "notes.txt"),
            "I won't inspect a symbolic link.",
        )

    def test_search_files_filters_by_name_size_and_modified_time(self):
        small = self.root / "report-small.txt"
        large = self.root / "report-large.txt"
        small.write_bytes(b"a" * 10)
        large.write_bytes(b"a" * 1000)
        os.utime(small, (1_000, 1_000))
        os.utime(large, (2_000, 2_000))

        by_name = search_files(self.root, name="REPORT", sort_by="name")
        self.assertEqual(
            [i["name"] for i in by_name], ["report-large.txt", "report-small.txt"]
        )
        self.assertEqual(
            [i["name"] for i in search_files(self.root, name="report", min_size=100)],
            ["report-large.txt"],
        )
        self.assertEqual(
            [i["name"] for i in search_files(self.root, name="report", max_size=100)],
            ["report-small.txt"],
        )
        self.assertEqual(
            [i["name"] for i in search_files(self.root, name="report", modified_after=1_500)],
            ["report-large.txt"],
        )
        self.assertEqual(
            [i["name"] for i in search_files(self.root, name="report", modified_before=1_500)],
            ["report-small.txt"],
        )

    def test_search_files_extension_accepts_leading_dot_and_any_case(self):
        results = search_files(self.root, extension=".TXT")
        self.assertEqual([item["name"] for item in results], ["notes.txt"])

    def test_search_files_sort_orders_and_invalid_sort_falls_back(self):
        a = self.root / "a.bin"
        b = self.root / "b.bin"
        a.write_bytes(b"1" * 5)
        b.write_bytes(b"1" * 50)
        os.utime(a, (1_000, 1_000))
        os.utime(b, (2_000, 2_000))

        def names(**kwargs):
            return [i["name"] for i in search_files(self.root, extension="bin", **kwargs)]

        self.assertEqual(names(sort_by="name"), ["a.bin", "b.bin"])
        self.assertEqual(names(sort_by="size"), ["a.bin", "b.bin"])
        self.assertEqual(names(sort_by="modified"), ["b.bin", "a.bin"])
        self.assertEqual(names(sort_by="bogus"), ["b.bin", "a.bin"])

    def test_search_files_limit_is_clamped(self):
        for index in range(3):
            (self.root / f"f{index}.dat").write_text("x", encoding="utf-8")
        self.assertEqual(len(search_files(self.root, extension="dat", limit=2)), 2)
        self.assertEqual(len(search_files(self.root, extension="dat", limit=0)), 1)
        self.assertEqual(len(search_files(self.root, extension="dat", limit="bad")), 3)

    def test_walk_skips_ignored_directories_and_honours_file_limit(self):
        (self.root / "node_modules").mkdir()
        (self.root / "node_modules" / "dep.txt").write_text("x", encoding="utf-8")
        names = sorted(p.name for p in _walk(self.root))
        self.assertEqual(names, ["image.png", "notes.txt"])
        self.assertEqual(len(list(_walk(self.root, max_files=1))), 1)
        self.assertEqual(list(_walk(self.root, max_files=0)), [])

    def test_directory_budget_stops_traversal(self):
        for index in range(5):
            (self.root / f"d{index}").mkdir()
        with patch("desktop_actions.filesystem.MAX_WALK_DIRECTORIES", 2):
            self.assertEqual(list(_walk(self.root)), [])
            self.assertEqual(search_folders(self.root), [])

    def test_search_folders_matches_query_case_insensitively(self):
        (self.root / "docs" / "Nested").mkdir()
        results = search_folders(self.root, query="nest")
        self.assertEqual(results, [str(self.root / "docs" / "Nested")])
        self.assertEqual(search_folders(self.root, query="zzz"), [])
        self.assertEqual(search_folders(self.root, query="docs", limit=5), [str(self.root / "docs")])

    def test_summarize_missing_path_and_text_preview_truncation(self):
        self.assertIn("couldn't find", summarize_path(self.root / "missing"))
        long_text = self.root / "long.txt"
        long_text.write_text("word " * 1000, encoding="utf-8")
        preview = summarize_path(long_text).split("Text preview: ")[1]
        self.assertEqual(len(preview), TEXT_PREVIEW_LENGTH)

    def test_summarize_non_text_file_has_no_preview(self):
        summary = summarize_path(self.root / "image.png")
        self.assertIn("File: image.png", summary)
        self.assertNotIn("Text preview", summary)

    def test_summarize_folder_lists_types_and_examples(self):
        summary = summarize_path(self.root)
        self.assertIn(".png: 1", summary)
        self.assertIn(".txt: 1", summary)
        self.assertIn("Total size: 14 bytes", summary)
        self.assertIn("Examples:", summary)

    def test_summarize_empty_folder(self):
        empty = self.root / "empty"
        empty.mkdir()
        summary = summarize_path(empty)
        self.assertIn("Files: 0", summary)
        self.assertIn("File types: No files", summary)
        self.assertIn("Examples: None", summary)


if __name__ == "__main__":
    unittest.main()
