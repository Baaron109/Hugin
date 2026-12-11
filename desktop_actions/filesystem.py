"""Read-only filesystem inspection with bounded, symlink-safe traversal."""

from __future__ import annotations

import os
from collections import defaultdict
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


def _walk(root: str | os.PathLike[str], max_files: int = MAX_WALK_FILES) -> Iterator[Path]:
    """Yield regular files without following symlinks or unbounded file trees."""
    directory = _safe_root(root)
    file_limit = max(0, int(max_files))
    visited_files = 0
    visited_directories = 0

    for current, dirs, filenames in os.walk(directory, followlinks=False):
        dirs[:] = [
            name
            for name in dirs
            if name.casefold() not in SKIP_DIRS
            and not (Path(current) / name).is_symlink()
        ]
        visited_directories += len(dirs)
        if visited_directories > MAX_WALK_DIRECTORIES:
            return

        for filename in filenames:
            path = Path(current) / filename
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                if visited_files >= file_limit:
                    return
                visited_files += 1
                yield path
            except OSError:
                continue


def _result_limit(limit: int) -> int:
    try:
        return max(1, min(int(limit), MAX_RESULTS))
    except (TypeError, ValueError):
        return 20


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
    name_filter = name.casefold() if name else None
    extension_filter = (
        "." + extension.lstrip(".").casefold() if extension else None
    )
    iterator = (
        _walk(root)
        if recursive
        else (
            path
            for path in root.iterdir()
            if not path.is_symlink() and path.is_file()
        )
    )

    found = []
    for path in iterator:
        try:
            stat = path.stat()
            if name_filter and name_filter not in path.name.casefold():
                continue
            if extension_filter and path.suffix.casefold() != extension_filter:
                continue
            if min_size is not None and stat.st_size < min_size:
                continue
            if max_size is not None and stat.st_size > max_size:
                continue
            if modified_after is not None and stat.st_mtime < modified_after:
                continue
            if modified_before is not None and stat.st_mtime > modified_before:
                continue

            found.append(
                {
                    "name": path.name,
                    "path": str(path),
                    "size": stat.st_size,
                    "modified": stat.st_mtime,
                }
            )
        except OSError:
            continue

    sort_key = sort_by if sort_by in {"name", "size", "modified"} else "modified"
    return sorted(
        found,
        key=lambda item: item[sort_key],
        reverse=sort_key == "modified",
    )[: _result_limit(limit)]


def search_folders(
    directory: str | os.PathLike[str], query: str = "", limit: int = 20
) -> list[str]:
    """Find folder paths, with bounded traversal and no symlink following."""
    root = _safe_root(directory)
    query_filter = query.casefold()
    result_limit = _result_limit(limit)
    matches: list[str] = []
    visited_directories = 0

    for current, dirs, _ in os.walk(root, followlinks=False):
        dirs[:] = [
            name
            for name in dirs
            if name.casefold() not in SKIP_DIRS
            and not (Path(current) / name).is_symlink()
        ]
        visited_directories += len(dirs)
        if visited_directories > MAX_WALK_DIRECTORIES:
            break

        for name in dirs:
            if not query_filter or query_filter in name.casefold():
                matches.append(str(Path(current) / name))
                if len(matches) >= result_limit:
                    return matches
    return matches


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
            stat = resolved.stat()
            details = [
                f"File: {resolved.name}",
                f"Location: {resolved.parent}",
                f"Type: {resolved.suffix or 'no extension'}",
                f"Size: {stat.st_size:,} bytes",
            ]
            if (
                resolved.suffix.casefold() in {".txt", ".md", ".csv", ".log"}
                and stat.st_size <= TEXT_PREVIEW_LIMIT
            ):
                try:
                    preview = " ".join(
                        resolved.read_text(encoding="utf-8", errors="replace").split()
                    )[:TEXT_PREVIEW_LENGTH]
                    details.append("Text preview: " + preview)
                except OSError:
                    pass
            return "\n".join(details)

        if not resolved.is_dir():
            return f"{resolved} is not a regular file or folder."

        counts: defaultdict[str, int] = defaultdict(int)
        total_size = 0
        examples: list[str] = []
        for item in _walk(resolved):
            try:
                counts[item.suffix.casefold() or "[no extension]"] += 1
                total_size += item.stat().st_size
                if len(examples) < 12:
                    examples.append(item.name)
            except OSError:
                continue

        file_types = ", ".join(
            f"{extension}: {count}" for extension, count in sorted(counts.items())
        ) or "No files"
        return (
            f"Folder: {resolved}\n"
            f"Files: {sum(counts.values())}\n"
            f"Total size: {total_size:,} bytes\n"
            f"File types: {file_types}\n"
            f"Examples: {', '.join(examples) if examples else 'None'}"
        )
    except OSError:
        return f"I couldn't inspect {resolved}."
