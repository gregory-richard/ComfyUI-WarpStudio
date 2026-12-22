"""Showing a file in the file manager, with its window brought to the front on Windows."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional


def reveal_command(path: Path, platform: str) -> list:
    """The file manager command that shows ``path`` (an argument list, run without a shell)."""
    if platform.startswith("win"):
        # Explorer reads "/select," and the path as one switch; the path stays its own argument.
        return ["explorer", "/select,", str(path)]
    if platform == "darwin":
        return ["open", "-R", str(path)]
    return ["xdg-open", str(Path(path).parent)]


def launch_detached(command: list) -> None:
    """Start the file manager and don't wait for it; on Windows, bring its window to the front."""
    before = _explorer_windows() if sys.platform.startswith("win") else None
    subprocess.Popen(  # noqa: S603 - fixed program, path from the job's own results
        command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    if before is not None and len(command) >= 3:
        folder = Path(command[-1]).parent.name
        threading.Thread(target=_focus_explorer, args=(before, folder), daemon=True).start()


def _explorer_windows() -> Optional[dict]:
    """Explorer's open folder windows, {hwnd: title}; None where that can't be read."""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        found: dict = {}
        enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def visit(hwnd, _param):
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, name, 64)
            if name.value == "CabinetWClass":
                length = user32.GetWindowTextLengthW(hwnd)
                title = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, title, length + 1)
                found[int(hwnd or 0)] = title.value
            return True

        user32.EnumWindows(enum_proc(visit), 0)
        return found
    except Exception:  # noqa: BLE001 - focusing is a nicety; the folder opens anyway
        return None


def _focus_explorer(before: dict, folder: str, timeout: float = 3.0) -> None:
    """Bring the Explorer window that just opened ``folder`` to the front.

    Windows keeps a window started by a background process (ComfyUI) behind the
    browser; joining the foreground window's input for a moment lets this one
    take the focus. Explorer may also reuse a window it already had open.
    """
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        for name in ("SetForegroundWindow", "BringWindowToTop", "IsIconic"):
            getattr(user32, name).argtypes = [wintypes.HWND]
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]

        user32.IsWindowVisible.argtypes = [wintypes.HWND]

        # "anima - File Explorer", or "anima and 2 more tabs - File Explorer".
        wanted = folder.lower()

        def names_folder(title: str) -> bool:
            title = title.lower()
            return title == wanted or title.startswith(wanted + " - ") or title.startswith(wanted + " and ")

        # A new window starts as an empty "File Explorer" frame; it can only take
        # the focus once it shows the folder.
        deadline = time.monotonic() + timeout
        target = None
        fallback = None
        while time.monotonic() < deadline:
            time.sleep(0.1)
            now = _explorer_windows() or {}
            fresh = [hwnd for hwnd in now if hwnd not in before]
            named = [hwnd for hwnd in fresh if names_folder(now[hwnd]) and user32.IsWindowVisible(hwnd)]
            if named:
                target = named[0]
                break
            fallback = fallback or (fresh[0] if fresh else None)
        if target is None:
            # No new window: Explorer may have opened the folder in a window it had open.
            now = _explorer_windows() or {}
            target = fallback or next((hwnd for hwnd, title in now.items() if names_folder(title)), None)
        if target is None:
            return
        for _attempt in range(5):
            foreground = user32.GetForegroundWindow()
            if foreground and int(foreground) == int(target):
                return
            other = user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
            this = kernel32.GetCurrentThreadId()
            attached = bool(other and other != this and user32.AttachThreadInput(this, other, True))
            try:
                if user32.IsIconic(target):
                    user32.ShowWindow(target, 9)  # SW_RESTORE
                user32.BringWindowToTop(target)
                user32.SetForegroundWindow(target)
            finally:
                if attached:
                    user32.AttachThreadInput(this, other, False)
            time.sleep(0.2)
    except Exception:  # noqa: BLE001 - focusing is a nicety; the folder is open anyway
        return
