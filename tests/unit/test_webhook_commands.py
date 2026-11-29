"""Where the watcher's deck commands go.

Inside Traktor every command is handed to the native sink (direct calls through
libtk). Outside Traktor there is nothing that could carry one out, so it is
dropped, and the log says so. The D2 bridge's queue and long poll are gone.
"""

from __future__ import annotations

import logging

import pytest
from PySide6.QtCore import QCoreApplication

from workers.webhook import WebhookWatcher


@pytest.fixture(scope="module")
def qapp():
    yield QCoreApplication.instance() or QCoreApplication([])


@pytest.fixture
def watcher(qapp):
    return WebhookWatcher(port=0)


def test_every_command_goes_to_the_native_sink(watcher) -> None:
    sent: list[dict] = []
    watcher.attach_native(sent.append)

    watcher.queue_play("A")
    watcher.queue_stop("B")
    watcher.queue_hotcue("C", 3)

    assert [c["action"] for c in sent] == ["play", "stop", "hotcue"]
    assert sent[2] == {"action": "hotcue", "deck": "C", "index": 3}
    assert watcher.native_state is True


def test_a_resync_goes_to_the_native_sink(watcher) -> None:
    sent: list[dict] = []
    watcher.attach_native(sent.append)

    watcher.request_resync()

    assert sent == [{"action": "resync"}]


def test_without_a_sink_a_command_is_dropped_and_logged(watcher, caplog) -> None:
    with caplog.at_level(logging.WARNING, logger="webhook"):
        watcher.queue_play("A")

    assert "command play dropped" in caplog.text


def test_without_a_sink_a_resync_does_nothing(watcher) -> None:
    watcher.request_resync()  # nothing to ask: must not raise


# ── Stopping ────────────────────────────────────────────────────────────────


def test_stopping_a_watcher_that_never_served_does_nothing(watcher) -> None:
    watcher.stop()


def test_stop_survives_the_server_going_away_under_it(watcher) -> None:
    """``run()`` clears the server when it leaves. ``stop()`` looked, then
    looked again to use it, and found nothing the second time."""

    class _Vanishing:
        def __init__(self, owner) -> None:
            self.owner = owner
            self.shut = 0

        def __bool__(self) -> bool:
            self.owner._server = None  # run() got there first
            return True

        def shutdown(self) -> None:
            self.shut += 1

    server = _Vanishing(watcher)
    watcher._server = server

    watcher.stop()

    assert server.shut == 1
