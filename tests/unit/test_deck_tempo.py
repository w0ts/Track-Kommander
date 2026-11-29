"""The tempo a deck actually plays at, not the one written on the track.

The info line and the BPM ranking used the master clock, which only arrives
when it *changes*; a missed reading left the app on the track's own 148 while
the deck played at 128.61. Each deck's ``tempo.true_bpm`` (libtk's deck state)
now takes precedence when it is known.
"""

from __future__ import annotations

from ui.now_playing import live_source_bpm

# ── Which tempo the source track is at ─────────────────────────────────────


def test_the_selected_deck_tempo_wins() -> None:
    """Deck A at 128.61 while the master clock follows another deck."""
    assert live_source_bpm("A", {"A": 128.61}, master_bpm=140.0, playing={"A"}) == 128.61


def test_a_paused_deck_still_has_its_tempo() -> None:
    """The pitch fader holds while paused; the master clock is someone else's."""
    assert live_source_bpm("A", {"A": 128.61}, master_bpm=140.0, playing=set()) == 128.61


def test_without_a_deck_reading_the_master_clock_stands_in() -> None:
    """An older bridge sends no deck tempo: keep the old behaviour."""
    assert live_source_bpm("A", {}, master_bpm=128.61, playing={"A"}) == 128.61
    assert live_source_bpm("A", {}, master_bpm=128.61, playing=set()) == 0.0


def test_no_selected_deck_has_no_live_tempo() -> None:
    assert live_source_bpm(None, {"A": 128.0}, master_bpm=128.0, playing={"A"}) == 0.0
