"""Validate required third-party packages before starting the backend.

This module intentionally uses only the Python standard library so it can run
before application dependencies have been imported.
"""

from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Dependency:
    distribution: str
    import_name: str


REQUIRED_DEPENDENCIES = (
    Dependency("requests", "requests"),
    Dependency("rivescript", "rivescript"),
    Dependency("rapidfuzz", "rapidfuzz"),
)


def find_missing_dependencies() -> tuple[Dependency, ...]:
    """Return required packages whose importable modules are unavailable."""
    missing = []
    for dependency in REQUIRED_DEPENDENCIES:
        try:
            available = importlib.util.find_spec(dependency.import_name) is not None
        except (ImportError, ValueError, AttributeError):
            available = False
        if not available:
            missing.append(dependency)
    return tuple(missing)


def _show_error(message: str) -> None:
    """Show a GUI error for hidden Windows launches, with portable fallbacks."""
    title = "Hugin - Missing Python Dependencies"
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, title, 0x10)
            return
        except Exception:
            pass

    try:
        import tkinter
        from tkinter import messagebox

        root = tkinter.Tk()
        root.withdraw()
        try:
            messagebox.showerror(title, message, parent=root)
        finally:
            root.destroy()
    except Exception:
        print(message, file=sys.stderr)


def ensure_dependencies() -> bool:
    """Report missing required packages and return whether startup may continue."""
    missing = find_missing_dependencies()
    if not missing:
        return True

    package_list = "\n".join(f"  - {item.distribution}" for item in missing)
    message = (
        "Hugin cannot start because required Python packages are missing:\n\n"
        f"{package_list}\n\n"
        "Install the project dependencies from the Desktop-Observer folder with:\n\n"
        "python -m pip install -r requirements.txt\n\n"
        "Then restart Hugin. No packages have been installed or changed."
    )
    _show_error(message)
    return False
