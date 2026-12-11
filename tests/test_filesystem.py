import tempfile
import unittest
from pathlib import Path

from desktop_actions.filesystem import search_files, search_folders, summarize_path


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


if __name__ == "__main__":
    unittest.main()
