"""Read-only filesystem inspection with bounded, symlink-safe traversal."""

from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import Iterator

SKIP_DIRS = frozenset(
    {".git", "__pycache__", "node_modules", ".venv", "venv", "AppData", "$Recycle.Bin"}
)
MAX_WALK_FILES = 10_000
MAX_WALK_DIRECTORIES = 10_000
MAX_RESULTS = 100
TEXT_PREVIEW_LIMIT = 200_000
TEXT_PREVIEW_LENGTH = 900
TEXT_PREVIEW_SUFFIXES = frozenset({".txt", ".md", ".csv", ".log"})
MAX_SUMMARY_EXAMPLES = 12


def _has_symlink_component(path: Path) -> bool:
    """Detect symlinks in the supplied path, including any parent component."""
    absolute = path.absolute()
    return any(component.is_symlink() for component in (absolute, *absolute.parents))


def _safe_root(root: str | os.PathLike[str]) -> Path:
    """Resolve an existing directory without traversing symlink components."""
    raw = Path(root).expanduser()
    if _has_symlink_component(raw):
        raise ValueError("Symbolic-link paths are not supported.")

    resolved = raw.resolve(strict=True)
    if not resolved.is_dir():
        raise NotADirectoryError(str(resolved))
    return resolved


def _bounded_walk(root: Path) -> Iterator[tuple[str, list[str], list[str]]]:
    """Walk ``root`` top-down, pruning skipped/symlinked dirs within a directory budget."""
    visited_directories = 0
    for current, dirs, filenames in os.walk(root, followlinks=False):
        dirs[:] = [
            name
            for name in dirs
            if name.casefold() not in SKIP_DIRS
            and not (Path(current) / name).is_symlink()
        ]
        visited_directories += len(dirs)
        if visited_directories > MAX_WALK_DIRECTORIES:
            return
        yield current, dirs, filenames


def _is_regular_file(path: Path) -> bool:
    """True for a non-symlink regular file; unreadable entries count as False."""
    try:
        return not path.is_symlink() and path.is_file()
    except OSError:
        return False


def _walk(root: str | os.PathLike[str], max_files: int = MAX_WALK_FILES) -> Iterator[Path]:
    """Yield regular files without following symlinks or unbounded file trees."""
    directory = _safe_root(root)
    file_limit = max(0, int(max_files))
    visited_files = 0

    for current, _dirs, filenames in _bounded_walk(directory):
        for filename in filenames:
            path = Path(current) / filename
            if not _is_regular_file(path):
                continue
            if visited_files >= file_limit:
                return
            visited_files += 1
            yield path


def _result_limit(limit: int) -> int:
    try:
        return max(1, min(int(limit), MAX_RESULTS))
    except (TypeError, ValueError):
        return 20


def _in_range(value: float, low: float | None, high: float | None) -> bool:
    """Inclusive range check where either bound may be omitted."""
    return (low is None or value >= low) and (high is None or value <= high)


@dataclass(frozen=True)
class _FileFilter:
    """Normalised name, extension, size and modified-time constraints."""

    name: str | None = None
    extension: str | None = None
    min_size: int | None = None
    max_size: int | None = None
    modified_after: float | None = None
    modified_before: float | None = None

    def matches(self, path: Path, stat: os.stat_result) -> bool:
        if self.name and self.name not in path.name.casefold():
            return False
        if self.extension and path.suffix.casefold() != self.extension:
            return False
        return _in_range(stat.st_size, self.min_size, self.max_size) and _in_range(
            stat.st_mtime, self.modified_after, self.modified_before
        )


def _normalise_extension(extension: str | None) -> str | None:
    return "." + extension.lstrip(".").casefold() if extension else None


def _direct_files(root: Path) -> Iterator[Path]:
    """Yield regular, non-symlink files directly inside ``root``."""
    for path in root.iterdir():
        if not path.is_symlink() and path.is_file():
            yield path


def _file_entry(path: Path, file_filter: _FileFilter) -> dict | None:
    """Describe ``path`` if it passes the filter; None if filtered out or unreadable."""
    try:
        stat = path.stat()
    except OSError:
        return None
    if not file_filter.matches(path, stat):
        return None
    return {
        "name": path.name,
        "path": str(path),
        "size": stat.st_size,
        "modified": stat.st_mtime,
    }


def _sort_and_limit(found: list[dict], sort_by: str, limit: int) -> list[dict]:
    sort_key = sort_by if sort_by in {"name", "size", "modified"} else "modified"
    return sorted(
        found,
        key=lambda item: item[sort_key],
        reverse=sort_key == "modified",
    )[: _result_limit(limit)]


def search_files(
    directory: str | os.PathLike[str],
    name: str | None = None,
    extension: str | None = None,
    modified_after: float | None = None,
    modified_before: float | None = None,
    min_size: int | None = None,
    max_size: int | None = None,
    recursive: bool = True,
    sort_by: str = "modified",
    limit: int = 20,
) -> list[dict]:
    """Find files matching optional name, type, date and size constraints."""
    root = _safe_root(directory)
    file_filter = _FileFilter(
        name=name.casefold() if name else None,
        extension=_normalise_extension(extension),
        min_size=min_size,
        max_size=max_size,
        modified_after=modified_after,
        modified_before=modified_before,
    )
    candidates = _walk(root) if recursive else _direct_files(root)
    entries = (_file_entry(path, file_filter) for path in candidates)
    found = [entry for entry in entries if entry is not None]
    return _sort_and_limit(found, sort_by, limit)


def search_folders(
    directory: str | os.PathLike[str], query: str = "", limit: int = 20
) -> list[str]:
    """Find folder paths, with bounded traversal and no symlink following."""
    root = _safe_root(directory)
    query_filter = query.casefold()
    matching = (
        str(Path(current) / name)
        for current, dirs, _ in _bounded_walk(root)
        for name in dirs
        if query_filter in name.casefold()
    )
    return list(islice(matching, _result_limit(limit)))


def _text_preview(path: Path) -> str | None:
    """Whitespace-collapsed preview of a text file, or None if it can't be read."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return " ".join(text.split())[:TEXT_PREVIEW_LENGTH]


def _summarize_file(path: Path) -> str:
    stat = path.stat()
    details = [
        f"File: {path.name}",
        f"Location: {path.parent}",
        f"Type: {path.suffix or 'no extension'}",
        f"Size: {stat.st_size:,} bytes",
    ]
    if path.suffix.casefold() in TEXT_PREVIEW_SUFFIXES and stat.st_size <= TEXT_PREVIEW_LIMIT:
        preview = _text_preview(path)
        if preview is not None:
            details.append("Text preview: " + preview)
    return "\n".join(details)


def _summarize_folder(path: Path) -> str:
    counts: defaultdict[str, int] = defaultdict(int)
    total_size = 0
    examples: list[str] = []
    for item in _walk(path):
        try:
            counts[item.suffix.casefold() or "[no extension]"] += 1
            total_size += item.stat().st_size
            if len(examples) < MAX_SUMMARY_EXAMPLES:
                examples.append(item.name)
        except OSError:
            continue

    file_types = ", ".join(
        f"{extension}: {count}" for extension, count in sorted(counts.items())
    ) or "No files"
    return (
        f"Folder: {path}\n"
        f"Files: {sum(counts.values())}\n"
        f"Total size: {total_size:,} bytes\n"
        f"File types: {file_types}\n"
        f"Examples: {', '.join(examples) if examples else 'None'}"
    )


def summarize_path(path: str | os.PathLike[str]) -> str:
    """Return a concise summary of a file or directory without following links."""
    raw = Path(path).expanduser()
    if _has_symlink_component(raw):
        return "I won't inspect a symbolic link."

    try:
        resolved = raw.resolve(strict=True)
    except (OSError, RuntimeError):
        return f"I couldn't find {raw}."

    try:
        if resolved.is_file():
            return _summarize_file(resolved)
        if resolved.is_dir():
            return _summarize_folder(resolved)
        return f"{resolved} is not a regular file or folder."
    except OSError:
        return f"I couldn't inspect {resolved}."
