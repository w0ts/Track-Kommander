"""macOS privacy-permission checks shared across the UI and the drag pipeline.

Two TCC permissions gate Track Kommander's automation:

* **Accessibility** — required for the synthesized Quartz mouse drags that load
  tracks onto Traktor's decks (``CGEventPost``) and for keyboard injection into
  the browser search field. Without it ``CGEventPost`` *silently* no-ops, so the
  drag appears to do nothing at all.
* **Screen Recording** — required for ``CGWindowListCreateImage`` (the
  deck-letter calibration screenshot). Without it the API returns a blank image.
macOS scopes these grants to the exact signed binary, so a rebuilt / re-signed
app bundle starts ungranted even if a previous build was authorised. Detect the
state up front and point the user at the right Privacy pane instead of letting
the feature fail mysteriously.
"""

from __future__ import annotations

import ctypes
import logging
import subprocess
import sys

from core import platform_modules

_log = logging.getLogger(__name__)

# These TCC permissions exist only on macOS. On Windows/Linux there is no
# equivalent gate — synthesized input (SendInput) and window capture
# (grabWindow) work without any user grant — so the checks report "granted"
# and the request/open helpers are no-ops. Keeping the same API surface lets
# the shared UI and drag pipeline call them unconditionally.
_IS_MAC = sys.platform == "darwin"

# System Settings deep-links for the relevant Privacy panes.
_ACCESSIBILITY_PANE = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
)
_SCREEN_RECORDING_PANE = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
)


# ── Accessibility ────────────────────────────────────────────────────────────


def accessibility_granted() -> bool:
    """Return True if the app holds macOS Accessibility permission.

    Uses ``AXIsProcessTrusted`` which checks without prompting.
    """
    if not _IS_MAC:
        return True
    try:
        ax = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        ax.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(ax.AXIsProcessTrusted())
    except OSError:
        return False


def request_accessibility() -> bool:
    """Trigger the macOS Accessibility prompt and register the app in TCC.

    Uses ``AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: true})``.
    Side effects:
      * First call ever: shows the system "Open System Settings" prompt and
        adds the app to *Privacy → Accessibility* (initially unchecked).
      * Subsequent calls while still ungranted: no prompt, just returns False —
        the user must flip the toggle in System Settings.
    Returns the current granted state after the call.
    """
    if not _IS_MAC:
        return True
    try:
        cf = platform_modules.core_foundation()
        ax = platform_modules.application_services()
        opts = cf.CFDictionaryCreate(
            None,
            [ax.kAXTrustedCheckOptionPrompt],
            [cf.kCFBooleanTrue],
            1,
            cf.kCFTypeDictionaryKeyCallBacks,
            cf.kCFTypeDictionaryValueCallBacks,
        )
        return bool(ax.AXIsProcessTrustedWithOptions(opts))
    except (ImportError, AttributeError):
        return accessibility_granted()


def open_accessibility_settings() -> None:
    """Open *System Settings → Privacy & Security → Accessibility*."""
    _open_pane(_ACCESSIBILITY_PANE)


# ── Screen Recording ─────────────────────────────────────────────────────────


def screen_recording_granted() -> bool:
    """Return True if the app holds macOS Screen Recording permission.

    Uses ``CGPreflightScreenCaptureAccess`` which checks without prompting.
    """
    if not _IS_MAC:
        return True
    try:
        cg = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
        )
        cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        return bool(cg.CGPreflightScreenCaptureAccess())
    except (OSError, AttributeError):
        return False


def request_screen_recording() -> bool:
    """Trigger the macOS Screen Recording prompt and register the app in TCC.

    ``CGRequestScreenCaptureAccess`` adds the app to *Privacy → Screen & System
    Audio Recording* and shows the system prompt the first time. Returns the
    granted state after the call (False on first call — macOS needs the user to
    flip the toggle and re-launch the app).
    """
    if not _IS_MAC:
        return True
    try:
        cg = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
        )
        cg.CGRequestScreenCaptureAccess.restype = ctypes.c_bool
        return bool(cg.CGRequestScreenCaptureAccess())
    except (OSError, AttributeError):
        return screen_recording_granted()


def open_screen_recording_settings() -> None:
    """Open *System Settings → Privacy & Security → Screen Recording*."""
    _open_pane(_SCREEN_RECORDING_PANE)


# ── internals ────────────────────────────────────────────────────────────────


def _open_pane(url: str) -> None:
    try:
        subprocess.Popen(["open", url])
    except OSError:
        _log.exception("permissions: failed to open System Settings pane %s", url)
