"""Type a search into Traktor's browser search field (macOS, no focus steal).

Used by Now Playing to pre-search the selected track. It was in
:mod:`workers.webhook` beside the D2 bridge's load path, which is gone.
"""

from __future__ import annotations

import logging
import threading

from core import traktor_process

log = logging.getLogger("webhook")


def traktor_search(search: str) -> None:
    """Pre-fill Traktor's browser search field.

    Uses CGEventPostToPid (no focus steal, requires pyobjc).
    No-op when dependencies are absent.

    pyobjc modules are pre-loaded here on the main thread to avoid an
    ImportError when AppKit/Quartz are first imported from a background thread
    while PySide6 already owns the Cocoa run loop.
    """
    try:
        import AppKit  # noqa: F401
        import Quartz  # noqa: F401
    except ImportError as e:
        log.warning("traktor_search: pyobjc not available — %s", e)
        return
    log.debug("traktor_search: %r", search)
    threading.Thread(target=_traktor_search_worker, args=(search,), daemon=True).start()


def _traktor_search_worker(search: str) -> None:
    try:
        _traktor_search_pyobjc(search)
    except Exception as exc:
        log.warning("traktor_search: %s", exc)


def _traktor_pid() -> int:
    """Return Traktor's PID, or raise RuntimeError if not running."""
    found = traktor_process.first_app()
    if found is None:
        raise RuntimeError("Traktor is not running")
    return found[0]


def _traktor_search_pyobjc(search: str) -> None:
    """Fill Traktor's browser search field without stealing window focus.

    Uses CGEventPostToPid to inject Cmd+F / Cmd+A then types each character
    directly via CGEventKeyboardSetUnicodeString.  No clipboard is touched.

    Key sequence:
      Cmd+F  — focus / open Traktor's browser search field
      Cmd+A  — select any existing text
      type   — each character injected directly into Traktor's event queue
    """
    import time

    import Quartz as Q

    pid = _traktor_pid()

    src = Q.CGEventSourceCreate(Q.kCGEventSourceStateHIDSystemState)
    cmd = Q.kCGEventFlagMaskCommand

    def post(keycode: int, flags: int = 0) -> None:
        for down in (True, False):
            ev = Q.CGEventCreateKeyboardEvent(src, keycode, down)
            if flags:
                Q.CGEventSetFlags(ev, flags)
            Q.CGEventPostToPid(pid, ev)

    post(3, cmd)  # Cmd+F  — focus browser search field
    time.sleep(0.15)  # give Traktor time to open/focus the field
    post(0, cmd)  # Cmd+A  — select all existing text
    for char in search:
        for down in (True, False):
            ev = Q.CGEventCreateKeyboardEvent(src, 0, down)
            Q.CGEventKeyboardSetUnicodeString(ev, 1, char)
            Q.CGEventPostToPid(pid, ev)
    log.debug("traktor_search: Cmd+F/A + typed %d chars → pid=%d", len(search), pid)
