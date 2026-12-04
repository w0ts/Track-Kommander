"""What a scan has to do: which tracks, and which compute groups for each.

Both answers come from one integer per track — see :mod:`core.feature_bits`.
Compute stays grouped because the features share a decode, an HPSS and a CQT;
only the bookkeeping is per feature.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable

from core.feature_bits import missing_features, stale_clause


def computable_features() -> tuple:
    """The features a scan actually works out.

    Excludes the core group — BPM, key, rating and genre come from Traktor's
    NML and are re-read free on every scan. They are not switchable, and
    counting them towards staleness would make every unrated track look
    permanently unanalysed.
    """
    from core.features import FEATURES

    return tuple(f for f in FEATURES if f.column and f.group != "core")


def stale_paths(want: int, *, conn=None) -> set[str]:
    """Paths that have not been analysed for every feature in *want*.

    Asks for the stale tracks rather than the current ones: normally there
    are none, and returning nothing is much cheaper than returning the whole
    library.
    """
    if not want:
        return set()
    sql, params = stale_clause(want)
    query = f"SELECT path FROM tracks WHERE {sql} OR computed IS NULL"

    if conn is not None:
        return {row[0] for row in conn.execute(query, params)}
    from core.db import get_conn

    with get_conn() as c:
        return {row[0] for row in c.execute(query, params)}


def already_analysed(
    paths: Iterable[str],
    *,
    known: Collection[str],
    stale: Collection[str],
    embedded: Collection[str] | None = None,
) -> set[str]:
    """The *paths* that need no audio work, only a metadata refresh.

    *known* is every path the library holds. :func:`stale_paths` only looks
    at rows that exist, so a track the library has never seen is never stale:
    without *known*, a first scan on an empty library counted every track as
    analysed and analysed none. *embedded*, when given, is the paths that
    have every wanted embedding.
    """
    return {
        p for p in paths if p in known and p not in stale and (embedded is None or p in embedded)
    }


def features_to_compute(*, have: int | None, want: int) -> set[str]:
    """The compute groups needed to fill in what this track is missing."""
    from core.features import BY_KEY

    missing = missing_features(have, want)
    return {BY_KEY[key].group for key in missing if key in BY_KEY}
