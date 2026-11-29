"""What libtk posts from inside Traktor, read and turned into signals.

Everything here has crossed over HTTP, after the 200 has already gone back: a value can be missing, the wrong type or NaN, and an exception
is seen by nobody — it just drops every signal the post would have carried.
So each field is read forgivingly, and what names a deck or ends up in the
settings is checked first (:mod:`workers.webhook_guard`).
"""

from __future__ import annotations

import json
import logging
import re
import urllib.parse

from core.features import BY_KEY
from ui.band_extensions import SLOTS
from ui.band_pages import BAND_PAGES
from workers.webhook_guard import clean_for_log

log = logging.getLogger("webhook")
request_log = logging.getLogger("webhook.requests")

# The buttons libtk's native band inside Traktor can report (POST /uiAction).
#: A click on the native page libtk draws (tk_nlist.mm): a tree item or a row with its mouse
#: button, or one of its two buttons.
_NL_ACTION = re.compile(r"NL:(?:TREE|ROW):\d{1,6}:[12]|NL:(?:LINK|NEW)")

UI_ACTIONS = frozenset(
    {
        "A",
        "B",
        "C",
        "D",
        "SETTINGS",
        "LIB",
        "AUTO",
        "KOMMANDER",
        "MATCHING",
        "BAND",
        "STATS",
        "LIST",
        *BAND_PAGES,
        *SLOTS,  # libtk's spare buttons, an add-on's (ui.band_extensions)
    }
)


def _text(value) -> str:
    """A text field read off a post: stripped, and empty when absent.

    Whatever arrived is made text. A number where a title should be used to
    raise, and the whole post went with it.
    """
    return "" if value is None else str(value).strip()


def _num(value, default: float | None) -> float | None:
    """A number read off a post, or *default* when it isn't one.

    Same forgiving reading as :func:`semitones_from_adjust`: the value crossed
    a socket and may be missing, a string, or NaN. Posts are
    handled after the 200 has gone back, so raising here would silently drop
    every other signal the post carries.
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number:  # NaN
        return default
    return number


#: What one semitone is worth to ``app.traktor.decks.N.track.key.adjust``.
#: The property is normalised, not a semitone count: 1.0 is the full twelve
#: semitones, so one is a twelfth. Measured on a real deck — sending 1.0
#: moved it an octave, and a sixth moved it two semitones.
SEMITONE = 1.0 / 12.0


def key_adjust_value(semitones: int) -> float:
    """A semitone shift as Traktor's Key knob wants it."""
    return 0.0 if not semitones else semitones * SEMITONE


def semitones_from_adjust(value) -> int:
    """How far a deck's Key knob is turned, read back from Traktor.

    The inverse of :func:`key_adjust_value`, and deliberately forgiving: the
    reading can be missing, a string, or a NaN, and none of those mean
    "transposed".
    """
    try:
        raw = float(value)
    except (TypeError, ValueError):
        return 0
    if raw != raw:  # NaN: not a knob position
        return 0
    return max(-12, min(12, round(raw / SEMITONE)))


def handle_post(watcher, path: str, body: str) -> None:
    """Act on one post: emit *watcher*'s signals for what it carries."""
    try:
        data = json.loads(body)
    except (json.JSONDecodeError, ValueError):
        try:
            data = dict(urllib.parse.parse_qsl(body))
        except Exception:
            data = {}
    if not isinstance(data, dict):
        # Valid JSON that is not an object — a list, a number. Every
        # route below reads fields by name.
        request_log.debug("POST %s: body is not an object", path)
        return

    # ── /show ─────────────────────────────────────────────────────────────
    # libtk posts this when the user clicks the "Track Kommander" entry in
    # Traktor's own browser tree. Raise our window.
    if path == "/show":
        log.info("show requested (native opener)")
        watcher.show_requested.emit()
        return

    # ── /nativeTrack ──────────────────────────────────────────────────────
    # Track metadata libtk read straight from Traktor's C++ (MediaItem getters).
    # `source` says where it came from ("deckLoad" when a track was loaded to a
    # deck, "browse" when a row rendered).
    if path == "/nativeTrack":
        info = {
            "title": _text(data.get("title")),
            "artist": _text(data.get("artist")),
            "bpm": _num(data.get("bpm"), 0.0),
            "deck": _text(data.get("deck")).upper(),  # "A".."D" when a deck loaded, else ""
            "source": _text(data.get("source")),
        }
        log.info(
            "nativeTrack  [%s]  deck=%s  bpm=%.2f  %s – %s",
            clean_for_log(info["source"]),
            clean_for_log(info["deck"]) or "-",
            info["bpm"] or 0.0,
            clean_for_log(info["artist"]),
            clean_for_log(info["title"]),
        )
        watcher.native_track.emit(info)
        return

    # ── /uiAction ─────────────────────────────────────────────────────────
    # A click on one of the buttons libtk draws in its band inside Traktor's
    # browser (A–D pick the source deck; SETTINGS, LIB, AUTO mirror the side
    # buttons). Only the known names go on: the value drives the UI.
    if path == "/uiAction":
        action = _text(data.get("action")).upper()
        if action.startswith("CARD:"):
            # A matching card in the band: the axis key must be one TK knows.
            key = action[5:].lower()
            if key not in BY_KEY:
                request_log.debug("POST /uiAction: unknown card %s", clean_for_log(key))
                return
            action = f"CARD:{key}"
        elif action.startswith("NL:"):
            # The native page drawn by libtk: a tree item, a row (button 1/2), or its buttons.
            if not _NL_ACTION.fullmatch(action):
                request_log.debug("POST /uiAction: bad native action %s", clean_for_log(action))
                return
        elif action not in UI_ACTIONS:
            request_log.debug("POST /uiAction: unknown action %s", clean_for_log(action))
            return
        log.info("uiAction  %s", action)
        watcher.ui_action.emit(action)
        return

    # ── /uiCard ───────────────────────────────────────────────────────────
    # A matching card's slider was set or dragged inside Traktor's band:
    # {"key": axis, "field": "value" | "strength", "value": 0–100}.
    if path == "/uiCard":
        key = _text(data.get("key")).lower()
        field = _text(data.get("field")).lower()
        number = _num(data.get("value"), None)
        if key not in BY_KEY or field not in ("value", "strength") or number is None:
            request_log.debug("POST /uiCard: rejected %s", clean_for_log(str(data)[:80]))
            return
        watcher.ui_card.emit(key, field, int(max(0, min(100, number))))
        return

    request_log.debug("unhandled POST path: %s", clean_for_log(path))
