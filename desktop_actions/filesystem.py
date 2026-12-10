"""Read-only filesystem inspection."""
from pathlib import Path
from collections import defaultdict
import os

SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", "AppData", "$Recycle.Bin"}
MAX_WALK_FILES = 10000


def _safe_root(root):
    raw = Path(root).expanduser()
    if raw.is_symlink():
        raise ValueError("Symbolic-link roots are not supported.")
    p = raw.resolve(strict=True)
    if not p.is_dir():
        raise NotADirectoryError(str(p))
    return p


def _walk(root, max_files=MAX_WALK_FILES):
    root = _safe_root(root)
    seen = 0
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if d.casefold() not in SKIP_DIRS
                   and not (Path(current) / d).is_symlink()]
        for filename in files:
            p = Path(current) / filename
            try:
                if p.is_symlink() or not p.is_file():
                    continue
                seen += 1
                if seen > max_files:
                    return
                yield p
            except OSError:
                continue


def search_files(directory, name=None, extension=None, modified_after=None,
                 modified_before=None, min_size=None, max_size=None,
                 recursive=True, sort_by="modified", limit=20):
    root = _safe_root(directory)
    ext = ("." + extension.lstrip(".")).casefold() if extension else None
    found = []
    iterator = _walk(root) if recursive else (p for p in root.iterdir() if p.is_file() and not p.is_symlink())
    for path in iterator:
        try:
            stat = path.stat()
            if name and name.casefold() not in path.name.casefold(): continue
            if ext and path.suffix.casefold() != ext: continue
            if min_size is not None and stat.st_size < min_size: continue
            if max_size is not None and stat.st_size > max_size: continue
            if modified_after is not None and stat.st_mtime < modified_after: continue
            if modified_before is not None and stat.st_mtime > modified_before: continue
            found.append({"name": path.name, "path": str(path), "size": stat.st_size, "modified": stat.st_mtime})
        except OSError:
            continue
    key = "name" if sort_by == "name" else "size" if sort_by == "size" else "modified"
    return sorted(found, key=lambda x: x[key], reverse=(key == "modified"))[:max(1, min(limit, 100))]


def search_folders(directory, query="", limit=20):
    root = _safe_root(directory)
    matches = []
    visited = 0
    for current, dirs, _ in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if d.casefold() not in SKIP_DIRS and not (Path(current) / d).is_symlink()]
        visited += len(dirs)
        if visited > MAX_WALK_FILES: break
        for name in dirs:
            if not query or query.casefold() in name.casefold():
                matches.append(str(Path(current) / name))
                if len(matches) >= min(limit, 100): return matches
    return matches


def summarize_path(path):
    p = Path(path).expanduser().resolve()
    if not p.exists(): return f"I couldn't find {p}."
    if p.is_symlink(): return "I won't inspect a symbolic link."
    if p.is_file():
        stat = p.stat()
        details = [f"File: {p.name}", f"Location: {p.parent}", f"Type: {p.suffix or 'no extension'}", f"Size: {stat.st_size:,} bytes"]
        if p.suffix.casefold() in {".txt", ".md", ".csv", ".log"} and stat.st_size <= 200_000:
            try: details.append("Text preview: " + " ".join(p.read_text(encoding="utf-8", errors="replace").split())[:900])
            except OSError: pass
        return "\n".join(details)
    if not p.is_dir(): return f"{p} is not a regular file or folder."
    counts, total, sample = defaultdict(int), 0, []
    for item in _walk(p):
        try:
            counts[item.suffix.casefold() or "[no extension]"] += 1
            total += item.stat().st_size
            if len(sample) < 12: sample.append(item.name)
        except OSError: continue
    types = ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())) or "No files"
    return f"Folder: {p}\nFiles: {sum(counts.values())}\nTotal size: {total:,} bytes\nFile types: {types}\nExamples: {', '.join(sample) if sample else 'None'}"
