"""WebhookWatcher — the loopback HTTP server libtk posts to from inside Traktor.

The watcher: its thread, its signals, and where deck commands go (the native
sink, :meth:`WebhookWatcher.attach_native`). The rest of the server is beside it —

* :mod:`workers.webhook_server`: the sockets and the request handler;
* :mod:`workers.webhook_guard`: what a request must look like to be served;
* :mod:`workers.webhook_posts`: what a post means.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from core.constants import WEBHOOK_PORT
from core.prefs import AUTOMATION_MODE, RAMP_BARS
from workers.webhook_posts import SEMITONE, _num, handle_post, key_adjust_value
from workers.webhook_server import (
    _PROBE_PATH,
    _SHUTDOWN_POLL_S,
    REQUEST_TIMEOUT_S,
    _make_handler,
    _ReuseServer,
    port_holder,
)

#: Everything that used to live in this module is still reachable from it.
__all__ = [
    "REQUEST_TIMEOUT_S",
    "SEMITONE",
    "WebhookWatcher",
    "_PROBE_PATH",
    "_ReuseServer",
    "_make_handler",
    "_num",
    "key_adjust_value",
    "port_holder",
]

# Set to True to log every incoming webhook request (debugging libtk's posts)
_DEBUG_WEBHOOK = False

# Follows the root level, so INFO diagnostics such as "webhook bound: …"
# reach log.log. It used to be clamped to WARNING, which hid those too.
log = logging.getLogger("webhook")
if _DEBUG_WEBHOOK:
    log.setLevel(logging.DEBUG)

# Per-request traces: kept out of even a verbose log unless _DEBUG_WEBHOOK asks.
request_log = logging.getLogger("webhook.requests")
request_log.setLevel(logging.DEBUG if _DEBUG_WEBHOOK else logging.INFO)

# Property probe diagnostics — inherits the root level.
probe_log = logging.getLogger("probe")


class _HeldPort:
    """How the server waits while another process holds its port.

    It looks again every few seconds, so it takes the port over soon after
    the other copy closes, but it must not write one error line each time:
    one run logged 9,600 of them (2026-11-06). It says so when the holder
    changes and then once a minute, and waits longer the longer it has been
    held, up to :attr:`MAX_DELAY_S`.
    """

    FIRST_DELAY_S = 5.0
    MAX_DELAY_S = 30.0
    REPEAT_LOG_S = 60.0

    def __init__(self) -> None:
        self.holder: str | None = None
        self.delay_s = self.FIRST_DELAY_S
        self._logged_at = float("-inf")

    def should_log(self, holder: str, now: float) -> bool:
        """True when this sighting of *holder* deserves a log line."""
        if holder != self.holder or now - self._logged_at >= self.REPEAT_LOG_S:
            self.holder = holder
            self._logged_at = now
            return True
        return False

    def waited(self) -> None:
        self.delay_s = min(self.delay_s * 2, self.MAX_DELAY_S)

    def clear(self) -> None:
        """The port is free: forget the wait."""
        self.holder = None
        self.delay_s = self.FIRST_DELAY_S
        self._logged_at = float("-inf")


class WebhookWatcher(QThread):
    track_changed = Signal(str)
    status = Signal(str)
    is_running = Signal(bool)
    deck_state = Signal(str, bool)  # deck letter, is_playing
    deck_loaded = Signal(str, dict)  # deck letter, full track info dict
    deck_on_air = Signal(str, float)  # deck letter, volume (0.0–1.0)
    deck_position = Signal(str, float)  # deck letter, playhead 0.0–1.0
    master_tempo = Signal(float)  # master clock BPM
    traktor_ping = Signal()  # Traktor's deck state was heard (workers.native_deck_state)
    deck_phase = Signal(str, float)  # deck, beat phase against the master clock
    deck_key_adjust = Signal(str, int)  # deck, Key-knob position in semitones
    deck_tempo = Signal(str, float)  # deck, BPM it plays at (pitch included)
    show_requested = Signal()  # native opener (libtk) asked us to raise the window
    native_track = Signal(dict)  # track metadata read via libtk's native C++ calls
    ui_action = Signal(str)  # a button in libtk's native band inside Traktor was clicked
    ui_card = Signal(
        str, str, int
    )  # a card slider moved in Traktor: axis key, "value"/"strength", 0–100

    # Inside Traktor (integrated mode) commands are carried out by direct calls and
    # deck state comes from Traktor's own change callbacks: see attach_native().
    _command_sink: Callable[[dict], None] | None = None
    native_state: bool = False

    def __init__(self, port: int = WEBHOOK_PORT, parent=None):
        super().__init__(parent)
        self.port = port
        self._stop = False
        self._server: _ReuseServer | None = None

    def attach_native(self, sink: Callable[[dict], None]) -> None:
        """Send every deck command to *sink*: direct calls into Traktor (libtk).

        Without a sink (TK running outside Traktor) commands have nowhere to go.
        """
        self._command_sink = sink
        self.native_state = True

    def stop(self) -> None:
        self._stop = True
        # Read once: run() clears it on its way out, from its own thread.
        server = self._server
        if server:
            server.shutdown()

    def queue_load(
        self, path: str, deck: str, skip_load: bool = False, transpose: int | None = None
    ) -> None:
        """Load *path* onto *deck*, with the automation the settings ask for.

        *transpose* is the Key-knob shift in semitones this match needs — the
        number the Key-T column shows — or None when the Key axis is not in
        Key-T mode, in which case the knob is left exactly as the DJ set it.

        Within Key-T, 0 is sent rather than omitted: a deck keeps whatever
        transpose it was last left on, so a track that needs none has to say
        so or it inherits the previous one.

        When ``skip_load`` is True the track is already on the deck, so only
        the automation steps run (mute / cue / sync+play / AutoMix).
        """
        semitones = None if transpose is None else max(-12, min(12, int(transpose)))
        search = Path(path).stem  # the file's name, for the log of the native sink
        mode = AUTOMATION_MODE.get()
        ramp_bars = RAMP_BARS.get()
        play = mode != "off"
        mute = mode != "off"  # always mute before load so ramp starts from 0
        cue = mode != "off"
        raise_vol = mode in ("automix", "auto")
        cmd = {
            "action": "load",
            "deck": deck,
            "search": search,
            "path": path,
            "play": play,
            "mute": mute,
            "cue": cue,
            "automix": raise_vol,
            "skip_load": skip_load,
            "ramp_bars": ramp_bars,
            "transpose": semitones,
            "key_adjust": (None if semitones is None else key_adjust_value(semitones)),
        }
        log.debug(
            "queue_load  deck=%s  mode=%s  skip_load=%s  ramp_bars=%d  path=%s",
            deck,
            mode,
            skip_load,
            ramp_bars,
            path,
        )
        self._enqueue(cmd)

    def queue_stop(self, deck: str) -> None:
        """Stop *deck*."""
        cmd = {"action": "stop", "deck": deck}
        log.debug("queue_stop  deck=%s", deck)
        self._enqueue(cmd)

    def queue_mute(self, deck: str) -> None:
        """Set the mixer channel fader for *deck* to zero.

        A ``load`` with ``skip_load=True`` and ``play=cue=automix=False``
        drives only the channel-mute step: no track is loaded, no PFL is
        touched, no playback is started.
        """
        cmd = {
            "action": "load",
            "deck": deck,
            "search": "",
            "path": "",
            "play": False,
            "mute": True,
            "cue": False,
            "automix": False,
            "skip_load": True,
            "ramp_bars": 0,
        }
        log.debug("queue_mute  deck=%s", deck)
        self._enqueue(cmd)

    def queue_play(self, deck: str) -> None:
        """Play *deck*."""
        cmd = {"action": "play", "deck": deck}
        log.debug("queue_play  deck=%s", deck)
        self._enqueue(cmd)

    def queue_cancel_automix(self) -> None:
        """Cancel any fader/EQ ramp in progress."""
        log.debug("queue_cancel_automix")
        self._enqueue({"action": "cancel_automix"})

    def queue_hotcue(self, deck: str, index: int) -> None:
        """Trigger hotcue *index* (1–8) on *deck* (A/B/C/D)."""
        cmd = {"action": "hotcue", "deck": deck, "index": int(index)}
        log.debug("queue_hotcue  deck=%s  idx=%d", deck, index)
        self._enqueue(cmd)

    def queue_beatjump(self, deck: str, value: int) -> None:
        """Beat-jump *deck* (A/B/C/D) by ``value`` (JumpSize enum code).

        Common values (see Traktor's qml/Defines/JumpSize.qml):
          -10 → back 8 beats,   +10 → fwd 8 beats
          -11 → back 16 beats,  +11 → fwd 16 beats
        """
        cmd = {"action": "beatjump", "deck": deck, "value": int(value)}
        log.debug("queue_beatjump  deck=%s  value=%d", deck, value)
        self._enqueue(cmd)

    def queue_sync(self, deck: str | None = None, enabled: bool = True) -> None:
        """Arm (or disarm) Traktor's Sync on one deck, or on every deck.

        Traktor has no global Sync — it is a per-deck button with no way to
        arm them all, not even from a mapping. Writing each deck's
        ``sync.enabled`` is the same thing pressing the
        button does, which is how Kommander offers the switch Traktor does
        not. ``deck=None`` means all four.
        """
        cmd: dict = {"action": "sync", "enabled": bool(enabled)}
        if deck:
            cmd["deck"] = deck
        log.debug("queue_sync  deck=%s  enabled=%s", deck or "all", enabled)
        self._enqueue(cmd)

    def request_resync(self) -> None:
        """Ask for the full deck/channel state again (Settings offers it)."""
        if self._command_sink is not None:
            self._command_sink({"action": "resync"})

    def _enqueue(self, cmd: dict) -> None:
        """Hand *cmd* to the native sink; without one it cannot reach Traktor."""
        if self._command_sink is not None:
            self._command_sink(cmd)
            return
        log.warning("command %s dropped: TK is not running inside Traktor", cmd.get("action"))

    def run(self) -> None:
        Handler = _make_handler(self)

        _RETRY_DELAY_S = 5  # seconds between restart attempts after a crash
        held = _HeldPort()

        while not self._stop:
            if held.holder is None:  # while the port stays held, say it once
                log.info("starting webhook server on port %d", self.port)

            # Ask before binding, because binding will not tell us. With
            # SO_REUSEADDR a second instance binds happily while the first
            # keeps every request, and the only symptom is a server that
            # says "listening" and never receives anything. That cost an
            # afternoon once: a copy running from the IDE held the port
            # while the installed app reported itself healthy.
            holder = port_holder(self.port)
            if holder is not None:
                if held.should_log(holder, time.monotonic()):
                    log.error("port %d is already held by %s — not binding", self.port, holder)
                self.status.emit(
                    f"Port {self.port} is already in use by {holder} — "
                    f"close it, or change the port in Settings"
                )
                self.is_running.emit(False)
                for _ in range(int(held.delay_s * 10)):
                    if self._stop:
                        break
                    self.msleep(100)
                held.waited()
                continue
            held.clear()

            try:
                with _ReuseServer(("127.0.0.1", self.port), Handler) as server:
                    self._server = server
                    # Log the socket we actually got. SO_REUSEADDR means a bind
                    # can succeed while a previous process still holds the port,
                    # so "listening" alone doesn't prove we receive anything —
                    # this line is what to compare across a working and a
                    # non-working start order.
                    log.info(
                        "webhook bound: socket=%s fd=%d pid=%d",
                        server.server_address,
                        server.fileno(),
                        os.getpid(),
                    )
                    self.status.emit(f"Webhook server listening on port {self.port}")
                    self.is_running.emit(True)
                    server.serve_forever(poll_interval=_SHUTDOWN_POLL_S)
                    # serve_forever() returned normally → stop() was called
            except OSError as exc:
                if self._stop:
                    break
                log.error("webhook server error: %s — retrying in %ds", exc, _RETRY_DELAY_S)
                self.status.emit(f"Webhook error: {exc} — retrying in {_RETRY_DELAY_S}s…")
                self.is_running.emit(False)
                # Sleep in small increments so stop() can interrupt quickly
                for _ in range(_RETRY_DELAY_S * 10):
                    if self._stop:
                        break
                    self.msleep(100)
                continue  # try binding again
            finally:
                self._server = None

            break  # clean shutdown requested — exit loop

        log.info("webhook server stopped")
        self.is_running.emit(False)

    def _handle_post(self, path: str, body: str) -> None:
        handle_post(self, path, body)
