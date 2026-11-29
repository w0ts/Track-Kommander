"""Settings, Traktor tab: the CONNECTION group.

Whether Traktor and Kommander can talk: our webhook server, whether Traktor's
deck state is arriving (through libtk, inside Traktor), and on macOS the grants
that let Kommander act on Traktor. Also the folder openers other pages use, and
the setters MainWindow calls per message.

A mixin, not a widget: the rows are widgets of ``SettingsTab`` and the methods
read its ``self._settings``, so the page keeps the object lifetimes and signal
wiring it had as one class.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PySide6.QtWidgets import QGroupBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from core import applescript
from ui.settings_common import bridge_stats_text, log
from ui.style import T

#: Seconds without a message before the Traktor row says it went quiet.
QUIET_AFTER_S = 5.0

_IDLE = "#555577"


def traktor_row_text(received: int, last_age_s: float | None) -> tuple[bool, str, str]:
    """``(ok, summary, detail)`` for the Traktor row.

    "Never started" and "started then stopped" are different faults and get
    different answers.
    """
    if last_age_s is not None and last_age_s <= QUIET_AFTER_S:
        return (
            True,
            "Responding",
            f"{received:,} message(s) from Traktor, most recent {last_age_s:.0f}s ago.",
        )
    if received:
        since = f"for {last_age_s:.0f}s" if last_age_s is not None else "since"
        return (
            False,
            "Went quiet",
            f"{received:,} message(s) arrived but nothing {since}. Traktor may have closed.",
        )
    return (
        False,
        "No response",
        "Nothing has arrived from Traktor. Kommander talks to Traktor when it runs inside it: "
        'open "Traktor Pro 4 TK".',
    )


class _ConnectionPageMixin:
    """The CONNECTION group. Its widgets and state belong to ``SettingsTab``."""

    def _build_connection_group(self):
        """One row per fact, in the order they have to be true in: our server
        is up, then Traktor is sending. The macOS rows after them are the TCC
        grants that let us act on Traktor once it *is* talking to us.
        """
        grp = QGroupBox("CONNECTION")
        lay = QVBoxLayout(grp)
        lay.setSpacing(8)
        btn_style = "QPushButton { text-align: left; padding: 4px 8px; font-size: 11px; }"

        def _row(title: str) -> tuple[QLabel, QLabel, QHBoxLayout]:
            line = QHBoxLayout()
            line.setSpacing(8)
            dot = QLabel("●")
            dot.setStyleSheet(f"color: {_IDLE}; font-size: 16px;")
            line.addWidget(dot)
            name = QLabel(title)
            name.setStyleSheet(f"color: {T.TEXT_DIM};")
            name.setMinimumWidth(130)
            line.addWidget(name)
            value = QLabel("Checking…")
            value.setStyleSheet(f"color: {T.TEXT};")
            value.setWordWrap(True)
            line.addWidget(value, stretch=1)
            lay.addLayout(line)
            return dot, value, line

        self.status_dot, self.status_msg, row = _row("Webhook server")
        self.status_msg.setText("Not started")
        reconnect = QPushButton("↻  Reconnect")
        reconnect.setToolTip(
            "Rebind the webhook server and ask Traktor for the full deck state\n"
            "again. Use this when the connection looks stuck."
        )
        reconnect.setStyleSheet(btn_style)
        reconnect.clicked.connect(self.reconnect_requested)
        row.addWidget(reconnect)

        self.traktor_dot, self.traktor_msg, _traktor_row = _row("Traktor")
        self.traktor_msg.setText("Waiting…")

        # The raw counter, kept as a dim line: "Responding" answers the
        # question, this is what you read when diagnosing one that is not.
        self.bridge_stats = QLabel("No data received from Traktor yet")
        self.bridge_stats.setStyleSheet(f"color: {T.TEXT_DIM}; font-size: 11px;")
        lay.addWidget(self.bridge_stats)

        perm_rows = []
        if sys.platform == "darwin":
            for title, what, granted_fn, request_fn, url in self._PERMISSIONS:
                dot, value, btn = self._add_permission_check(
                    _row, title, what, granted_fn, request_fn, url, btn_style
                )
                perm_rows.append((dot, value, btn, granted_fn, what))
        self._perm_rows: tuple = tuple(perm_rows)
        return grp

    def _paint_traktor_row(self, ok: bool, summary: str, detail: str) -> None:
        """Repaint the Traktor row, touching only what changed (it is fed per message)."""
        before = getattr(self, "_traktor_painted", None)
        self._traktor_painted = (ok, summary, detail)
        if before is None or before[0] != ok:
            colour = T.GREEN if ok else T.ORANGE
            self.traktor_dot.setStyleSheet(f"color: {colour}; font-size: 16px;")
            self.traktor_msg.setStyleSheet(f"color: {T.TEXT if ok else T.TEXT_DIM};")
        if before is None or before[1] != summary:
            self.traktor_msg.setText(summary)
        if before is None or before[2] != detail:
            self.traktor_msg.setToolTip(detail)

    @staticmethod
    def _bundled_traktor_path() -> Path:
        """Path to the embedded Traktor/ folder (works frozen and in dev)."""
        from core.runtime import bundle_data_dir

        return bundle_data_dir() / "Traktor"

    def _open_folder(self, path: Path) -> None:
        """Reveal *path* in the OS file manager (Finder / Explorer / xdg).

        A failure is logged and told: otherwise the button just does nothing.
        """
        from ui.dialogs import warn

        if not path.exists():
            log.warning("open folder: %s does not exist", path)
            warn(self, "Folder not found", f"{path} does not exist.")
            return
        try:
            if sys.platform == "darwin":
                subprocess.run(
                    [
                        "osascript",
                        "-e",
                        'tell application "Finder" to open POSIX file '
                        + applescript.quoted(str(path)),
                    ],
                    check=False,
                )
            elif sys.platform == "win32":
                import os

                os.startfile(str(path))
            else:
                subprocess.run(["xdg-open", str(path)], check=False)
        except OSError as exc:
            log.warning("open folder %s failed", path, exc_info=True)
            warn(self, "Could not open the folder", f"{path} could not be opened: {exc}")

    def _open_bundled_traktor_root(self) -> None:
        self._open_folder(self._bundled_traktor_path())

    # ── Public API called by MainWindow ───────────────────────────────────────

    def set_status(self, ok: bool | None, message: str) -> None:
        """ok=True → green, ok=False → red, ok=None → yellow (pending)."""
        if ok is True:
            color = T.GREEN
        elif ok is False:
            color = "#ef5350"
        else:
            color = T.ORANGE
        self.status_dot.setStyleSheet(f"color: {color}; font-size: 16px;")
        self.status_msg.setText(message)

    def set_traktor_active(self, active: bool) -> None:
        """A ping arrived, or the watchdog expired.

        While Traktor is talking, :meth:`set_bridge_stats` paints the row from
        better data and is called right after this, so this only owns the
        watchdog and saying so when nothing is coming.
        """
        if active:
            self._traktor_timeout.start()  # reset the 5-second watchdog
            if getattr(self, "_traktor_active", None) is True:
                return
        else:
            self._traktor_timeout.stop()
            self._traktor_painted = None
            self.traktor_dot.setStyleSheet(f"color: {_IDLE}; font-size: 16px;")
            self.traktor_msg.setText("Waiting for Traktor…")
        self._traktor_active = active

    def set_bridge_stats(self, received: int, last_age_s: float | None) -> None:
        """Show how much Traktor has sent, and how long ago."""
        text = bridge_stats_text(received, last_age_s)
        if self.bridge_stats.text() != text:
            self.bridge_stats.setText(text)
        self._paint_traktor_row(*traktor_row_text(received, last_age_s))
