"""Arming Traktor's Sync on every deck.

Traktor's Sync is a per-deck button. There is no "sync everything" switch in
Preferences and none exposed to a mapping, so the first thing a four-deck set
starts with is four button presses. Kommander can write each deck's
``sync.enabled`` (libtk), which is exactly what the button does — these tests
pin the command the app hands to Traktor.
"""

from __future__ import annotations

import pytest

from workers.webhook import WebhookWatcher


@pytest.fixture
def watcher() -> WebhookWatcher:
    """A watcher that is never started, with a native sink that records."""
    w = WebhookWatcher(port=0)
    w.sent = []
    w.attach_native(w.sent.append)
    return w


def _next(watcher: WebhookWatcher) -> dict | None:
    return watcher.sent.pop(0) if watcher.sent else None


# ── The queued command ──────────────────────────────────────────────────────


def test_sync_all_decks_is_queued_without_a_deck(watcher) -> None:
    watcher.queue_sync()
    assert _next(watcher) == {"action": "sync", "enabled": True}


def test_one_deck_can_be_armed_on_its_own(watcher) -> None:
    watcher.queue_sync("C")
    assert _next(watcher) == {
        "action": "sync",
        "enabled": True,
        "deck": "C",
    }


def test_sync_can_be_turned_off(watcher) -> None:
    watcher.queue_sync(enabled=False)
    assert _next(watcher)["enabled"] is False


def test_sync_does_not_displace_other_pending_commands(watcher) -> None:
    watcher.queue_play("A")
    watcher.queue_sync()
    assert _next(watcher)["action"] == "play"
    assert _next(watcher)["action"] == "sync"
    assert _next(watcher) is None
