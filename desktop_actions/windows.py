"""Windows window-management helpers with safe non-Windows fallbacks."""

from __future__ import annotations

import os


def _windows_api():
    """Load the Windows API lazily so importing this module is portable."""
    if os.name != "nt":
        return None

    import ctypes
    from ctypes import wintypes

    return ctypes, wintypes, ctypes.windll.user32


def list_windows() -> str:
    if os.name != "nt":
        return "Window listing is currently supported on Windows only."

    try:
        ctypes, wintypes, user32 = _windows_api()
        titles: list[str] = []

        def callback(hwnd, _):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True

            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            title = buffer.value.strip()
            if title:
                titles.append(title)
            return True

        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows(callback_type(callback), 0)
        if not titles:
            return "No titled windows found."
        return "Open windows:\n" + "\n".join(f"- {title}" for title in titles[:40])
    except (AttributeError, OSError, TypeError, ValueError) as exc:
        return f"Could not list windows: {exc}"


def minimize_all_windows() -> str:
    if os.name != "nt":
        return "Minimise-all is currently supported on Windows only."

    try:
        ctypes, wintypes, user32 = _windows_api()
        minimized = 0

        def callback(hwnd, _):
            nonlocal minimized
            if user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
                minimized += 1
            return True

        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows(callback_type(callback), 0)
        return f"Minimised {minimized} window(s)."
    except (AttributeError, OSError, TypeError, ValueError) as exc:
        return f"Could not minimise windows: {exc}"
