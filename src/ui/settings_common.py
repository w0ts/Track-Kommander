"""Constants and helpers shared by the Settings tab and its pages.

They sit apart from ``ui.settings`` so each page module can use them
without importing the tab that imports the page.
"""

from __future__ import annotations

import logging

#: One logger for the tab and every page module. It keeps the name the log
#: has always carried for Settings, so a shared ``log.log`` and any filter on
#: ``ui.settings`` read the same after the split.
log = logging.getLogger("ui.settings")

#: QSettings key: arm Sync on every deck as soon as Traktor connects.
SYNC_ALL_ON_CONNECT_KEY = "sync_all_on_connect"


def bridge_stats_text(received: int, last_age_s: float | None) -> str:
    """Human-readable summary of what Traktor has sent.

    "Connected" only means a ping arrived at some point; this says whether
    messages are still flowing and how stale the last one is, which is the
    thing to look at when Traktor goes quiet.
    """
    if received <= 0:
        return "No data received from Traktor yet"
    if last_age_s is None:
        age = "—"
    elif last_age_s < 2:
        age = "just now"
    elif last_age_s < 90:
        age = f"{last_age_s:.0f}s ago"
    else:
        age = f"{last_age_s / 60:.0f}m ago"
    noun = "message" if received == 1 else "messages"
    return f"{received:,} {noun} from Traktor · last {age}"
